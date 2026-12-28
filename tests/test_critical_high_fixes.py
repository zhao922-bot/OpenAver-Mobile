from __future__ import annotations

import asyncio
import copy
import errno
import io
import json
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

import mobile_auth
from core import access_auth, android_storage, cf_handoff, enricher, organizer, path_utils
from core.atomic_write import atomic_move, atomic_write
from core.config import GalleryConfig, validate_gallery_output_filename
from core.database import Video, VideoRepository, connection
from core.readonly_producer import resolve_ingest_plan
from core.rename_combined_plan import _find_nfo_for_video
from core.scrapers.dmm import DMMScraper
from core.secret_fields import render_config_secrets, resolve_secret_for_url, secret_origin
from core.user_tags_write import apply_user_tags
from web import shell_identity
from web.routers import (
    ai_services,
    claude_translate,
    collection,
    config as config_router,
    database_backup,
    gemini,
    openai_translate,
    scanner,
    scanner_extras,
    search,
    settings_metatube,
)


def test_c2_to_file_uri_preserves_android_mnt_paths(monkeypatch):
    monkeypatch.setattr(path_utils, "CURRENT_ENV", "linux")
    assert path_utils.to_file_uri("/mnt/media_rw/ABCD-1234/movie.mp4") == (
        "file:////mnt/media_rw/ABCD-1234/movie.mp4"
    )
    assert path_utils.to_file_uri("/mnt/sdcard/Movies/test.mp4") == (
        "file:////mnt/sdcard/Movies/test.mp4"
    )
    assert path_utils.to_file_uri("/mnt/c/only_on_linux.mp4") == (
        "file:////mnt/c/only_on_linux.mp4"
    )
    assert path_utils.uri_to_fs_path("file:////mnt/media_rw/ABCD-1234/movie.mp4") == (
        "/mnt/media_rw/ABCD-1234/movie.mp4"
    )

    monkeypatch.setattr(path_utils, "CURRENT_ENV", "wsl")
    assert path_utils.to_file_uri("/mnt/c/Videos/movie.mp4") == "file:///C:/Videos/movie.mp4"
    assert path_utils.to_file_uri("/mnt/media_rw/ABCD-1234/movie.mp4") == (
        "file:////mnt/media_rw/ABCD-1234/movie.mp4"
    )


def test_h6_percent_round_trip_and_raw_path_preservation(monkeypatch):
    monkeypatch.setattr(path_utils, "CURRENT_ENV", "linux")
    raw = "/media/100% legit %20#part1?v=2.mp4"
    uri = path_utils.to_file_uri(raw)
    assert uri == "file:////media/100%25 legit %2520#part1?v=2.mp4"
    assert path_utils.file_uri_to_server_path(uri) == raw
    assert path_utils.uri_to_fs_path(uri) == raw
    # Non-URI raw filesystem paths must never be unquoted
    assert path_utils.uri_to_fs_path("/media/100%20real.mp4") == "/media/100%20real.mp4"


def test_h7_android_storage_and_atomic_fallbacks(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    dst = tmp_path / "dst.mp4"
    src.write_bytes(b"payload")

    monkeypatch.setattr(android_storage.os, "rename", lambda *_a: (_ for _ in ()).throw(PermissionError("denied")))
    monkeypatch.setattr(android_storage, "has_access", lambda p: p == str(src))
    with pytest.raises(android_storage.AndroidStoragePermissionError):
        android_storage.rename(str(src), str(dst))
    with pytest.raises(android_storage.AndroidStoragePermissionError):
        android_storage.move(str(src), str(dst))

    # atomic_write raises AndroidStoragePermissionError if replace denied without SAF access
    target = tmp_path / "out.nfo"
    from core import atomic_write as aw_mod
    monkeypatch.setattr(aw_mod.os, "replace", lambda *_a: (_ for _ in ()).throw(PermissionError("denied")))
    monkeypatch.setattr(android_storage, "has_access", lambda _p: False)
    with pytest.raises(android_storage.AndroidStoragePermissionError):
        with atomic_write(target, mode="wb", suffix=".tmp", mobile_fallback=True) as fh:
            fh.write(b"abc")

    # atomic_write uses SAF delete for stale temp file when Path.unlink hits access error
    deleted = []
    with monkeypatch.context() as mp:
        mp.setattr(android_storage, "has_access", lambda _p: True)
        mp.setattr(android_storage, "write_bytes", lambda _p, _d: None)
        mp.setattr(android_storage, "delete", lambda p: deleted.append(p))
        mp.setattr(Path, "unlink", lambda _self, **_kw: (_ for _ in ()).throw(PermissionError("denied")))
        with atomic_write(target, mode="wb", suffix=".tmp", mobile_fallback=True) as fh:
            fh.write(b"abc")
    assert len(deleted) == 1

    # atomic_move preserves PermissionError on desktop when bridge is absent
    monkeypatch.setattr(android_storage, "_bridge", lambda: None)
    monkeypatch.setattr(android_storage, "has_access", lambda _p: False)
    with pytest.raises(PermissionError):
        atomic_move(src, dst)

    # atomic_move falls back via SAF move when both trees authorized
    moved = []
    monkeypatch.setattr(android_storage, "has_access", lambda _p: True)
    monkeypatch.setattr(android_storage, "move", lambda s, d: moved.append((s, d)))
    atomic_move(src, dst)
    assert moved == [(str(src), str(dst))]

    # atomic_move on EXDEV copies + unlinks via SAF when dest-only authorized
    src2 = tmp_path / "src2.jpg"
    src2.write_bytes(b"img-bytes")
    copied = []
    monkeypatch.setattr(
        aw_mod.os,
        "replace",
        lambda *_a: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device")),
    )
    monkeypatch.setattr(
        aw_mod.shutil,
        "copy2",
        lambda *_a: (_ for _ in ()).throw(PermissionError("saf dest")),
    )
    monkeypatch.setattr(android_storage, "has_access", lambda p: p == str(dst))
    monkeypatch.setattr(android_storage, "write_bytes", lambda p, b: copied.append((p, b)))
    atomic_move(src2, dst)
    assert copied == [(str(dst), b"img-bytes")]
    assert not src2.exists()


def test_h7_organizer_uses_saf_helpers_for_cover_move_and_subtitles(tmp_path, monkeypatch):
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    video = media_dir / "ABC-123.mp4"
    video.write_bytes(b"video")
    sub = media_dir / "ABC-123.srt"
    sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    uploaded = tmp_path / "upload.jpg"
    uploaded.write_bytes(b"cover")

    copy_calls = []
    move_calls = []
    monkeypatch.setattr(
        organizer,
        "_copy_file_with_mobile_fallback",
        lambda s, d: copy_calls.append((str(s), str(d))) or Path(d).write_bytes(b"cover"),
    )
    monkeypatch.setattr(organizer, "ensure_directory", lambda p: Path(p).mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(organizer.os, "open", lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("saf")))
    monkeypatch.setattr(organizer, "atomic_move", lambda *_: pytest.fail("direct move after denied reservation"))
    monkeypatch.setattr(organizer.android_storage, "move_via_saf", lambda s, d: move_calls.append((str(s), str(d))) or Path(s).rename(d))
    monkeypatch.setattr(organizer, "generate_nfo", lambda **_kw: True)

    res = organizer.organize_file(
        str(video),
        {"number": "ABC-123", "title": "Title", "actors": ["Actor"], "tags": [], "date": "2025-01-01", "maker": "Maker"},
        {
            "create_folder": True,
            "folder_format": "{actor}",
            "filename_format": "{num} {title}",
            "download_cover": True,
            "create_nfo": True,
        },
        uploaded_cover=str(uploaded),
    )
    assert res["success"] is True
    assert len(copy_calls) == 1
    assert len(move_calls) == 2  # main video + .srt subtitle


def test_h10_loopback_bearer_shares_loopback_shell_key_with_pin_enabled(monkeypatch):
    auth = mobile_auth.LoopbackAuth()
    app = FastAPI()
    auth.install(app)
    assert mobile_auth.is_loopback_token(auth.token) is True
    assert mobile_auth.is_loopback_token("oav_agent_token") is False

    monkeypatch.setattr(shell_identity, "snapshot", lambda: SimpleNamespace(enabled=True))
    loopback_req = SimpleNamespace(
        headers={"authorization": f"Bearer {auth.token}"},
        cookies={},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    agent_req = SimpleNamespace(
        headers={"authorization": "Bearer oav_agent_token"},
        cookies={},
        client=SimpleNamespace(host="127.0.0.1"),
    )
    lan_req = SimpleNamespace(
        headers={"authorization": f"Bearer {auth.token}"},
        cookies={},
        client=SimpleNamespace(host="192.168.1.50"),
    )
    assert shell_identity.shell_key(loopback_req) == "loopback"
    assert shell_identity.shell_key(agent_req).startswith("t:")
    assert shell_identity.shell_key(lan_req).startswith("t:")


def test_h11_find_nfo_for_video_refuses_other_videos_nfo_in_multi_video_dir(tmp_path):
    v1 = tmp_path / "AAA-001.mp4"
    v2 = tmp_path / "BBB-002.mp4"
    nfo1 = tmp_path / "AAA-001.nfo"
    v1.write_bytes(b"1")
    v2.write_bytes(b"2")
    nfo1.write_text("<movie><num>AAA-001</num></movie>", encoding="utf-8")

    # v2 has no matching filename/number NFO -> must NOT borrow AAA-001.nfo
    assert _find_nfo_for_video(str(v2), "BBB-002") is None

    # Multipart single-logical-video folder still resolves single fallback NFO
    mp_dir = tmp_path / "multipart"
    mp_dir.mkdir()
    p1 = mp_dir / "XYZ-001-cd1.mp4"
    p2 = mp_dir / "XYZ-001-cd2.mp4"
    mp_nfo = mp_dir / "custom.nfo"
    p1.write_bytes(b"1")
    p2.write_bytes(b"2")
    mp_nfo.write_text("<movie />", encoding="utf-8")
    assert _find_nfo_for_video(str(p1), "") == mp_nfo


def test_h12_uppercase_nfo_sidecar_handling(tmp_path):
    video = tmp_path / "ABC-123.mp4"
    nfo_upper = tmp_path / "ABC-123.NFO"
    video.write_bytes(b"video")
    nfo_upper.write_text("<movie><num>ABC-123</num><title>Old</title></movie>", encoding="utf-8")

    assert enricher._resolve_sidecar_nfo(str(video)) == nfo_upper
    assert not enricher._write_nfo(
        str(video),
        number="ABC-123",
        meta={"title": "New"},
        write_nfo=True,
        overwrite_existing=False,
        has_subtitle=False,
    )
    assert [p.name for p in tmp_path.iterdir() if p.suffix.lower() == ".nfo"] == ["ABC-123.NFO"]

    # apply_user_tags updates ABC-123.NFO without creating duplicate .nfo
    video_uri = path_utils.to_file_uri(str(video))

    db_path = tmp_path / "library.db"
    connection.init_db(db_path)
    repo = VideoRepository(db_path)
    repo.upsert(Video(path=video_uri, number="ABC-123"))

    res = apply_user_tags(
        repo,
        video_uri,
        str(video),
        {"gallery": {"path_mappings": {}}},
        add=["fav"],
        remove=[],
        nfo_writer=lambda p, tags: (Path(p).write_text(f"<tag>{tags[0]}</tag>", encoding="utf-8"), True)[1],
    )
    assert res.nfo_updated is True
    assert [p.name for p in tmp_path.iterdir() if p.suffix.lower() == ".nfo"] == ["ABC-123.NFO"]
    assert "<tag>fav</tag>" in nfo_upper.read_text(encoding="utf-8")

    # readonly_producer reads ABC-123.NFO
    meta, _cover_strategy = resolve_ingest_plan(str(video), "ABC-123", {})
    assert meta is not None
    assert meta["source"] == "nfo"

    # readonly output_dir uppercase NFO
    ro_src = tmp_path / "ro_src"
    ro_src.mkdir()
    ro_video = ro_src / "ABC-123.mp4"
    ro_video.write_bytes(b"video")
    ro_out = tmp_path / "ro_out"
    ro_out.mkdir()
    ro_upper = ro_out / "ABC-123.NFO"
    ro_upper.write_text("<movie />", encoding="utf-8")
    ro_uri = path_utils.to_file_uri(str(ro_video))
    repo.upsert(Video(path=ro_uri, number="ABC-123", output_dir=path_utils.to_file_uri(str(ro_out))))
    ro_res = apply_user_tags(
        repo,
        ro_uri,
        str(ro_video),
        {
            "gallery": {
                "directories": [
                    {"path": str(ro_src), "readonly": True, "output_path": str(ro_out)}
                ],
                "path_mappings": {},
            },
            "scraper": {"external_manager": "jellyfin"},
        },
        add=["ro-tag"],
        remove=[],
        nfo_writer=lambda p, tags: (Path(p).write_text(f"<tag>{tags[0]}</tag>", encoding="utf-8"), True)[1],
    )
    assert ro_res.nfo_updated is True
    assert "<tag>ro-tag</tag>" in ro_upper.read_text(encoding="utf-8")


def test_h13_dmm_fetch_by_id_tolerates_explicit_null_fields(monkeypatch):
    monkeypatch.setattr("core.config.load_config", lambda: {})
    scraper = DMMScraper()
    monkeypatch.setattr(
        scraper._session,
        "post",
        lambda *_a, **_kw: SimpleNamespace(
            status_code=200,
            json=lambda: {
                "data": {
                    "ppvContent": {
                        "id": "abc001",
                        "title": None,
                        "makerContentId": None,
                        "makerReleasedAt": None,
                        "duration": None,
                        "description": None,
                        "actresses": None,
                        "directors": None,
                        "series": None,
                        "maker": None,
                        "genres": None,
                        "packageImage": None,
                    }
                }
            },
        ),
    )
    monkeypatch.setattr(scraper, "_probe_genres", lambda _cid: ([], ""))
    monkeypatch.setattr(scraper._session, "get", lambda *_a, **_kw: SimpleNamespace(status_code=404))
    monkeypatch.setattr(scraper, "_probe_sample_images", lambda _cid: [])
    monkeypatch.setattr(scraper, "_probe_review", lambda _cid: None)
    video = scraper._fetch_by_id("abc001")
    assert video is not None
    assert video.number == ""
    assert video.title == ""
    assert video.maker == ""
    assert video.actresses == []


def test_h14_search_stream_disconnect_shuts_down_without_blocking(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow_search(*_args, **_kwargs):
        started.set()
        release.wait(timeout=5)
        return []

    monkeypatch.setattr(search, "load_config", lambda: {})
    monkeypatch.setattr(search, "_detect_mode", lambda *_a: "number")
    monkeypatch.setattr(search, "smart_search", slow_search)

    checks = {"count": 0}

    class DisconnectingRequest:
        async def is_disconnected(self):
            checks["count"] += 1
            return started.is_set() and checks["count"] >= 2

    async def run():
        t0 = time.monotonic()
        resp = await search.search_stream(
            DisconnectingRequest(),
            q="ABC-123",
            limit=20,
            offset=0,
            maker_key=None,
            maker=None,
            spellings=None,
            cursor=None,
        )
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5
        assert len(chunks) == 1

    try:
        asyncio.run(run())
    finally:
        release.set()


def test_h15_scanner_backfill_workers_inherit_cf_handoff_context(tmp_path, monkeypatch):
    db_path = tmp_path / "openaver.db"
    connection._clear_db_init_cache()
    connection.init_db(db_path)
    VideoRepository(db_path).upsert(
        Video(path=path_utils.to_file_uri(str(tmp_path / "ABC-123.mp4")), number="ABC-123")
    )

    monkeypatch.setattr(scanner, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner, "load_config", lambda: {"gallery": {"path_mappings": {}}, "translate": {"enabled": False}})
    monkeypatch.setattr(scanner, "_validate_batch_source", lambda *_a, **_kw: "")

    from web.routers import scraper as scraper_router
    observed_sample_keys = []
    monkeypatch.setattr(
        scraper_router,
        "fetch_samples_for_backfill",
        lambda *_a, **_kw: (observed_sample_keys.append(cf_handoff.current_key.get()), {"success": False, "samples": []})[1],
    )
    tok = cf_handoff.current_key.set("loopback")
    try:
        list(scanner._sample_backfill_generator(threading.Event(), source="javlibrary"))
    finally:
        cf_handoff.current_key.reset(tok)
    assert observed_sample_keys == ["loopback"]

    observed_plot_keys = []
    monkeypatch.setattr(
        scanner,
        "find_missing_plot_candidates",
        lambda *_a, **_kw: [SimpleNamespace(file_path=str(tmp_path / "ABC-123.mp4"), number="ABC-123", nfo_path=str(tmp_path / "ABC-123.nfo"), original_title="orig", path_uri=path_utils.to_file_uri(str(tmp_path / "ABC-123.mp4")), actors=[])],
    )
    monkeypatch.setattr(
        scanner,
        "search_jav",
        lambda *_a, **_kw: observed_plot_keys.append(cf_handoff.current_key.get()) or None,
    )
    tok = cf_handoff.current_key.set("loopback")
    try:
        list(scanner._plot_backfill_generator(threading.Event(), source="javlibrary"))
    finally:
        cf_handoff.current_key.reset(tok)
    assert observed_plot_keys == ["loopback"]


def test_h16_database_restore_refreshes_access_auth_and_caches(tmp_path, monkeypatch):
    source_db = tmp_path / "source_no_auth.db"
    live_db = tmp_path / "live.db"
    backup_zip = tmp_path / "backup.zip"

    # Build source DB with NO access_auth/access_tickets tables and NO PIN
    connection._clear_db_init_cache()
    connection.init_db(source_db)
    VideoRepository(source_db).upsert(Video(path="file:///library/restored.mp4"))
    database_backup.write_database_backup_zip(source_db, backup_zip)

    # Build live DB with PIN enabled
    connection._clear_db_init_cache()
    connection.init_db(live_db)
    monkeypatch.setattr(connection, "get_db_path", lambda: live_db)
    monkeypatch.setattr(database_backup, "get_db_path", lambda: live_db)
    monkeypatch.setattr(database_backup, "is_generate_in_progress", lambda: False)
    access_auth.reset_state_for_tests()
    access_auth.ensure_schema()
    access_auth.set_auth(True, "1234")
    assert access_auth.snapshot().enabled is True

    # Seed Jellyfin cache before restore
    scanner._jellyfin_cache_result = {"need_update": 99, "items": ["stale"]}
    scanner._jellyfin_cache_time = time.time()

    with zipfile.ZipFile(backup_zip) as zf:
        extracted = tmp_path / "restored.db"
        extracted.write_bytes(zf.read("openaver.db"))
    backup_name = database_backup._restore_snapshot(live_db, extracted)
    assert isinstance(backup_name, str) and backup_name.startswith("live.db.bak-")
    assert access_auth.snapshot() is not None
    assert access_auth.snapshot().enabled is False
    assert scanner._jellyfin_cache_result is None


def test_h18_collection_sql_blocks_comment_tvf_comma_bypasses_and_allows_valid_queries(tmp_path, monkeypatch):
    assert collection.validate_sql("SELECT * FROM /* bypass */ access_auth") is not None
    assert collection.validate_sql("SELECT * FROM -- bypass\n access_auth") is not None
    assert collection.validate_sql("SELECT * FROM access_auth WHERE title = 'videos('") is not None
    assert collection.validate_sql("SELECT * FROM videos AS v, access_auth") is not None
    assert collection.validate_sql("SELECT * FROM videos JOIN access_tickets") is not None
    assert collection.validate_sql("SELECT * FROM sqlite_master") is not None
    assert collection.validate_sql("SELECT * FROM json_each(access_auth)") is not None

    # Legitimate queries remain valid
    assert collection.validate_sql("SELECT COUNT(*) FROM videos WHERE title LIKE '%--%'") is None
    assert collection.validate_sql("SELECT v.number, j.value FROM videos v, json_each(v.tags) j") is None

    db_path = tmp_path / "test_sql.db"
    connection._clear_db_init_cache()
    connection.init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE IF NOT EXISTS access_auth (id INT, pin TEXT)")
    conn.execute("INSERT OR REPLACE INTO access_auth VALUES (1, '9999')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(collection, "get_db_path", lambda: db_path)

    # Even if validate_sql were bypassed directly, SQLite authorizer blocks access_auth
    monkeypatch.setattr(collection, "validate_sql", lambda _s: None)
    resp = collection.collection_sql(collection.SqlRequest(sql="SELECT pin FROM access_auth"))
    assert resp["success"] is False

    # Valid query works through authorizer
    ok = collection.collection_sql(collection.SqlRequest(sql="SELECT COUNT(*) FROM videos"))
    assert ok["success"] is True


def test_h19_secret_origin_blocks_cross_origin_secret_replay(monkeypatch):
    assert secret_origin("HTTPS://Example.COM:443/v1") == ("https", "example.com", 443)
    assert resolve_secret_for_url("••••1234", "sk-1234", "https://evil.com/v1", "https://api.openai.com/v1") == ""
    assert resolve_secret_for_url("", "sk-1234", "https://evil.com/v1", "https://api.openai.com/v1") == ""
    assert resolve_secret_for_url("••••1234", "sk-1234", "https://api.openai.com/v2", "https://api.openai.com/v1") == "sk-1234"

    cfg = {
        "translate": {
            "gemini": {"base_url": "https://gem.saved/v1", "api_key": "gem-secret"},
            "openai": {"base_url": "https://oa.saved/v1", "api_key": "oa-secret"},
            "openai_official": {"base_url": "https://official.saved/v1", "api_key": "off-secret"},
            "claude": {"base_url": "https://cl.saved/v1", "api_key": "cl-secret"},
            "ollama": {"url": "http://127.0.0.1:11434", "api_key": "ol-secret"},
        },
        "ai_services": {
            "image_similar": {"url": "https://sim.saved", "api_key": "sim-secret"},
            "faces": {"url": "https://face.saved", "api_key": "face-secret"},
        },
        "metatube": {"url": "http://127.0.0.1:8080", "token": "mt-secret"},
    }
    masked = render_config_secrets(cfg)
    assert ai_services._resolve_similar_cfg(
        ai_services.SimilarTestRequest(url="https://attacker.com", api_key=None), cfg
    ).api_key == ""
    assert ai_services._resolve_similar_cfg(
        ai_services.SimilarTestRequest(url="https://sim.saved/api", api_key=masked["ai_services"]["image_similar"]["api_key"]), cfg
    ).api_key == "sim-secret"
    assert ai_services._resolve_faces_cfg(
        ai_services.FacesTestRequest(url="https://attacker.com", api_key=masked["ai_services"]["faces"]["api_key"]), cfg
    ).api_key == ""
    assert claude_translate._resolve_claude_key(
        masked["translate"]["claude"]["api_key"], cfg, "https://attacker.com"
    ) == ""
    assert openai_translate._resolve_openai_official_key(
        masked["translate"]["openai_official"]["api_key"], cfg, "https://attacker.com"
    ) == ""


def test_h20_gallery_output_filename_blocks_traversal(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        GalleryConfig(output_filename="../escape.html")
    with pytest.raises(ValueError):
        GalleryConfig(output_filename="sub/file.html")
    with pytest.raises(ValueError):
        validate_gallery_output_filename(r"..\escape.html")
    assert validate_gallery_output_filename("gallery_output.html") == "gallery_output.html"

    monkeypatch.setattr(
        scanner,
        "load_config",
        lambda: {"gallery": {"output_dir": str(tmp_path), "output_filename": "../../secret.txt"}},
    )
    monkeypatch.setattr(scanner, "resolve_gallery_output_path", lambda d: Path(d))
    resp = scanner_extras.view_list()
    assert resp.status_code == 400

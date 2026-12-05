from __future__ import annotations

import glob
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from core import actress_photo, config as core_config, element_backfill, element_rescrape, enricher, organizer
from core.database import ActressRepository, AliasRepository, Video, VideoRepository, connection
from core.database.actress_library import get_favorite_actress_stats
from core.focal import detector, subprocess_runner
from core.scrapers import javdb, javlibrary
from core.title_writeback import _target_nfo_path
from web import app as web_app
from web.compression import SafeGZipMiddleware
from web.routers import config as config_router, showcase as showcase_router


def test_m8_cover_backfill_resets_focal_invalidates_thumb_and_shared_nfo_syncs_cd2(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "m8.db"
    connection.init_db(db_path)
    repo = VideoRepository(db_path)

    media_dir = tmp_path / "Movie"
    media_dir.mkdir()
    cd1_file = media_dir / "ABC-123-cd1.mp4"
    cd2_file = media_dir / "ABC-123-cd2.mp4"
    cd1_file.write_bytes(b"1")
    cd2_file.write_bytes(b"2")
    nfo = media_dir / "ABC-123-cd1.nfo"
    nfo.write_text("<movie><originalplot>Orig JP</originalplot></movie>", encoding="utf-8")

    cd1_uri = cd1_file.resolve().as_uri()
    cd2_uri = cd2_file.resolve().as_uri()
    cd1 = Video(
        path=cd1_uri,
        number="ABC-123",
        auto_focal="0.2000,0.3000",
        crop_mode="manual",
        focal_attempted_at="2026-01-01",
    )
    cd2 = Video(path=cd2_uri, number="ABC-123")
    repo.upsert(cd1)
    repo.upsert(cd2)

    evicted = []
    monkeypatch.setattr(element_backfill.thumbnail_cache, "invalidate", evicted.append)
    monkeypatch.setattr(
        enricher,
        "_write_cover",
        lambda nfo_path, *_a, **_kw: Path(nfo_path).with_suffix(".jpg").write_bytes(b"jpg") or True,
    )

    movie = element_backfill._Movie(
        repo,
        {"gallery": {"path_mappings": {}}, "scraper": {}},
        SimpleNamespace(members=[cd1, cd2]),
        False,
        threading.Event(),
        SimpleNamespace(find_cover_image=lambda *_a: ""),
    )

    assert movie.fill_cover(cd1, nfo, False, {"cover": "https://img.example/c.jpg"}) is True
    updated = repo.get_by_path(cd1_uri)
    assert updated.auto_focal == ""
    assert updated.crop_mode == "auto"
    assert updated.focal_attempted_at is None
    assert evicted == [cd1_uri]

    # Shared NFO with pre-existing different <originalplot>: CD2 must still sync nfo_mtime
    assert movie.fill_text("plot", cd1, nfo, {"_summary": "Translated summary"}) is True
    assert str(nfo) not in movie.plot_targets
    assert movie.fill_text("plot", cd2, nfo, {"_summary": "Translated summary"}) is False
    expected_mtime = nfo.stat().st_mtime
    assert repo.get_by_path(cd1_uri).nfo_mtime == expected_mtime
    assert repo.get_by_path(cd2_uri).nfo_mtime == expected_mtime


def test_m9_actress_photo_escapes_glob_metacharacters(tmp_path, monkeypatch):
    gfriends = tmp_path / "Gfriends"
    gfriends.mkdir()
    monkeypatch.setattr(actress_photo, "GFRIENDS_DIR", gfriends)
    monkeypatch.setattr(actress_photo, "bump_showcase_revision", lambda: None)

    bracketed = gfriends / "[A]Actress.jpg"
    other = gfriends / "AActress.jpg"
    bracketed.write_bytes(b"img-1")
    other.write_bytes(b"img-2")

    assert actress_photo.get_local_photo_path("[A]Actress") == bracketed
    assert actress_photo.delete_local_photo("[A]Actress") is True
    assert not bracketed.exists()
    assert other.exists()


def test_m10_focal_native_thread_safety_status_and_breaker(monkeypatch, tmp_path):
    # 1) _get_lib thread-safe double-checked init & native_focal_status negative rc
    load_count = 0
    mock_lib = SimpleNamespace(
        openaver_focal_detect=SimpleNamespace(),
        openaver_focal_detect_timed=SimpleNamespace(),
        openaver_focal_detect_timed_ratio=SimpleNamespace(),
    )

    def slow_cdll(_path):
        nonlocal load_count
        time.sleep(0.02)
        load_count += 1
        return mock_lib

    monkeypatch.setattr(detector, "_lib", None)
    monkeypatch.setattr(detector.ctypes, "CDLL", slow_cdll)
    results = []
    threads = [threading.Thread(target=lambda: results.append(detector._get_lib())) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert load_count == 1
    assert len(results) == 6 and all(r is mock_lib for r in results)

    cascade = tmp_path / "facefinder"
    cascade.write_bytes(b"cascade")
    monkeypatch.setattr(detector, "_cascade_path", lambda: str(cascade))
    mock_lib.openaver_focal_detect = lambda *_a: -1
    assert detector.native_focal_status() == "unavailable"
    mock_lib.openaver_focal_detect = lambda *_a: 0
    assert detector.native_focal_status() == "loaded"

    # 2) _run_in_process acquires _slot_lock and trips circuit breaker after 3 crashes
    monkeypatch.setattr(subprocess_runner, "_breaker_streak", 0)
    monkeypatch.setattr(detector, "detect_focal_with_status", lambda *_a, **_kw: (None, "failed"))
    seen_callbacks = []
    assert (
        subprocess_runner._run_in_process(
            "a.jpg",
            0.71,
            timeout_s=1.0,
            pre_spawn_check=lambda: True,
            on_outcome=seen_callbacks.append,
        ).reason
        == "skipped_disabled"
    )
    assert seen_callbacks == []

    for _ in range(subprocess_runner._BREAKER_THRESHOLD):
        out = subprocess_runner._run_in_process(
            "a.jpg",
            0.71,
            timeout_s=1.0,
            pre_spawn_check=lambda: False,
            on_outcome=seen_callbacks.append,
        )
        assert out.kind == "ABANDONED" and out.reason == "crashed"
    assert len(seen_callbacks) == subprocess_runner._BREAKER_THRESHOLD

    monkeypatch.setattr(
        detector,
        "detect_focal_with_status",
        lambda *_a, **_kw: pytest.fail("breaker open must short-circuit"),
    )
    opened = subprocess_runner._run_in_process(
        "a.jpg",
        0.71,
        timeout_s=1.0,
        pre_spawn_check=lambda: False,
        on_outcome=seen_callbacks.append,
    )
    assert opened.kind == "ABANDONED" and opened.reason == "circuit_open"


def test_m11_target_nfo_path_checks_output_root_and_null_date_filename(monkeypatch):
    monkeypatch.setattr(
        "core.title_writeback.resolve_owning_output_root",
        lambda *_a: ("file:///ro", "/output", "file:///output"),
    )
    bad_video = Video(path="file:///ro/ABC-123.mp4", output_dir="file:///stale/dir")
    assert _target_nfo_path(bad_video, {"gallery": {"directories": []}}, {}) is None

    assert organizer.format_string(
        "{num}_{date}_{year}-{month}-{day}",
        {"number": "ABC-123", "date": None},
    ) == "ABC-123__--"
    assert organizer.format_string(
        "{num}_{date}_{year}-{month}-{day}",
        {"number": "ABC-123", "date": None},
        use_fallback=True,
    ) == "ABC-123_未知日期_未知年份-未知月份-未知日"


def test_m12_sqlite_case_sensitivity_null_cover_cas_and_repath_merge(tmp_path):
    db_path = tmp_path / "m12.db"
    connection.init_db(db_path)
    repo = VideoRepository(db_path)

    repo.upsert(Video(path="file:///lib/abc/1.mp4", number="ABC-001"))
    repo.upsert(Video(path="file:///lib/ABC/2.mp4", number="ABC-002"))
    repo.upsert(Video(path="file:///lib/abc/sub/3.mp4", number="ABC-003"))

    assert repo.count_videos_in_folder("file:///lib/abc/") == 1
    assert [v.path for v in repo.get_by_folder_uri_prefix("file:///lib/abc/")] == [
        "file:///lib/abc/1.mp4"
    ]

    # apply_rename_batch CAS when cover_path is NULL
    conn = connection.get_connection(db_path)
    try:
        conn.execute("UPDATE videos SET cover_path = NULL WHERE path = ?", ("file:///lib/abc/1.mp4",))
        conn.commit()
    finally:
        conn.close()
    assert (
        repo.apply_rename_batch(
            [
                {
                    "db_old_uri": "file:///lib/abc/1.mp4",
                    "db_new_uri": "file:///lib/abc/1-renamed.mp4",
                    "cover_update": True,
                    "cover_path_old": "",
                    "cover_path_new": "file:///lib/abc/1-renamed.jpg",
                }
            ]
        )
        is True
    )
    assert repo.get_by_path("file:///lib/abc/1-renamed.mp4").cover_path == (
        "file:///lib/abc/1-renamed.jpg"
    )

    # repath collision preserves output_dir and auto_focal/crop_mode
    old_uri = "file:///old/ABC-999.mp4"
    new_uri = "file:///new/ABC-999.mp4"
    repo.upsert(
        Video(
            path=old_uri,
            number="ABC-999",
            output_dir="file:///out/ABC-999",
            cover_path="file:///old/cover.jpg",
            auto_focal="0.2500,0.3500",
            crop_mode="manual",
        )
    )
    repo.upsert(
        Video(
            path=new_uri,
            number="ABC-999",
            output_dir="",
            cover_path="file:///new/cover.jpg",
            auto_focal="0.6500,0.2000",
            crop_mode="manual",
        )
    )
    repo.repath(
        old_uri,
        new_uri,
        Video(
            path=new_uri,
            number="ABC-999",
            output_dir="",
            cover_path="file:///new/cover.jpg",
        ),
    )
    merged = repo.get_by_path(new_uri)
    assert repo.get_by_path(old_uri) is None
    assert merged.output_dir == "file:///out/ABC-999"
    assert merged.auto_focal == "0.6500,0.2000"
    assert merged.crop_mode == "manual"


def test_m13_7_showcase_etag_includes_locale_and_help_uses_lan_ip(tmp_path, monkeypatch):
    db_path = tmp_path / "showcase.db"
    connection.init_db(db_path)
    cfg = {"gallery": {"directories": [], "path_mappings": {}}, "general": {"locale": "zh-CN"}}

    monkeypatch.setattr(showcase_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(showcase_router, "load_config", lambda: cfg)

    req_zh = Request({"type": "http", "method": "GET", "path": "/api/showcase/videos", "headers": []})
    resp_zh = showcase_router.get_videos(
        request=req_zh,
        page=1,
        per_page=0,
        sort="date",
        order="desc",
        paged=False,
        actress=None,
        q=None,
        tag=None,
        favorites_only=False,
        random_seed=None,
    )
    etag_zh = resp_zh.headers["ETag"]

    cfg["general"]["locale"] = "en"
    req_en = Request({"type": "http", "method": "GET", "path": "/api/showcase/videos", "headers": []})
    resp_en = showcase_router.get_videos(
        request=req_en,
        page=1,
        per_page=0,
        sort="date",
        order="desc",
        paged=False,
        actress=None,
        q=None,
        tag=None,
        favorites_only=False,
        random_seed=None,
    )
    assert resp_en.headers["ETag"] != etag_zh

    # /help fills loopback base_url using get_lan_ip()
    captured = {}
    monkeypatch.setattr(
        web_app,
        "get_common_context",
        lambda _req: {
            "request": _req,
            "config": {"general": {}},
            "version": "1.0",
            "locale": "en",
            "merged_translations": {},
            "t": lambda k, **_kw: k,
        },
    )
    monkeypatch.setattr("web.lan_listener.get_lan_ip", lambda: "192.168.1.42")
    monkeypatch.setattr("web.lan_listener.lan_listener._lan_port", 9090)
    monkeypatch.setattr(web_app, "snapshot", lambda: SimpleNamespace(enabled=False, agent_token=""))
    monkeypatch.setattr(web_app, "verify_ticket", lambda _t: False)
    monkeypatch.setattr(
        web_app.templates,
        "TemplateResponse",
        lambda _req, _tpl, ctx: captured.setdefault("ctx", ctx),
    )
    help_req = Request(
        {"type": "http", "method": "GET", "path": "/help", "headers": [], "client": ("127.0.0.1", 12345)}
    )
    import asyncio
    asyncio.run(web_app.help_page(help_req))
    assert captured["ctx"]["base_url"] == "http://192.168.1.42:9090"


def test_l4_and_l5_misc_hardening(tmp_path, monkeypatch):
    # javlibrary empty <title></title> does not raise
    javlibrary._raise_if_cf("<html><head><title></title></head><body>OK</body></html>")

    # javdb large 200 HTML (>=20000 chars) is not treated as Cloudflare challenge
    big_html = "<div>" + ("just a moment " * 2000) + "</div>"
    fake_session = SimpleNamespace(
        get=lambda *_a, **_kw: SimpleNamespace(status_code=200, text=big_html),
        close=lambda: None,
    )
    monkeypatch.setattr("core.config.load_config", lambda: {})
    scraper = javdb.JavDBScraper()
    monkeypatch.setattr(scraper, "_new_session", lambda: fake_session)
    assert scraper._get_html_plain("https://javdb.com/v/abc") == big_html

    # config _migrate_legacy_sections persists created 'scraper' section
    cfg = {}
    assert core_config._migrate_legacy_sections(cfg) is True
    assert isinstance(cfg["scraper"], dict)
    assert core_config._migrate_legacy_sections(cfg) is False

    # _init_db_schema closes connection on failure
    closed = []

    class BrokenConn:
        in_transaction = True

        def cursor(self):
            raise RuntimeError("boom")

        def rollback(self):
            pass

        def close(self):
            closed.append(True)

    with monkeypatch.context() as mp:
        mp.setattr(connection, "get_connection", lambda *_a: BrokenConn())
        with pytest.raises(RuntimeError, match="boom"):
            connection._init_db_schema(tmp_path / "broken.db")
    assert closed == [True]

    # get_favorite_actress_stats reads videos from actress_repo.db_path
    custom_db = tmp_path / "custom.db"
    connection.init_db(custom_db)
    actress_repo = ActressRepository(custom_db)
    alias_repo = AliasRepository(custom_db)
    VideoRepository(custom_db).upsert(Video(path="file:///x/1.mp4", number="X-001", actresses=["A"], mtime=100.0))
    with monkeypatch.context() as mp:
        mp.setattr(
            "core.database.actress_library.VideoRepository",
            lambda db_p=None: (_ for _ in ()).throw(AssertionError("default db used"))
            if db_p != custom_db
            else VideoRepository(db_p),
        )
        mp.setattr("core.database.actress_library.load_config", lambda: {})
        get_favorite_actress_stats(actress_repo=actress_repo, alias_repo=alias_repo)

    # element_rescrape ignores SAF OSError from os.utime during rollback
    target = tmp_path / "cover.jpg"
    staged = tmp_path / "staged.jpg"
    work_tmp = tmp_path / "work"
    work_tmp.mkdir()
    target.write_bytes(b"old")
    staged.write_bytes(b"new")

    real_utime = os.utime
    utime_calls = []
    exc_logs = []

    def fail_target_utime(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path) == target:
            utime_calls.append(Path(path))
            raise PermissionError("denied")
        return real_utime(path, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(element_rescrape.os, "utime", fail_target_utime)
        mp.setattr(element_rescrape.logger, "exception", lambda *a, **_kw: exc_logs.append(a))
        with pytest.raises(RuntimeError, match="commit-fail"):
            element_rescrape._publish(
                {target: staged},
                work_tmp,
                threading.Event(),
                lambda: (_ for _ in ()).throw(RuntimeError("commit-fail")),
            )
    assert utime_calls == [target]
    assert target.read_bytes() == b"old"
    assert exc_logs == []

    # L5: no shadowed /api/version in web.app; /api/actresses/photo strips Accept-Encoding
    version_handlers = [
        r.endpoint for r in web_app.app.routes if getattr(r, "path", None) == "/api/version"
    ]
    assert version_handlers == [config_router.get_version]

    seen_headers = []
    async def dummy_app(scope, _receive, _send):
        seen_headers.append(list(scope.get("headers", [])))

    mw = SafeGZipMiddleware(dummy_app)
    import asyncio
    asyncio.run(
        mw(
            {
                "type": "http",
                "path": "/api/actresses/photo/Yua",
                "headers": [(b"accept-encoding", b"gzip, deflate")],
            },
            None,
            None,
        )
    )
    assert seen_headers == [[]]

"""Offline regression cases for rebuilding and maintaining a filtered library."""
from __future__ import annotations

import json
import os
import threading
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from core import element_backfill, mobile_cast, thumbnail_cache
from core.database import VideoRepository, actress_library, connection, init_db
from core.gallery_scanner import ScanDirectoryIndex, VideoScanner
from core.path_utils import to_file_uri
from web.routers import scanner, showcase, translate


ONE, TWO = "小さな港町の冒険 第3話", "雪の山とふたりの旅"
A, B = "小港镇的冒险 第3集", "雪山与两人的旅行"
PLOT, ZH = "兄妹は海辺の町を訪れます。", "兄妹俩来到海边的小镇。"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    db, root = tmp_path / "library.db", tmp_path / "media"
    root.mkdir()
    init_db(db)
    repo = VideoRepository(db)
    config = {"gallery": {"directories": [str(root)], "min_size_mb": 0},
              "general": {"locale": "zh-CN"}, "translate": {"enabled": True},
              "sources": [{"id": "jav321", "enabled": True}]}
    calls = []
    for module in [scanner, showcase, thumbnail_cache, connection]:
        monkeypatch.setattr(module, "get_db_path", lambda: db)
    for module in [scanner, showcase, actress_library]:
        monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(scanner, "_submit_focal_candidates", lambda *args: None)

    class Local:
        async def translate_or_raise(self, text, context):
            calls.append(("title", context["number"], text))
            return {ONE: A, TWO: B}[text]

        async def translate_plot_or_raise(self, text, context):
            calls.append(("plot", context["number"], text))
            return ZH

    def lookup(number, source, **kwargs):
        calls.append(("tags", number, source))
        return {"source": source, "_source": source, "number": number, "tags": ["New"]}

    monkeypatch.setattr(translate, "get_translate_service", Local)
    monkeypatch.setattr(element_backfill, "search_jav_single_source", lookup)

    def add(num="SYN-123", suffix="", title=ONE, folder=root, size=1500000, actor="Initial"):
        folder.mkdir(exist_ok=True)
        file = folder / (num + suffix + ".mp4")
        with file.open("wb") as f:
            f.truncate(size)
        file.with_suffix(".nfo").write_text(
            f"<movie><num>{num}</num><title>{title}</title><plot>{PLOT}</plot>"
            f"<actor><name>{actor}</name></actor></movie>", encoding="utf-8")
        return file, to_file_uri(str(file))

    def scan(folder=root):
        it = scanner._scan_regular_source(
            directory=str(folder), normalized_dir=str(folder), repo=repo,
            scanner=VideoScanner(scan_index=ScanDirectoryIndex()), config=config,
            min_size_mb=config["gallery"]["min_size_mb"], path_mappings={}, should_abort=None)
        try:
            while True:
                next(it)
        except StopIteration as stop:
            assert not stop.value["scan_errors"]
            thumbnail_cache.refresh_cached_covers(repo.get_all(), {})
            return stop.value["file_stats"]

    def browse(**fields):
        body = showcase.get_videos(SimpleNamespace(headers={}), page=1, per_page=45,
                                   sort="num", order="asc", paged=True, mobile_view=True, **fields)
        assert body.status_code == 200
        return json.loads(body.body)

    return SimpleNamespace(db=db, repo=repo, root=root, cfg=config, scan=scan, add=add,
                           browse=browse, calls=calls, model=Local)


def run(kind, scope=None):
    if kind == "title":
        scope = scope or scanner.title_translation_preview(check_files=True)["data"]["scope_id"]
        events = scanner._title_backfill_generator(threading.Event(), library_scope=scope, check_files=True)
    else:
        scope = scope or scanner.plot_translation_preview()["data"]["scope_id"]
        events = scanner._plot_backfill_generator(threading.Event(), library_scope=scope)
    return [json.loads(line[6:]) for line in events if line.startswith("data: ")][-1]


def customize(lib, uri):
    row = lib.repo.get_by_path(uri)
    lib.repo.set_user_rating(uri, 2)
    state = mobile_cast.cast(lib.db, [uri])
    mobile_cast.cast(lib.db, [uri], mobile_cast.CastEdit(
        path=uri, revision=state["revision"], names=["Manual"]))
    assert lib.repo.update_manual_focal(uri, "0.3000,0.4000", row.cover_path)
    lib.repo.update_user_tags(uri, ["My tag"])


def test_rebuilding_index_recovers_personal_data_after_reopening(lib):
    file, uri = lib.add()
    (lib.root / "poster.png").write_bytes(b"fixture")
    lib.scan()
    customize(lib, uri)
    before = file.with_suffix(".nfo").read_bytes()
    assert scanner.clear_cache()["success"]
    assert not lib.repo.get_by_path(uri)
    lib.scan()
    row = VideoRepository(lib.db).get_by_path(uri)
    assert (row.user_rating, row.actresses, row.user_tags) == (2, ["Manual"], ["My tag"])
    assert (row.crop_mode, row.auto_focal) == ("manual", "0.3000,0.4000")
    assert mobile_cast.cast(lib.db, [uri])["before"][0]["names"] == ["Initial"]
    assert file.with_suffix(".nfo").read_bytes() == before


def test_rebuild_rejects_different_owner_at_same_path(lib):
    file, uri = lib.add()
    other = lib.root / "movie.mp4"
    file.replace(other)
    file.with_suffix(".nfo").replace(other.with_suffix(".nfo"))
    uri = to_file_uri(str(other))
    lib.scan()
    lib.repo.set_user_rating(uri, 1)
    assert scanner.clear_cache()["success"]
    other.with_suffix(".nfo").write_text("<movie><num>XYZ-987</num></movie>")
    lib.scan()
    assert lib.repo.get_by_path(uri).user_rating == 0


def test_destructive_reset_requires_saved_backup_and_rejects_stale_receipt(lib):
    _, uri = lib.add()
    lib.scan()
    lib.repo.set_user_rating(uri, 2)
    app = FastAPI()
    app.include_router(scanner.router)
    with TestClient(app) as client:
        impact = client.get("/api/gallery/cache/impact").json()
        assert impact.get("favorites") == 1
        assert client.post("/api/gallery/cache/reset", json={"receipt": "none"}).status_code == 409
        def export():
            backup = client.get("/api/gallery/cache/reset-backup")
            assert backup.status_code == 200 and backup.content[:2] == b"PK"
            return backup.headers["X-OpenAver-Reset"]
        receipt = export()
        lib.repo.set_user_rating(uri, 3)
        assert client.post("/api/gallery/cache/reset", json={"receipt": receipt}).status_code == 409
        assert lib.repo.get_by_path(uri).user_rating == 3
        assert client.post("/api/gallery/cache/reset", json={"receipt": export()}).json()["success"]
    lib.scan()
    assert lib.repo.get_by_path(uri).user_rating == 0


def test_empty_source_hides_missing_videos_and_recovers_edits_on_return(lib, tmp_path):
    file, uri = lib.add()
    lib.scan()
    lib.repo.set_user_rating(uri, 1)
    elsewhere = tmp_path / "moved.mp4"
    file.rename(elsewhere)
    lib.scan()
    assert lib.browse()["total"] == scanner.get_stats()["data"]["total"] == 0
    elsewhere.rename(file)
    lib.scan()
    assert lib.repo.get_by_path(uri).user_rating == 1


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_moved_media_not_sent_to_model_even_before_rescan(lib, kind):
    file, _ = lib.add()
    lib.scan()
    file.unlink()
    nfo = file.with_suffix(".nfo")
    before = nfo.read_bytes()
    run(kind)
    assert not lib.calls and nfo.read_bytes() == before


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_move_during_inference_prevents_sidecar_write(lib, kind, monkeypatch):
    file, _ = lib.add()
    lib.scan()
    nfo = file.with_suffix(".nfo")
    before = nfo.read_bytes()

    async def reply(self, text, context):
        file.unlink()
        return A if kind == "title" else ZH

    monkeypatch.setattr(lib.model, "translate_or_raise" if kind == "title" else "translate_plot_or_raise", reply)
    run(kind)
    assert not file.exists()
    assert nfo.read_bytes() == before


@pytest.mark.parametrize("kind", ["title", "plot", "tags"])
def test_size_filter_applies_to_all_batch_entries(lib, kind):
    lib.add()
    small, _ = lib.add("SYN-124", size=5000)
    lib.scan()
    lib.cfg["gallery"]["min_size_mb"] = 1
    lib.scan()
    nfo = small.with_suffix(".nfo")
    before = nfo.read_bytes()
    assert lib.browse()["total"] == 1
    if kind == "tags":
        list(element_backfill.backfill_events(lib.db, lib.cfg, {"tags": "jav321"}, threading.Event()))
    else:
        run(kind)
    assert [c[1] for c in lib.calls] == ["SYN-123"]
    assert nfo.read_bytes() == before


def test_distinct_part_titles_are_translated_separately_and_count_as_one_work(lib):
    a, first = lib.add(suffix="-CD1")
    b, second = lib.add(suffix="-CD2", title=TWO)
    lib.scan()
    plan = scanner.title_translation_preview(check_files=True)["data"]
    assert plan["untranslated_titles"] == 1
    assert run("title", plan["scope_id"])["summary"]["success"] == 1
    assert lib.repo.get_by_path(first).title == A and lib.repo.get_by_path(second).title == B
    assert sorted(c[2] for c in lib.calls) == sorted([ONE, TWO])
    for p, text, original in [(a, A, ONE), (b, B, TWO)]:
        doc = ET.parse(p.with_suffix(".nfo"))
        assert text in doc.findtext("title") and doc.findtext("originaltitle") == original


def test_scope_and_actor_counts_exclude_hidden_and_detached_sources(lib, tmp_path):
    old = tmp_path / "removed"
    lib.cfg["gallery"]["directories"].append(str(old))
    lib.add()
    lib.add("SYN-124", folder=old, actor="Removed")
    lib.add("SYN-125", size=511, actor="Small")
    lib.scan()
    lib.scan(old)
    lib.cfg["gallery"].update(directories=[str(lib.root)], min_size_mb=1)
    assert scanner.get_stats()["data"]["total"] == 1
    assert [g["primary_name"] for g in actress_library.get_library_actresses()] == ["Initial"]
    assert scanner.title_translation_preview(check_files=True)["data"]["blocked_titles"] == 0
    assert scanner.plot_translation_preview()["data"]["unavailable_nfos"] == 0


def test_multiple_versions_count_once_and_identical_sources_are_reused_in_one_job(lib):
    lib.add()
    lib.add(suffix="-4K")
    lib.scan()
    assert lib.browse()["total"] == 1
    assert scanner.get_stats()["data"]["total"] == 1
    assert actress_library.get_library_actresses()[0]["video_count"] == 1
    run("title")
    run("plot")
    assert sorted(x[0] for x in lib.calls) == ["plot", "title"]
    assert all(row.title == A for row in lib.repo.get_all())


def test_search_includes_original_title_after_translation_and_normalizes_width(lib):
    _, uri = lib.add()
    lib.scan()
    run("title")
    assert lib.repo.get_by_path(uri).original_title == ONE
    for text in [ONE, A, "ＳＹＮ－１２３", "syn-123"]:
        assert lib.browse(q=text)["total"] == 1


def test_older_replacement_cover_invalidated_on_scan_without_evicting_unrelated(lib):
    _, uri = lib.add()
    cover = lib.root / "poster.png"
    Image.new("RGB", (30, 20), "red").save(cover)
    lib.scan()
    cached = thumbnail_cache.get_or_create(uri, str(cover))
    assert cached.is_file()
    lib.scan()
    assert cached.is_file()
    Image.new("RGB", (48, 30), "blue").save(cover)
    when = cached.stat().st_mtime_ns - 86400000000000
    os.utime(cover, ns=(when, when))
    lib.scan()
    assert not cached.exists()
    with Image.open(thumbnail_cache.get_or_create(uri, str(cover))) as im:
        assert im.getpixel((1, 1))[2] > 200


def test_failed_reset_export_keeps_data_and_invalidates_receipt(lib, monkeypatch):
    from web.routers import database_backup
    _, uri = lib.add()
    lib.scan()
    lib.repo.set_user_rating(uri, 3)
    app = FastAPI()
    app.include_router(scanner.router)
    with TestClient(app) as client:
        receipt = client.get("/api/gallery/cache/reset-backup").headers["X-OpenAver-Reset"]
        def full(*args):
            raise OSError("full")
        monkeypatch.setattr(database_backup, "write_database_backup_zip", full)
        assert client.get("/api/gallery/cache/reset-backup").status_code == 500
        assert client.post("/api/gallery/cache/reset", json={"receipt": receipt}).status_code == 409
        assert lib.repo.get_by_path(uri).user_rating == 3


def test_second_translation_fails_without_writing_first_part(lib, monkeypatch):
    a, first = lib.add(suffix="-CD1")
    b, second = lib.add(suffix="-CD2", title=TWO)
    lib.scan()
    before = [p.with_suffix(".nfo").read_bytes() for p in [a, b]]

    async def fail(self, text, context):
        lib.calls.append(text)
        if text == TWO:
            raise RuntimeError("fixture")
        return A

    monkeypatch.setattr(lib.model, "translate_or_raise", fail)
    assert run("title")["summary"]["failed"] == 1
    assert lib.calls == [ONE, TWO]
    assert [lib.repo.get_by_path(v).title for v in [first, second]] == [ONE, TWO]
    assert [p.with_suffix(".nfo").read_bytes() for p in [a, b]] == before


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_filter_change_requires_new_preview(lib, kind):
    lib.add()
    lib.scan()
    old = (scanner.title_translation_preview(check_files=True) if kind == "title"
           else scanner.plot_translation_preview())["data"]
    lib.cfg["scraper"] = {"video_extensions": [".mkv"]}
    assert run(kind, old["scope_id"])["code"] == "scope_changed"
    current = (scanner.title_translation_preview(check_files=True) if kind == "title"
               else scanner.plot_translation_preview())["data"]
    assert current["filtered_files"] == 1
    assert not lib.calls


def test_counts_distinguish_work_version_and_file(lib):
    lib.add(suffix="-CD1")
    lib.add(suffix="-CD2")
    lib.add(suffix="-4K")
    lib.scan()
    stats = scanner.get_stats()["data"]
    assert (stats["total"], stats["versions"], stats["files"]) == (1, 2, 3)
    assert scanner.get_actress_stats("Initial")["data"]["count"] == 1
    assert actress_library.get_library_actresses()[0]["video_count"] == 1


def test_cover_change_with_same_length_and_date_survives_offline_scan(lib):
    _, uri = lib.add()
    cover = lib.root / "poster.bmp"
    Image.new("RGB", (20, 20), "red").save(cover)
    lib.scan()
    row = SimpleNamespace(path=uri, cover_path=to_file_uri(str(cover)))
    stamp = cover.stat()
    thumb = thumbnail_cache.get_or_create(uri, str(cover))
    cover.unlink()
    thumbnail_cache.refresh_cached_covers([row], {})
    assert thumb.is_file()
    Image.new("RGB", (20, 20), "blue").save(cover)
    os.utime(cover, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert stamp.st_size == cover.stat().st_size
    thumbnail_cache.refresh_cached_covers([row], {})
    assert not thumb.exists()


def test_metadata_scope_lists_filtered_and_missing_and_requires_reconfirmation(lib, monkeypatch):
    from core import element_sources
    from web import shell_identity
    lib.add()
    lib.add("SYN-124", size=5000)
    absent, _ = lib.add("SYN-125")
    lib.scan()
    absent.unlink()
    lib.cfg["gallery"]["min_size_mb"] = 1
    opts = {"tags": [{"id": "jav321", "label": "Jav321"}]}
    monkeypatch.setattr(element_sources, "element_sources", lambda *a: opts)
    monkeypatch.setattr(shell_identity, "cf_availability_here", lambda *a: False)
    app = FastAPI()
    app.include_router(scanner.router)
    with TestClient(app) as client:
        summary = client.get("/api/gallery/backfill-elements/sources?library=true").json()["scope"]
        assert [summary[key] for key in ("eligible_files", "filtered_files", "media_missing")] == [1, 1, 1]
        lib.cfg["gallery"]["min_size_mb"] = 0
        events = scanner._element_backfill_generator(threading.Event(), {"tags": "jav321"}, False,
                                                     scope_id=summary["scope_id"])
        event = json.loads(next(events)[6:])
        assert event["code"] == "scope_changed"
        assert not lib.calls


def test_playback_identity_follows_bytes_through_rename_not_replacement(lib):
    a, first = lib.add(suffix="-CD1")
    b, second = lib.add(suffix="-CD2")
    with b.open("r+b") as f:
        f.write(b"Second")
    lib.scan()
    app = FastAPI()
    app.include_router(showcase.router)
    with TestClient(app) as client:
        def identity(uri):
            return client.get("/api/showcase/video/playback-identity", params={"path": uri}).json()["identity"]
        old = identity(first)
        assert old and old != identity(second)
        run("title")
        data = client.get("/api/showcase/video/lookup", params={
            "path": first, "mobile_view": True, "include_identity": True,
        }).json()
        assert data["playback_identity"] == old
        stat = a.stat()
        with a.open("r+b") as f:
            f.seek(stat.st_size // 2)
            f.write(b"replacement")
        os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        changed = identity(first)
        assert changed and changed != old
        dest = lib.root / "SYN-123 renamed-CD1.mp4"
        a.replace(dest)
        a.with_suffix(".nfo").replace(dest.with_suffix(".nfo"))
        lib.scan()
        assert identity(to_file_uri(str(dest))) == changed
        assert not identity(first)
        lib.cfg["gallery"]["directories"] = []
        assert not identity(second)


def test_paged_browse_reuses_one_sort_until_the_exact_scope_changes(lib, monkeypatch):
    from core import mobile_media
    called = []
    original = showcase._sort_groups
    def observe(*args, **kwargs):
        called.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(showcase, "_sort_groups", observe)
    _, first = lib.add()
    _, second = lib.add("SYN-124")
    lib.scan()

    def page(n=1, query="", seed=None, anchor=None, ids=None):
        request = SimpleNamespace(headers={}, state=SimpleNamespace(insights_ids=ids))
        result = showcase.get_videos(request, page=n, per_page=1, q=query, anchor_path=anchor,
                                     sort="random" if seed else "num", random_seed=seed,
                                     order="asc", paged=True, mobile_view=True)
        return json.loads(result.body)

    assert page()["videos"][0]["path"] == first
    response = page(2, anchor=second)
    assert response["anchor_index"] == 1 and response["videos"][0]["path"] == second
    assert len(called) == 1
    assert page(query="SYN-124")["total"] == 1
    assert page(ids=frozenset())["total"] == 0
    assert page(seed=42)["videos"] != page(2, seed=42)["videos"]
    page(seed=99)
    assert len(called) == 5
    lib.repo.set_user_rating(first, 2)
    assert page()["videos"][0]["user_rating"] == 2
    assert len(called) == 6
    assert mobile_media.library_index(lib.db).choose(first)
    page()
    assert len(called) == 7
    lib.cfg["gallery"]["directories"] = []
    assert page()["total"] == 0


def test_explicit_extension_without_directory_policy_remains_authoritative(lib):
    from core import mobile_library
    lib.add()
    lib.scan()
    rows = lib.repo.get_all()
    assert mobile_library.visible_rows(rows, {}, extensions={".mkv"}) == []
    assert mobile_library.visible_rows(rows, {}, extensions={".mp4"}) == rows


def test_metadata_identical_scope_writes_only_the_selected_video(lib):
    from core.mobile_library import maintenance_scope
    kept, _ = lib.add()
    small, _ = lib.add("SYN-124", size=1234)
    lib.scan()
    lib.cfg["gallery"]["min_size_mb"] = 1
    before = small.with_suffix(".nfo").read_bytes()
    scope, _ = maintenance_scope(lib.repo.get_count_rows(), lib.cfg)
    events = list(element_backfill.backfill_events(
        lib.db, lib.cfg, {"tags": "jav321"}, threading.Event(), scope_id=scope["scope_id"]))
    assert not any(event["type"] == "error" for event in events)
    assert lib.calls == [("tags", "SYN-123", "jav321")]
    assert small.with_suffix(".nfo").read_bytes() == before
    assert "New" in kept.with_suffix(".nfo").read_text(encoding="utf8")


def test_title_checks_the_second_segment_again_before_the_second_request(lib, monkeypatch):
    a, _ = lib.add(suffix="-CD1")
    b, _ = lib.add(suffix="-CD2", title=TWO)
    lib.scan()
    previous = [v.with_suffix(".nfo").read_bytes() for v in (a, b)]

    async def translate_one(self, text, context):
        lib.calls.append(text)
        if text == ONE:
            b.unlink()
        return A if text == ONE else B

    monkeypatch.setattr(lib.model, "translate_or_raise", translate_one)
    assert run("title")["summary"]["failed"] == 1
    assert lib.calls == [ONE]
    assert [v.with_suffix(".nfo").read_bytes() for v in (a, b)] == previous


def test_plot_reuse_respects_each_segment_actor_context(lib, monkeypatch):
    lib.add(suffix="-CD1", actor="ActorOne")
    lib.add(suffix="-CD2", actor="ActorTwo")
    lib.scan()

    async def translate_one(self, text, context):
        lib.calls.append(tuple(context["actors"]))
        return ZH

    monkeypatch.setattr(lib.model, "translate_plot_or_raise", translate_one)
    run("plot")
    assert sorted(lib.calls) == [("ActorOne",), ("ActorTwo",)]


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_offline_source_is_distinguished_from_missing_file(lib, tmp_path, kind):
    _, uri = lib.add()
    lib.scan()
    lib.repo.set_user_rating(uri, 2)
    unplugged = tmp_path / "offline"
    lib.root.rename(unplugged)
    try:
        plan = (scanner.title_translation_preview(check_files=True) if kind == "title"
                else scanner.plot_translation_preview())["data"]
        assert plan["source_offline"] == 1 and not plan.get("media_missing")
        run(kind)
        assert not lib.calls and lib.repo.get_by_path(uri).user_rating == 2
    finally:
        unplugged.rename(lib.root)
    assert run(kind)["summary"]["success"] == 1


def test_reset_export_actually_restores_personal_edits_and_expires_only_changed_covers(lib, monkeypatch):
    import io
    from fastapi import UploadFile
    from core import config
    from web.routers import database_backup

    monkeypatch.setattr(config, "load_config", lambda: lib.cfg)
    monkeypatch.setattr(database_backup, "get_db_path", lambda: lib.db)
    saved = []
    for i in range(2):
        folder = lib.root / f"part-{i}"
        _, uri = lib.add("SYN-12" + str(i), folder=folder)
        cover = folder / "poster.jpg"
        Image.new("RGB", (32, 32), "red").save(cover)
        saved.append((uri, cover, thumbnail_cache.thumb_file_for(uri)))
    lib.scan()
    customize(lib, saved[0][0])

    from web.compression import SafeGZipMiddleware
    app = FastAPI()
    app.include_router(scanner.router)
    app.add_middleware(SafeGZipMiddleware)
    with TestClient(app) as client:
        export = client.get("/api/gallery/cache/reset-backup", headers={"Accept-Encoding": "gzip"})
        assert export.status_code == 200
        assert not export.headers.get("content-encoding")
        assert int(export.headers["content-length"]) == len(export.content)
        body = {"receipt": export.headers["X-OpenAver-Reset"]}
        assert client.post("/api/gallery/cache/reset", json=body).json()["success"]
        assert client.post("/api/gallery/cache/reset", json=body).status_code == 409

    lib.scan()
    assert not lib.repo.get_by_path(saved[0][0]).user_rating
    for uri, cover, thumb in saved:
        assert thumbnail_cache.get_or_create(uri, str(cover)) == thumb
    _, changed, stale = saved[0]
    Image.new("RGB", (32, 32), "green").save(changed)
    os.utime(changed, (10000, 10000))
    upload = UploadFile(io.BytesIO(export.content), filename="original.zip")
    assert database_backup.import_database(upload)["ok"]
    row = VideoRepository(lib.db).get_by_path(saved[0][0])
    assert (row.user_rating, row.actresses, row.user_tags) == (2, ["Manual"], ["My tag"])
    assert row.crop_mode == "manual"
    assert not stale.exists()
    assert saved[1][2].is_file()


def test_older_maintenance_entry_points_do_not_bypass_size_filter(lib):
    _, kept = lib.add()
    lib.add("SYN-124", size=2000)
    lib.scan()
    lib.cfg["gallery"]["min_size_mb"] = 1
    result = scanner.check_missing()["data"]
    assert [i["file_path"] for i in result["items"]] == [kept]
    assert [i["file_path"] for i in result["missing_sample_items"]] == [kept]
    jobs = scanner._sample_backfill_generator(threading.Event())
    try:
        for line in jobs:
            event = json.loads(line[6:])
            if event["type"] == "progress":
                assert event["total"] == 1
                break
            assert event["type"] != "error", event
        else:
            pytest.fail("No sample progress")
    finally:
        jobs.close()


def test_metadata_unavailable_after_confirmation_never_uses_the_network(lib):
    from core.mobile_library import maintenance_scope
    file, _ = lib.add()
    lib.scan()
    before = file.with_suffix(".nfo").read_bytes()
    summary, _ = maintenance_scope(lib.repo.get_count_rows(), lib.cfg)
    file.unlink()
    result = list(element_backfill.backfill_events(lib.db, lib.cfg, {"tags": "jav321"},
                                                   threading.Event(), scope_id=summary["scope_id"]))
    assert result[0]["code"] == "scope_changed"
    assert not lib.calls and file.with_suffix(".nfo").read_bytes() == before


def test_unmeasured_size_uses_actual_files_and_explicit_empty_roots_never_selects_any(lib):
    _, first = lib.add()
    lib.add("SYN-124", size=128)
    lib.scan()
    from core.database import get_connection
    from contextlib import closing
    with closing(get_connection(lib.db)) as conn:
        conn.execute("UPDATE videos SET size_bytes = 0, mtime = 0")
        conn.commit()
    lib.cfg["gallery"]["min_size_mb"] = 1
    plan = scanner.check_missing()["data"]
    assert [i["file_path"] for i in plan["missing_sample_items"]] == [first]
    assert lib.browse()["total"] == scanner.get_stats()["data"]["total"] == 1
    lib.cfg["gallery"].update(min_size_mb=0, directories=[])
    assert scanner.check_missing()["data"]["total_missing"] == 0
    events = [json.loads(line[6:]) for line in scanner._sample_backfill_generator(threading.Event())]
    assert [e["type"] for e in events] == ["done"]
    assert events[0]["summary"]["success"] == 0

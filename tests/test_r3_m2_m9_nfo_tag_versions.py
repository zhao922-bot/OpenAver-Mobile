"""Regression coverage for tag edits, scans, and refreshes sharing an NFO."""

import json
import os
import sqlite3
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from core import enricher, gallery_scanner, nfo_updater, readonly_assets, readonly_producer, user_tags_write
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from web.routers import collection, scanner, scraper


NUMBER = "ABC-123"
TAG = "Personal tag"
OLD_MTIME = 1_700_000_000


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    media = root / f"{NUMBER}.mp4"
    media.write_bytes(b"synthetic video")
    db_path = tmp_path / "library.sqlite"
    init_db(db_path)
    repo = VideoRepository(db_path)
    config = {
        "general": {"locale": "en"},
        "gallery": {"directories": [str(root)], "output_dir": str(tmp_path / "gallery")},
        "scraper": {"external_manager": "kodi", "filename_format": "{num}"},
    }
    monkeypatch.setenv("OPENAVER_DATA_DIR", str(tmp_path / "data"))
    for router in (collection, scanner, scraper):
        monkeypatch.setattr(router, "load_config", lambda: config)
    for router in (collection, scanner):
        monkeypatch.setattr(router, "get_db_path", lambda: db_path)
    for module in (enricher, scraper):
        monkeypatch.setattr(module, "VideoRepository", lambda: repo)
    for module in (enricher, readonly_producer):
        monkeypatch.setattr(module, "schedule_focal_after_cover_write", lambda *_: None)
    for module in (gallery_scanner, readonly_producer, scanner):
        monkeypatch.setattr(module, "requires_face_detection", lambda *_: False)
    monkeypatch.setattr(scanner, "_emit_notif", lambda *args, **kwargs: None)
    monkeypatch.setattr(scanner, "_schedule_ai_incremental", lambda: None)
    monkeypatch.setattr(scanner, "reconcile_wishlist", lambda: [])
    monkeypatch.setattr(scraper, "_post_ingest_after_enrich", lambda *args, **kwargs: None)
    monkeypatch.setattr(scraper, "_reconcile_wishlist_after_write", lambda: None)
    monkeypatch.setattr(scanner.thumbnail_cache, "invalidate", lambda *_: None)

    def no_network(*_args, **_kwargs):
        pytest.fail("The test supplies all scraper data locally")

    for module in (enricher, readonly_producer, scraper):
        monkeypatch.setattr(module, "search_jav", no_network)

    app = FastAPI()
    app.include_router(collection.user_tags_router)
    app.include_router(scanner.router)
    app.include_router(scraper.router)
    with TestClient(app) as client:
        yield client, config, repo, media


def _write_nfo(nfo, title, mtime, tag=None):
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = title
    if tag is not None:
        ET.SubElement(root, "user_tag").text = tag
    ET.ElementTree(root).write(nfo, encoding="utf-8")
    os.utime(nfo, (mtime, mtime))


def _nfo_tags(nfo):
    return [element.text for element in ET.parse(nfo).findall("user_tag")]


def _tag_edit(client, path, **changes):
    response = client.post("/api/user-tags", json={"file_path": path, **changes})
    assert response.status_code == 200
    result = response.json()
    assert result["success"] is True, result
    return result


def _web_scan(client):
    return _sse_done(client.get("/api/gallery/generate"))["stats"]


def _sse_done(response):
    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert not [event for event in events if event["type"] == "error" or event.get("level") == "error"]
    done, = [event for event in events if event["type"] == "done"]
    return done


@pytest.mark.parametrize("scan_entry", ["cli", "web"])
def test_successful_add_then_failed_remove_stays_removed(library, monkeypatch, scan_entry):
    client, _, repo, media = library
    key = to_file_uri(str(media))
    nfo = media.with_suffix(".nfo")
    scan = gallery_scanner.VideoScanner()

    def rescan():
        if scan_entry == "web":
            return _web_scan(client)
        return scan.scan_to_sqlite(str(media.parent), repo.db_path)

    _write_nfo(nfo, "Initial title", OLD_MTIME)
    assert rescan()["inserted"] == 1
    _write_nfo(nfo, "Metadata edited outside the app", OLD_MTIME + 5)

    added = _tag_edit(client, key, add=[TAG])
    assert added["nfo_updated"] is True
    assert _nfo_tags(nfo) == [TAG]
    added_mtime = nfo.stat().st_mtime
    row = repo.get_by_path(key)
    assert row.nfo_mtime == OLD_MTIME
    assert row.nfo_user_tags_mtime == added_mtime

    def fail_nfo_write(*_args):
        raise PermissionError("synthetic write refusal")

    monkeypatch.setattr(nfo_updater, "_write_nfo_tree", fail_nfo_write)
    removed = _tag_edit(client, key, remove=[TAG])
    assert removed["user_tags"] == []
    assert removed["nfo_updated"] is False and removed["nfo_write_blocked"] is True
    assert _nfo_tags(nfo) == [TAG]
    assert nfo.stat().st_mtime == added_mtime
    assert repo.get_by_path(key).nfo_mtime == OLD_MTIME

    assert rescan()["updated"] == 1
    row = repo.get_by_path(key)
    assert row.user_tags == []
    assert row.title == "Metadata edited outside the app"
    assert row.nfo_mtime == added_mtime

    _write_nfo(nfo, "Next external update", OLD_MTIME + 10, "External tag")
    assert rescan()["updated"] == 1
    row = repo.get_by_path(key)
    assert (row.title, row.user_tags) == ("Next external update", ["External tag"])


def test_scan_cannot_import_a_tag_from_before_a_concurrent_remove(library, monkeypatch):
    client, _, repo, media = library
    key = to_file_uri(str(media))
    nfo = media.with_suffix(".nfo")
    scan = gallery_scanner.VideoScanner()
    _write_nfo(nfo, "Initial title", OLD_MTIME)
    assert scan.scan_to_sqlite(str(media.parent), repo.db_path)["inserted"] == 1
    assert _tag_edit(client, key, add=[TAG])["nfo_updated"] is True
    _write_nfo(nfo, "External change", OLD_MTIME + 5, TAG)

    scan_file = scan.scan_file

    def scan_then_remove(*args):
        info = scan_file(*args)
        assert info.user_tags == [TAG]
        assert _tag_edit(client, key, remove=[TAG])["nfo_updated"] is True
        return info

    monkeypatch.setattr(scan, "scan_file", scan_then_remove)
    assert scan.scan_to_sqlite(str(media.parent), repo.db_path)["updated"] == 1
    row = repo.get_by_path(key)
    assert row.user_tags == _nfo_tags(nfo) == []
    assert row.nfo_user_tags_mtime == nfo.stat().st_mtime


def test_legacy_database_uses_metadata_mtime_until_tags_are_observed(library):
    _, _, repo, media = library
    key = to_file_uri(str(media))
    nfo = media.with_suffix(".nfo")
    scan = gallery_scanner.VideoScanner()
    _write_nfo(nfo, "Old title", OLD_MTIME, TAG)
    assert scan.scan_to_sqlite(str(media.parent), repo.db_path)["inserted"] == 1
    assert repo.update_user_tags(key, [])
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute("ALTER TABLE videos DROP COLUMN nfo_user_tags_mtime")
    init_db(repo.db_path, force=True)
    repo = VideoRepository(repo.db_path)
    assert repo.get_by_path(key).nfo_user_tags_mtime is None

    assert scan.scan_to_sqlite(str(media.parent), repo.db_path)["updated"] == 1
    row = repo.get_by_path(key)
    assert row.user_tags == []
    assert row.nfo_user_tags_mtime == OLD_MTIME
    _write_nfo(nfo, "External title", OLD_MTIME + 5, "External tag")
    assert scan.scan_to_sqlite(str(media.parent), repo.db_path)["updated"] == 1
    assert repo.get_by_path(key).user_tags == ["External tag"]


def test_missing_field_update_cannot_restore_removed_tags(library, monkeypatch):
    client, _, repo, media = library
    key = to_file_uri(str(media))
    nfo = media.with_suffix(".nfo")
    _write_nfo(nfo, "Initial title", OLD_MTIME)
    assert _web_scan(client)["inserted"] == 1
    assert _tag_edit(client, key, add=[TAG])["nfo_updated"] is True

    def fail_nfo_write(*_args):
        raise PermissionError("synthetic write refusal")

    with monkeypatch.context() as patch:
        patch.setattr(nfo_updater, "_write_nfo_tree", fail_nfo_write)
        assert _tag_edit(client, key, remove=[TAG])["nfo_write_blocked"] is True
    assert _nfo_tags(nfo) == [TAG]

    monkeypatch.setattr(nfo_updater, "search_jav", lambda *_args, **_kwargs: {"maker": "Fixture studio"})
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute("""
            CREATE TRIGGER reject_metadata_sync BEFORE UPDATE OF maker ON videos
            BEGIN SELECT RAISE(ABORT, 'synthetic metadata sync failure'); END
        """)
    assert _sse_done(client.get("/api/gallery/update"))["updated"] == 1
    assert _nfo_tags(nfo) == repo.get_by_path(key).user_tags == []
    assert not repo.get_by_path(key).maker
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute("DROP TRIGGER reject_metadata_sync")
    assert _web_scan(client)["updated"] == 1
    row = repo.get_by_path(key)
    assert (row.maker, row.user_tags) == ("Fixture studio", [])

    _write_nfo(nfo, "External metadata", OLD_MTIME + 20, "External tag")
    assert _sse_done(client.get("/api/gallery/update"))["updated"] == 1
    assert _nfo_tags(nfo) == ["External tag"]
    assert repo.get_by_path(key).user_tags == []


@pytest.mark.parametrize("readonly", [False, True], ids=["writable-db-failure", "readonly"])
def test_refresh_publishes_current_tags_after_cover_download(library, tmp_path, monkeypatch, readonly):
    client, config, repo, media = library
    key = to_file_uri(str(media))
    target_dir = media.parent
    writer = enricher
    if readonly:
        managed = tmp_path / "managed"
        target_dir = managed / NUMBER
        target_dir.mkdir(parents=True)
        config["gallery"]["directories"] = [{
            "path": str(media.parent), "readonly": True, "output_path": str(managed),
        }]
        writer = readonly_assets
    nfo = target_dir / f"{NUMBER}.nfo"
    _write_nfo(nfo, "Initial title", OLD_MTIME, TAG)
    repo.upsert(Video(
        path=key, number=NUMBER, title="Initial title", nfo_mtime=OLD_MTIME, user_tags=[TAG],
        output_dir=to_file_uri(str(target_dir)) if readonly else "",
    ))
    if not readonly:
        with closing(sqlite3.connect(repo.db_path)) as conn:
            conn.execute("""
                CREATE TRIGGER reject_refresh BEFORE UPDATE OF title ON videos
                BEGIN SELECT RAISE(ABORT, 'synthetic refresh failure'); END
            """)

    download_started, finish_download = Event(), Event()
    publish_started, finish_publish = Event(), Event()
    generate_nfo = writer.generate_nfo
    cover_url = "https://example.test/cover.jpg"

    def fake_download(url, destination, **_kwargs):
        assert url == cover_url
        download_started.set()
        assert finish_download.wait(5)
        with Image.new("RGB", (4, 4)) as image:
            image.save(destination, format="JPEG")
        return True

    def publish_nfo(**kwargs):
        publish_started.set()
        assert finish_publish.wait(5)
        assert kwargs["user_tags"] == []
        return generate_nfo(**kwargs)

    monkeypatch.setattr(writer, "download_image", fake_download)
    monkeypatch.setattr(writer, "generate_nfo", publish_nfo)
    request = {
        "file_path": key, "number": NUMBER, "mode": "refresh_full", "overwrite_existing": True,
        "write_nfo": True, "write_cover": True,
        "metadata": {"number": NUMBER, "title": "Refreshed title", "cover": cover_url, "source": "fixture"},
    }
    with ThreadPoolExecutor(max_workers=1) as pool:
        refresh = pool.submit(client.post, "/api/enrich-single", json=request)
        try:
            if not download_started.wait(5):
                response = refresh.result(timeout=5)
                pytest.fail(f"Refresh skipped the cover download: {response.text}")
            removed = _tag_edit(client, key, remove=[TAG])
            assert removed["nfo_updated"] is True
            finish_download.set()
            assert publish_started.wait(5)
            unlocked = user_tags_write._LOCK.acquire(blocking=False)
            if unlocked:
                user_tags_write._LOCK.release()
            assert not unlocked
        finally:
            finish_download.set()
            finish_publish.set()
        response = refresh.result(timeout=5)
    assert response.status_code == 200
    result = response.json()
    assert result["success"] is readonly, result
    assert result["nfo_written"] is True and result["cover_written"] is True
    assert _nfo_tags(nfo) == repo.get_by_path(key).user_tags == []

    if not readonly:
        with closing(sqlite3.connect(repo.db_path)) as conn:
            conn.execute("DROP TRIGGER reject_refresh")
        assert _web_scan(client)["updated"] == 1
        assert repo.get_by_path(key).user_tags == []

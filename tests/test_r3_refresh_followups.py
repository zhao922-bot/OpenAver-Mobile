"""Offline round-three refresh and sample-persistence regressions."""

from contextlib import closing
import json
import sqlite3
from threading import Event

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
import pytest

from core import enricher, readonly_assets
from core.database import Video, VideoRepository, init_db
from core.i18n import t
from core.path_utils import to_file_uri
from web.routers import scanner, scraper, showcase


NUMBER = "ABC-123"
MIB = 1024 * 1024


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAVER_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "media"
    root.mkdir()
    path = root / f"{NUMBER}.mp4"
    with path.open("wb") as video:
        video.truncate(2 * MIB)
    repo = VideoRepository(tmp_path / "library.db")
    init_db(repo.db_path)
    config = {
        "general": {"locale": "en"},
        "gallery": {"directories": [str(root)], "min_size_mb": 1},
        "scraper": {"video_extensions": [".mp4"], "external_manager": "kodi"},
    }
    for module in (scanner, scraper, showcase):
        monkeypatch.setattr(module, "load_config", lambda: config)
    for module in (scanner, showcase):
        monkeypatch.setattr(module, "get_db_path", lambda: repo.db_path)
    for module in (enricher, scraper):
        monkeypatch.setattr(module, "VideoRepository", lambda: repo)
    monkeypatch.setattr(scraper, "_post_ingest_after_enrich", lambda *_args: None)
    monkeypatch.setattr(scraper, "_reconcile_wishlist_after_write", lambda: None)
    monkeypatch.setattr(scraper.thumbnail_cache, "invalidate", lambda _path: None)
    app = FastAPI()
    app.include_router(scraper.router)
    app.include_router(showcase.router)
    with TestClient(app) as client:
        yield client, config, repo, path, to_file_uri(str(path))


def _write_jpeg(path):
    with Image.new("RGB", (4, 4)) as image:
        image.save(path, format="JPEG")
    return True


def _reject_sample_updates(repo):
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute("""
            CREATE TRIGGER reject_samples BEFORE UPDATE OF sample_images ON videos
            BEGIN SELECT RAISE(ABORT, 'synthetic persistence failure'); END
        """)


@pytest.mark.parametrize("row_state", ["measured", "missing_size", "new"])
def test_writable_refresh_preserves_or_recovers_stat_and_showcase_visibility(library, row_state):
    client, _, repo, path, uri = library
    file_stats = path.stat()
    # A metadata refresh keeps the scanner's last observation when it exists.
    stored_mtime = file_stats.st_mtime - 60
    if row_state != "new":
        repo.upsert(Video(
            path=uri, number=NUMBER, title="Old title",
            size_bytes=MIB if row_state == "measured" else 0,
            mtime=stored_mtime,
        ))
    if row_state == "measured":
        assert client.get("/api/showcase/videos").json()["total"] == 1

    response = client.post("/api/enrich-single", json={
        "file_path": uri, "number": NUMBER, "mode": "refresh_full",
        "write_nfo": False, "write_cover": False, "overwrite_existing": True,
        "metadata": {"title": "New title", "source": "fixture"},
    })

    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    row = repo.get_by_path(uri)
    assert row.title == "New title"
    assert row.size_bytes == (MIB if row_state == "measured" else file_stats.st_size)
    assert row.mtime == (file_stats.st_mtime if row_state == "new" else stored_mtime)
    assert client.get("/api/showcase/videos").json()["total"] == 1


@pytest.mark.parametrize("has_output_dir", [False, True])
def test_readonly_sample_retry_reconciles_real_disk_files_after_database_failure(
    library, tmp_path, monkeypatch, has_output_dir,
):
    client, config, repo, path, uri = library
    output = tmp_path / "output"
    config["gallery"]["directories"] = [
        {"path": str(path.parent), "readonly": True, "output_path": str(output)},
    ]
    bound_dir = output / NUMBER
    repo.upsert(Video(
        path=uri, number=NUMBER, title="Stored title",
        output_dir=to_file_uri(str(bound_dir)) if has_output_dir else "",
    ))
    metadata = {
        "number": NUMBER, "title": "Scraped title", "source": "fixture",
        "sample_images": ["https://example.test/frame.jpg"],
    }
    monkeypatch.setattr(scraper, "search_jav", lambda *_a, **_kw: metadata.copy())
    monkeypatch.setattr(readonly_assets, "download_image", lambda _url, dest: _write_jpeg(dest))
    _reject_sample_updates(repo)
    request = {"file_path": uri, "number": NUMBER}

    failed = client.post("/api/scraper/fetch-samples", json=request).json()

    assert failed["success"] is False
    assert failed["error_code"] == "db_write_failed"
    assert failed["message"] == t("runtime.samples.error_db_write_failed", "en")
    assert failed["extrafanart_written"] == failed["downloaded"] == failed["extrafanart_on_disk"] == 1
    image, = output.rglob("fanart1.jpg")
    assert repo.get_by_path(uri).output_dir == to_file_uri(str(image.parent.parent))
    assert repo.get_by_path(uri).sample_images == []
    image.with_name("invalid.jpg").write_text("bad image", encoding="utf-8")
    monkeypatch.setattr(readonly_assets, "download_image", lambda *_a, **_kw: False)

    still_blocked = client.post("/api/scraper/fetch-samples", json=request).json()

    assert still_blocked["success"] is False
    assert still_blocked["error_code"] == "db_write_failed"
    assert still_blocked["extrafanart_written"] == still_blocked["downloaded"] == 0
    assert still_blocked["download_failed"] == still_blocked["extrafanart_on_disk"] == 1
    assert repo.get_by_path(uri).sample_images == []
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute("DROP TRIGGER reject_samples")

    retried = client.post("/api/scraper/fetch-samples", json=request).json()

    assert retried["success"] is True
    assert retried["extrafanart_written"] == retried["downloaded"] == 0
    assert retried["skipped_existing"] == retried["extrafanart_on_disk"] == retried["download_failed"] == 1
    assert repo.get_by_path(uri).sample_images == [to_file_uri(str(image))]
    assert repo.get_by_path(uri).title == "Stored title"
    assert list(output.rglob("fanart1.jpg")) == [image]
    assert not (path.parent / "extrafanart").exists()


def test_background_sample_failure_preserves_diagnostics(library, monkeypatch):
    _, _, repo, path, uri = library
    repo.upsert(Video(path=uri, number=NUMBER, title="Stored title"))
    gallery = path.parent / "extrafanart"
    gallery.mkdir()
    _write_jpeg(gallery / "fanart1.jpg")
    metadata = {
        "source": "fixture",
        "sample_images": [f"https://example.test/{i}.jpg" for i in range(3)],
    }
    monkeypatch.setattr(enricher, "search_jav", lambda *_a, **_kw: metadata)
    monkeypatch.setattr(enricher, "download_image", lambda _url, dest, **_kw: (
        False if dest.endswith("fanart3.jpg") else _write_jpeg(dest)
    ))
    _reject_sample_updates(repo)

    received = [json.loads(event[6:]) for event in scanner._sample_backfill_generator(Event())]

    item, = (event for event in received if event["type"] == "result-item")
    summary = received[-1]["summary"]
    failed, = summary["failed_items"]
    assert item["success"] is False
    assert (summary["success"], summary["failed"]) == (0, 1)
    assert item["file_path"] == failed["path"] == uri
    for key, value in {
        "error_code": "db_write_failed",
        "error": t("runtime.samples.error_db_write_failed", "en"),
        "extrafanart_written": 1, "downloaded": 1, "skipped_existing": 1,
        "extrafanart_on_disk": 2, "download_failed": 1, "sample_urls_found": 3,
        "download_errors": [{"index": 3, "reason": "download_failed", "host": "example.test", "http_status": None}],
    }.items():
        assert item[key] == failed[key] == value
    assert (gallery / "fanart2.jpg").is_file()
    assert repo.get_by_path(uri).sample_images == []

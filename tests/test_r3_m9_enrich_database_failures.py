"""Enrichment should report persistence failures even after writing sidecars."""

import asyncio
from contextlib import closing
import json
import sqlite3
from threading import Event

import pytest
from PIL import Image

from core import enricher, readonly_assets
from core.database import Video, VideoRepository, init_db
from core.i18n import t
from core.path_utils import to_file_uri
from web.routers import scraper


NUMBER = "ABC-123"
METADATA = {
    "title": "New synthetic title",
    "maker": "Fixture studio",
    "cover": "https://example.test/cover.jpg",
    "sample_images": ["https://example.test/sample.jpg"],
    "source": "fixture",
}


@pytest.fixture
def library(tmp_path, monkeypatch):
    db = tmp_path / "library.db"
    init_db(db)
    repo = VideoRepository(db)
    config = {"general": {"locale": "en"}, "gallery": {}}
    monkeypatch.setattr(scraper, "load_config", lambda: config)
    monkeypatch.setattr(scraper, "VideoRepository", lambda: repo)
    monkeypatch.setattr(enricher, "VideoRepository", lambda: repo)
    def find_metadata(number, **_kwargs):
        return {"number": number, **METADATA}

    monkeypatch.setattr(scraper, "search_jav", find_metadata)
    monkeypatch.setattr(enricher, "search_jav", find_metadata)
    monkeypatch.setattr(scraper, "_emit_notif", lambda *_a, **_kw: None)
    monkeypatch.setattr(scraper.thumbnail_cache, "invalidate", lambda _path: None)

    def write_image(url, destination, **_kwargs):
        assert url in {METADATA["cover"], *METADATA["sample_images"]}
        with Image.new("RGB", (4, 4)) as image:
            image.save(destination, format="JPEG")
        return True

    monkeypatch.setattr(enricher, "download_image", write_image)
    monkeypatch.setattr(readonly_assets, "download_image", write_image)
    return repo, config


def _video(repo, path, number=NUMBER, title="Blocked title"):
    path.write_bytes(b"synthetic video")
    uri = to_file_uri(str(path))
    repo.upsert(Video(path=uri, number=number, title=title))
    return uri


def _reject_updates(repo, column):
    with closing(sqlite3.connect(repo.db_path)) as conn:
        conn.execute(f"""
            CREATE TRIGGER reject_update BEFORE UPDATE OF {column} ON videos
            WHEN OLD.title = 'Blocked title'
            BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END
        """)


@pytest.mark.parametrize("write_assets", [False, True])
def test_refresh_endpoint_keeps_sidecar_flags_when_upsert_fails(library, tmp_path, monkeypatch, write_assets):
    repo, _ = library
    path = tmp_path / "ABC-123.mp4"
    uri = _video(repo, path)
    _reject_updates(repo, "title")
    invalidated = []
    monkeypatch.setattr(scraper.thumbnail_cache, "invalidate", invalidated.append)
    monkeypatch.setattr(scraper, "_post_ingest_after_enrich", lambda *_args: pytest.fail("unexpected AI work"))
    monkeypatch.setattr(enricher, "schedule_focal_after_cover_write", lambda *_args: pytest.fail("unexpected focal update"))

    result = scraper.enrich_single_endpoint(scraper.EnrichRequest(
        file_path=uri,
        number=NUMBER,
        mode="refresh_full",
        overwrite_existing=True,
        write_nfo=write_assets,
        write_cover=write_assets,
        write_extrafanart=write_assets,
        metadata=METADATA,
    ))

    assert result == {
        "success": False,
        "reason": "error",
        "error": t("runtime.api.enrich_failed", "en"),
        "source_used": "fixture",
        "nfo_written": write_assets,
        "cover_written": write_assets,
        "extrafanart_written": int(write_assets),
        "fields_filled": [],
    }
    assert repo.get_by_path(uri).title == "Blocked title"
    assert repo.get_by_path(uri).sample_images == []
    assert invalidated == ([uri] if write_assets else [])
    assert path.with_suffix(".nfo").exists() is write_assets
    assert path.with_suffix(".jpg").exists() is write_assets
    assert (tmp_path / "extrafanart" / "fanart1.jpg").exists() is write_assets


def test_fill_missing_batch_counts_multipart_db_failure_once(library, tmp_path):
    repo, _ = library
    first = _video(repo, tmp_path / "ABC-123-cd1.mp4", title="First part")
    second = _video(repo, tmp_path / "ABC-123-cd2.mp4")
    next_video = _video(repo, tmp_path / "ABC-456.mp4", "ABC-456", title="Next video")
    _reject_updates(repo, "title")

    class Connected:
        async def is_disconnected(self):
            return False

    async def events():
        response = await scraper.batch_enrich_endpoint(Connected(), scraper.BatchEnrichRequest(
            mode="fill_missing",
            write_cover=False,
            items=[
                scraper.BatchEnrichItem(file_path=first, number=NUMBER, member_paths=[first, second]),
                scraper.BatchEnrichItem(file_path=next_video, number="ABC-456"),
            ],
        ))
        return [json.loads(event[6:]) async for event in response.body_iterator]

    received = asyncio.run(events())
    failed, completed = [event for event in received if event["type"] == "result-item"]
    assert failed["success"] is False
    assert failed["reason"] == "error"
    assert failed["nfo_written"] is True
    assert failed["fields_filled"] == []
    saved_member, failed_member = failed["member_results"]
    assert (saved_member["file_path"], saved_member["success"], saved_member["fields_filled"]) == (first, True, ["maker"])
    assert (failed_member["file_path"], failed_member["success"], failed_member["nfo_written"]) == (second, False, True)
    assert failed_member["fields_filled"] == []
    assert completed["success"] is True
    assert received[-1]["summary"] == {"total": 2, "success": 1, "failed": 1}
    assert all((tmp_path / f"ABC-123-cd{part}.nfo").is_file() for part in (1, 2))
    assert repo.get_by_path(first).maker == METADATA["maker"]
    assert not repo.get_by_path(second).maker
    assert repo.get_by_path(next_video).maker == METADATA["maker"]


def test_enrichment_retains_committed_fields_if_later_sync_fails(library, tmp_path, monkeypatch):
    repo, _ = library
    uri = _video(repo, tmp_path / "ABC-123.mp4")

    def fail_tags(_path, _tags):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(repo, "update_tags_if_changed", fail_tags)
    result = enricher.enrich_single(uri, NUMBER, write_cover=False, locale="en")

    assert result.success is False
    assert result.reason == "error"
    assert result.nfo_written is True
    assert result.fields_filled == ["maker"]
    assert repo.get_by_path(uri).maker == METADATA["maker"]


def test_refresh_preserves_user_tag_removed_after_read(library, tmp_path, monkeypatch):
    repo, _ = library
    uri = _video(repo, tmp_path / "ABC-123.mp4")
    assert repo.update_user_tags(uri, ["Old personal tag"])
    upsert = repo.upsert

    def upsert_after_tag_removal(video):
        assert repo.update_user_tags(uri, [])
        return upsert(video)

    monkeypatch.setattr(repo, "upsert", upsert_after_tag_removal)
    result = enricher.enrich_single(
        uri, NUMBER, mode="refresh_full", write_nfo=False, write_cover=False, locale="en",
    )

    assert result.success is True
    row = repo.get_by_path(uri)
    assert row.title == METADATA["title"]
    assert row.user_tags == []


def test_sidecar_result_reports_nfo_mtime_database_failure(library, tmp_path):
    repo, _ = library
    path = tmp_path / "ABC-123.mp4"
    uri = _video(repo, path)
    original_mtime = repo.get_by_path(uri).nfo_mtime
    _reject_updates(repo, "nfo_mtime")

    result = enricher.enrich_single(uri, NUMBER, mode="db_to_sidecar", write_cover=False, locale="en")

    assert result.success is False
    assert result.reason == "error"
    assert result.nfo_written is True
    assert path.with_suffix(".nfo").is_file()
    assert repo.get_by_path(uri).nfo_mtime == original_mtime


@pytest.mark.parametrize("missing_row", [False, True])
def test_writable_samples_report_db_failure_and_reuse_images(library, tmp_path, monkeypatch, missing_row):
    repo, _ = library
    path = tmp_path / "ABC-123.mp4"
    if missing_row:
        path.write_bytes(b"synthetic video")
        uri = to_file_uri(str(path))
    else:
        uri = _video(repo, path)
        _reject_updates(repo, "sample_images")
    request = scraper.FetchSamplesRequest(file_path=uri, number=NUMBER)

    failed = scraper.fetch_samples_endpoint(request)

    assert failed["success"] is False
    assert failed["error_code"] == "db_write_failed"
    assert failed["extrafanart_written"] == failed["downloaded"] == failed["extrafanart_on_disk"] == 1
    assert failed["source_used"] == "fixture"
    image = tmp_path / "extrafanart" / "fanart1.jpg"
    assert image.is_file()
    if missing_row:
        _video(repo, path)
    else:
        assert repo.get_by_path(uri).sample_images == []
        with closing(sqlite3.connect(repo.db_path)) as conn:
            conn.execute("DROP TRIGGER reject_update")
    monkeypatch.setattr(enricher, "download_image", lambda *_a, **_kw: pytest.fail("retried an existing image"))

    retried = scraper.fetch_samples_endpoint(request)

    assert retried["success"] is True
    assert retried["extrafanart_written"] == 0
    assert retried["skipped_existing"] == 1
    assert repo.get_by_path(uri).sample_images == [to_file_uri(str(image))]


def test_readonly_samples_report_missing_db_row_with_written_count(library, tmp_path, monkeypatch):
    repo, config = library
    path = tmp_path / "ABC-123.mp4"
    path.write_bytes(b"synthetic video")
    uri = to_file_uri(str(path))
    output = tmp_path / "output"
    config["scraper"] = {"external_manager": "kodi"}
    monkeypatch.setattr(scraper, "resolve_owning_output_root", lambda *_args: (
        None, str(output), to_file_uri(str(output)),
    ))

    result = scraper.fetch_samples_endpoint(scraper.FetchSamplesRequest(file_path=uri, number=NUMBER))

    assert repo.get_by_path(uri) is None
    assert result["success"] is False
    assert result["error_code"] == "db_write_failed"
    assert result["extrafanart_written"] == result["extrafanart_on_disk"] == 1
    assert len(list(output.rglob("fanart1.jpg"))) == 1


def test_cancelled_samples_do_not_persist_after_download(library, tmp_path, monkeypatch):
    repo, _ = library
    uri = _video(repo, tmp_path / "ABC-123.mp4")
    cancel = Event()
    write_samples = enricher._write_extrafanart

    def write_then_cancel(*args, **kwargs):
        written = write_samples(*args, **kwargs)
        cancel.set()
        return written

    monkeypatch.setattr(enricher, "_write_extrafanart", write_then_cancel)
    result = scraper.fetch_samples_for_backfill(scraper.FetchSamplesRequest(file_path=uri, number=NUMBER), cancel)

    assert result["success"] is False
    assert result["error_code"] == "cancelled"
    assert result["extrafanart_written"] == 1
    assert repo.get_by_path(uri).sample_images == []


def test_credit_origin_only_changes_when_actor_field_is_supplied(library, tmp_path):
    from core.mobile_cast import cast
    repo, _ = library
    path = tmp_path / "ABC-123.mp4"
    uri = _video(repo, path)
    for mode, actor, source, expected in [
        ("fill_missing", "A", "TestSite", "scrape:TestSite"),
        ("fill_missing", "B", "OtherSite", "scrape:TestSite"),
        ("refresh_full", "B", "OtherSite", "scrape:OtherSite"),
    ]:
        res = enricher.enrich_single(
            uri, NUMBER, mode=mode, write_nfo=False, write_cover=False, locale="en",
            scraper_data={"source": source, "title": "Fixture", "actors": [actor]},
        )
        assert res.success
        assert cast(repo.db_path, [uri])["source"] == expected

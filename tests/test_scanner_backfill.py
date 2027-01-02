from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from web.routers import scanner as scanner_router


def _drain_events(generator):
    events = []
    while True:
        try:
            raw = next(generator)
        except StopIteration:
            return events
        if not raw.startswith("data: "):
            continue
        events.append(json.loads(raw[6:].strip()))


def test_title_backfill_candidate_follows_active_target_language():
    assert scanner_router._is_untranslated_title_candidate(  # noqa: SLF001
        Video(path="file:///a.mp4", title="これは未翻訳です"),
        "zh-CN",
    ) is True
    assert scanner_router._is_untranslated_title_candidate(  # noqa: SLF001
        Video(path="file:///b.mp4", title="这是已翻译"),
        "zh-CN",
    ) is False
    assert scanner_router._is_untranslated_title_candidate(  # noqa: SLF001
        Video(path="file:///c.mp4", title="這是繁體標題"),
        "zh-CN",
    ) is True
    assert scanner_router._is_untranslated_title_candidate(  # noqa: SLF001
        Video(path="file:///d.mp4", title="English title"),
        "zh-CN",
    ) is True
    assert scanner_router._is_untranslated_title_candidate(  # noqa: SLF001
        Video(path="file:///e.mp4", title=""),
        "zh-CN",
    ) is False


def test_sample_backfill_candidate_requires_a_usable_stored_image():
    assert scanner_router._is_missing_sample_candidate(  # noqa: SLF001
        Video(path="file:///a.mp4", sample_images=[])
    ) is True
    assert scanner_router._is_missing_sample_candidate(  # noqa: SLF001
        Video(path="file:///b.mp4", sample_images=[""])
    ) is True
    assert scanner_router._is_missing_sample_candidate(  # noqa: SLF001
        Video(path="file:///c.mp4", sample_images=["file:///fanart1.jpg"])
    ) is False


def test_repository_backfill_queries_filter_at_storage_boundary(tmp_path):
    db_path = tmp_path / "db.sqlite"
    init_db(db_path)
    repo = VideoRepository(db_path)
    repo.upsert(Video(
        path="file:///A.mp4",
        number="A-1",
        title="これは未翻訳です",
        original_title="",
        sample_images=[],
    ))
    repo.upsert(Video(
        path="file:///B.mp4",
        number="B-1",
        title="これは処理済みです",
        original_title="已翻译",
        sample_images=["file:///fanart1.jpg"],
    ))
    repo.upsert(Video(
        path="file:///C.mp4",
        number="C-1",
        title="English title",
        original_title="",
        sample_images=[],
    ))

    assert [
        video.path for video in repo.get_untranslated_title_candidates()
    ] == ["file:///A.mp4", "file:///B.mp4", "file:///C.mp4"]
    assert [
        video.path for video in repo.get_missing_sample_candidates()
    ] == ["file:///A.mp4", "file:///C.mp4"]


def test_missing_check_reports_backfill_queues_even_when_nfo_and_cover_exist(
    tmp_path,
    monkeypatch,
):
    video_file = tmp_path / "ABC-201.mp4"
    video_file.write_bytes(b"video")
    nfo_file = tmp_path / "ABC-201.nfo"
    nfo_file.write_text("<movie />", encoding="utf-8")
    cover_file = tmp_path / "ABC-201.jpg"
    cover_file.write_bytes(b"cover")
    row = Video(
        path=to_file_uri(str(video_file)),
        number="ABC-201",
        title="未翻訳のタイトル",
        original_title="",
        nfo_mtime=1,
        cover_path=to_file_uri(str(cover_file)),
        sample_images=[],
    )

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_all(self):
            return [row]

    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {"gallery": {"path_mappings": {}}},
    )

    result = scanner_router.check_missing()

    assert result["success"] is True
    data = result["data"]
    assert data["total_missing"] == 0
    assert data["untranslated_titles"] == 1
    assert data["missing_samples"] == 1
    assert data["untranslated_title_items"][0]["number"] == "ABC-201"
    assert data["missing_sample_items"][0]["file_path"] == row.path


def test_title_backfill_generator_processes_only_missing_candidates(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    candidates = [
        Video(
            path=to_file_uri(str(tmp_path / "ABC-202.mp4")),
            number="ABC-202",
            title="これは未翻訳です",
        ),
        Video(
            path=to_file_uri(str(tmp_path / "ABC-203.mp4")),
            number="ABC-203",
            title="这是已翻译的标题",
            original_title="前一次保存的原文",
        ),
        Video(
            path=to_file_uri(str(tmp_path / "ABC-204.mp4")),
            number="ABC-204",
            title="English title",
        ),
    ]
    translated_paths = []

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_all(self):
            return candidates

    class FakeService:
        async def translate_or_raise(self, title, context):
            return {
                "これは未翻訳です": "这是未翻译",
                "English title": "英文标题",
            }[title]

    def fake_writeback(_repo, video, req, _config, _path_mappings):
        translated_paths.append(video.path)
        return {
            "success": True,
            "title": req.title,
            "original_title": video.title,
        }

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {
            "translate": {"enabled": True},
            "general": {"locale": "zh-CN"},
            "gallery": {"path_mappings": {}},
        },
    )
    monkeypatch.setattr(
        "web.routers.translate.get_translate_service",
        lambda: FakeService(),
    )
    monkeypatch.setattr(
        "web.routers.showcase._apply_title_writeback",
        fake_writeback,
    )

    events = _drain_events(
        scanner_router._title_backfill_generator(threading.Event())  # noqa: SLF001
    )

    # Concurrent file preflight may finish in either order.
    assert sorted(translated_paths) == [
        to_file_uri(str(tmp_path / "ABC-202.mp4")),
        to_file_uri(str(tmp_path / "ABC-204.mp4")),
    ]
    translation_logs = [
        event for event in events
        if event.get("type") == "log"
        and "これは未翻訳です → 这是未翻译" in event.get("message", "")
    ]
    assert len(translation_logs) == 1
    done = events[-1]
    assert done["type"] == "done"
    assert done["summary"]["success"] == 2
    assert done["summary"]["failed"] == 0


def test_title_backfill_rejects_model_refusal_without_writing_nfo(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    candidate = Video(
        path=to_file_uri(str(tmp_path / "ABC-207.mp4")),
        number="ABC-207",
        title=(
            "あの美術の先生が僕らのチ○ポをこんなに下品にしゃぶってくれる"
            "なんて夢みたいだ 明里つむぎ"
        ),
    )
    write_calls = []

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_all(self):
            return [candidate]

    class FakeService:
        target_language = "zh-CN"

        async def translate_or_raise(self, title, context):
            return (
                "抱歉，该标题涉及校园师生性内容，可能涉及未成年人，无法处理；"
                "其他标题欢迎再询。"
            )

    def fake_writeback(*args, **kwargs):
        write_calls.append((args, kwargs))
        return {"success": True}

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {
            "translate": {"enabled": True},
            "general": {"locale": "zh-CN"},
            "gallery": {"path_mappings": {}},
        },
    )
    monkeypatch.setattr(
        "web.routers.translate.get_translate_service",
        lambda: FakeService(),
    )
    monkeypatch.setattr(
        "web.routers.showcase._apply_title_writeback",
        fake_writeback,
    )

    events = _drain_events(
        scanner_router._title_backfill_generator(threading.Event())  # noqa: SLF001
    )

    assert write_calls == []
    result = next(
        event for event in events if event.get("type") == "result-item"
    )
    assert result["success"] is False
    assert result["error_code"] == "translation_refused"
    assert events[-1]["summary"]["failed_items"][0]["error_code"] == (
        "translation_refused"
    )
    assert events[-1]["summary"]["success"] == 0
    assert events[-1]["summary"]["failed"] == 1


def test_title_backfill_translates_concurrently_and_reports_progress(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    candidates = [
        Video(
            path=to_file_uri(str(tmp_path / f"ABC-{index}.mp4")),
            number=f"ABC-{index}",
            title=f"日本語タイトル{index}",
        )
        for index in range(1, 6)
    ]

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_all(self):
            return candidates

    class FakeService:
        def __init__(self):
            self.active = 0
            self.max_active = 0

        async def translate_or_raise(self, title, context):
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                await asyncio.sleep(0.03)
                return f"译文-{context['number']}"
            finally:
                self.active -= 1

    service = FakeService()

    def fake_writeback(_repo, video, req, _config, _path_mappings):
        return {
            "success": True,
            "title": req.title,
            "original_title": video.title,
        }

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        scanner_router,
        "load_config",
        lambda: {
            "translate": {"enabled": True},
            "general": {"locale": "zh-CN"},
            "gallery": {"path_mappings": {}},
        },
    )
    monkeypatch.setattr(
        "web.routers.translate.get_translate_service",
        lambda: service,
    )
    monkeypatch.setattr(
        "web.routers.showcase._apply_title_writeback",
        fake_writeback,
    )

    events = _drain_events(
        scanner_router._title_backfill_generator(threading.Event())  # noqa: SLF001
    )

    assert service.max_active == scanner_router._TITLE_BACKFILL_CONCURRENCY  # noqa: SLF001
    result_items = [
        event for event in events if event.get("type") == "result-item"
    ]
    assert len(result_items) == len(candidates)
    assert sorted(event["current"] for event in result_items) == [1, 2, 3, 4, 5]
    assert all(event["title"].startswith("译文-") for event in result_items)


@pytest.mark.parametrize("source", ["auto", "javbus"])
def test_sample_backfill_generator_skips_rows_with_existing_samples(
    tmp_path,
    monkeypatch,
    source,
):
    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    missing = Video(
        path="file:///ABC-205.mp4",
        number="ABC-205",
        title="Missing samples",
        sample_images=[],
    )
    present = Video(
        path="file:///ABC-206.mp4",
        number="ABC-206",
        title="Has samples",
        sample_images=["file:///extrafanart/fanart1.jpg"],
    )
    fetched_paths = []

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_missing_sample_candidates(self):
            return [missing, present]

    def fake_fetch(req, _cancel_event):
        assert req.source == source
        fetched_paths.append(req.file_path)
        return {
            "success": True,
            "downloaded": 2,
            "skipped_existing": 0,
            "extrafanart_on_disk": 2,
        }

    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        "web.routers.scraper.fetch_samples_for_backfill",
        fake_fetch,
    )

    monkeypatch.setattr(scanner_router, "load_config", lambda: {
        "sources": [{"id": "javbus", "enabled": True}],
    })
    events = _drain_events(
        scanner_router._sample_backfill_generator(threading.Event(), source=source)  # noqa: SLF001
    )

    assert fetched_paths == ["file:///ABC-205.mp4"]
    sample_logs = [
        event for event in events
        if event.get("type") == "log"
        and "ABC-205" in event.get("message", "")
        and "下载 2 张" in event.get("message", "")
    ]
    assert len(sample_logs) == 1
    done = events[-1]
    assert done["type"] == "done"
    assert done["summary"]["success"] == 1
    assert done["summary"]["failed"] == 0


def test_sample_backfill_fetches_concurrently_and_logs_progress(
    tmp_path,
    monkeypatch,
):
    db_path = tmp_path / "db.sqlite"
    db_path.write_bytes(b"")
    candidates = [
        Video(
            path=to_file_uri(str(tmp_path / f"ABC-{index}.mp4")),
            number=f"ABC-{index}",
            title=f"Missing samples {index}",
            sample_images=[],
        )
        for index in range(1, 6)
    ]

    class FakeRepo:
        def __init__(self, _db_path):
            pass

        def get_missing_sample_candidates(self):
            return candidates

    class FakeFetcher:
        def __init__(self):
            self.active = 0
            self.max_active = 0
            self.lock = threading.Lock()
            self.paths = []

        def __call__(self, req, _cancel_event):
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                self.paths.append(req.file_path)
            try:
                time.sleep(0.03)
                return {
                    "success": True,
                    "downloaded": 2,
                    "skipped_existing": 0,
                    "extrafanart_on_disk": 2,
                }
            finally:
                with self.lock:
                    self.active -= 1

    # Scope the five synthetic rows to the library being tested. An empty
    # directory selection explicitly excludes all records.
    monkeypatch.setattr(scanner_router, "load_config",
                        lambda: {"gallery": {"directories": [str(tmp_path)]}})
    fetcher = FakeFetcher()
    monkeypatch.setattr(scanner_router, "get_db_path", lambda: db_path)
    monkeypatch.setattr(scanner_router, "VideoRepository", FakeRepo)
    monkeypatch.setattr(
        "web.routers.scraper.fetch_samples_for_backfill",
        fetcher,
    )

    events = _drain_events(
        scanner_router._sample_backfill_generator(threading.Event())  # noqa: SLF001
    )

    assert fetcher.max_active == scanner_router._SAMPLE_BACKFILL_CONCURRENCY  # noqa: SLF001
    result_items = [
        event for event in events if event.get("type") == "result-item"
    ]
    assert len(result_items) == len(candidates)
    assert sorted(event["current"] for event in result_items) == [1, 2, 3, 4, 5]
    progress_logs = [
        event for event in events
        if event.get("type") == "log"
        and "下载 2 张" in event.get("message", "")
    ]
    assert len(progress_logs) == len(candidates)
    assert any(event["message"].startswith("[1/5]") for event in progress_logs)

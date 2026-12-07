import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from web.routers import showcase


@pytest.fixture
def detect(monkeypatch, tmp_path):
    cover = tmp_path / 'cover.jpg'
    cover.touch()
    row = SimpleNamespace(path='file:///library/video', cover_path='file:///library/cover.jpg')
    repo = Mock()
    repo.get_by_path.return_value = row
    monkeypatch.setattr(showcase, 'init_db', Mock())
    monkeypatch.setattr(showcase, 'get_db_path', lambda: cover)
    monkeypatch.setattr(showcase, 'VideoRepository', lambda _: repo)
    monkeypatch.setattr(showcase, 'load_config', lambda: {})
    monkeypatch.setattr(showcase, '_showcase_locale', lambda *args: 'en')
    monkeypatch.setattr(showcase, 'get_configured_gallery_dirs', lambda _: (['file:///library'], {}))
    monkeypatch.setattr(showcase, 'uri_to_local_fs_path', lambda *_: str(cover))
    monkeypatch.setattr(showcase.device_state, 'is_disabled_in', lambda _: False)
    monkeypatch.setattr(showcase.device_state, 'classify_manual_reason', lambda *_: '')
    monkeypatch.setattr(showcase, '_manual_detect_slot', threading.BoundedSemaphore(1))
    def call():
        response = showcase.detect_video_focal(showcase.DetectFocalRequest(path=row.path))
        return json.loads(response.body)
    return call


def test_cancelled_waiter_and_timeout_leave_slot_with_running_worker(monkeypatch, detect):
    started, release = threading.Event(), threading.Event()
    def detector(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return SimpleNamespace(kind='NONE')
    run = Mock(side_effect=detector)
    monkeypatch.setattr(showcase, 'run_detection', run)
    with ThreadPoolExecutor(1) as executor:
        monkeypatch.setattr(showcase, '_manual_detect_executor', executor)
        monkeypatch.setattr(showcase, '_MANUAL_DETECT_WALL_BUDGET_S', 4)
        async def exercise():
            waiter = asyncio.create_task(asyncio.to_thread(detect))
            try:
                assert await asyncio.to_thread(started.wait, 3)
                assert waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
                assert waiter.cancelled()
                assert detect()['reason'] == 'still_detecting'
            finally:
                release.set()
        asyncio.run(exercise())
        executor.submit(lambda: None).result(timeout=3)
        assert run.call_count == 1
        assert detect()['reason'] == ''
        assert run.call_count == 2


def test_timeout_rejects_new_work_before_submit(monkeypatch, detect):
    from concurrent.futures import Future
    future = Future()
    submit = Mock(return_value=future)
    monkeypatch.setattr(showcase, '_manual_detect_executor', SimpleNamespace(submit=submit))
    monkeypatch.setattr(showcase, '_MANUAL_DETECT_WALL_BUDGET_S', 0)
    assert detect()['reason'] == detect()['reason'] == 'still_detecting'
    submit.assert_called_once()
    assert future.cancel()  # cancelled before starting; slot becomes available
    next_future = Future()
    next_future.set_result(SimpleNamespace(kind='NONE'))
    submit.return_value = next_future
    assert detect()['reason'] == ''


def test_submit_failure_releases_slot(monkeypatch, detect):
    submit = Mock(side_effect=RuntimeError('submission failed'))
    monkeypatch.setattr(showcase, '_manual_detect_executor', SimpleNamespace(submit=submit))
    assert not detect()['success']
    assert not detect()['success']
    assert submit.call_count == 2

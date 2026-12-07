import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from core import generate_state as jobs
from web.routers import scanner


@pytest.fixture
def cache(monkeypatch):
    plans = {}
    monkeypatch.setattr(scanner, '_rename_plan_cache', plans)
    return plans


def plan(key='preview'):
    return {'plan_id': key, 'summary': {'conflicts': 0}, 'items': []}


@pytest.mark.parametrize('scope,executor', [
    ('files', 'execute_rename_plan'), ('folders', 'execute_folder_rename_plan'),
    ('combined', 'execute_combined_rename_plan'),
])
def test_rename_owns_registry_and_backup_lock_until_worker_exits(monkeypatch, cache, tmp_path, scope, executor):
    entered, release = threading.Event(), threading.Event()
    preview = plan()
    scanner._remember_rename_plan(preview)
    monkeypatch.setattr(scanner, 'get_db_path', lambda: tmp_path / 'mock.db')
    monkeypatch.setattr(scanner, 'VideoRepository', Mock())
    monkeypatch.setattr(scanner, '_build_current_rename_plan', lambda _: preview)
    monkeypatch.setattr(scanner, 'validate_combined_rename_plan', lambda _: True)

    def execute(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return {'success': True}

    monkeypatch.setattr(scanner, executor, execute)
    request = scanner.RenameExecuteRequest(scope=scope, plan_id='preview')
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(scanner.rename_execute, request)
        try:
            assert entered.wait(5)
            assert scanner._rename_execute_lock.locked()
            assert jobs.try_begin_switch() == 'generate_in_progress'
            assert not jobs.try_mark_generate_active(object())
            assert scanner.rename_execute(request)['error'] == 'rename_already_running'
        finally:
            release.set()
        assert future.result()['success']
    assert not jobs.is_generate_in_progress()
    assert not scanner._rename_execute_lock.locked()


@pytest.mark.parametrize('blocker', ['switch', 'generate'])
def test_busy_refusal_preserves_plan_and_other_owner(cache, blocker):
    scanner._remember_rename_plan(plan())
    owner = object()
    if blocker == 'switch':
        assert jobs.try_begin_switch() is None
    else:
        assert jobs.try_mark_generate_active(owner)
    try:
        result = scanner.rename_execute(scanner.RenameExecuteRequest(scope='combined', plan_id='preview'))
        assert not result['success'] and 'preview' in cache
        assert not scanner._rename_execute_lock.locked()
        assert jobs.try_begin_switch() == ('switch_in_progress' if blocker == 'switch' else 'generate_in_progress')
    finally:
        if blocker == 'switch':
            jobs.end_switch()
        else:
            jobs.mark_generate_done(owner)


@pytest.mark.parametrize('case', ['expired', 'missing', 'cancelled', 'conflicts', 'changed', 'exception', 'rollback'])
def test_combined_exits_release_both_guards(monkeypatch, cache, tmp_path, case, caplog):
    preview = plan()
    preview['cancelled'] = case == 'cancelled'
    preview['summary']['conflicts'] = int(case == 'conflicts')
    if case != 'missing':
        scanner._remember_rename_plan(preview)
    if case == 'expired':
        cache['preview'] = (0, preview)
        monkeypatch.setattr(scanner, '_RENAME_PLAN_TTL_SECONDS', 0)
    monkeypatch.setattr(scanner, 'get_db_path', lambda: tmp_path / 'mock.db')
    monkeypatch.setattr(scanner, 'VideoRepository', Mock())
    monkeypatch.setattr(scanner, 'validate_combined_rename_plan', lambda _: case != 'changed')
    failure = {'success': False, 'error': 'private-marker', 'rollback_ok': False, 'rollback_errors': ['private-marker']}
    execute = Mock(side_effect=RuntimeError('private-marker')) if case == 'exception' else Mock(return_value=failure)
    monkeypatch.setattr(scanner, 'execute_combined_rename_plan', execute)
    result = scanner.rename_execute(scanner.RenameExecuteRequest(scope='combined', plan_id='preview'))
    assert not result['success']
    assert 'private-marker' not in repr(result) + caplog.text
    assert not jobs.is_generate_in_progress() and not scanner._rename_execute_lock.locked()
    assert not cache


def test_cache_prunes_expiry_and_retains_four_newest(monkeypatch, cache):
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda i: scanner._remember_rename_plan(plan(str(i))), range(30)))
    assert len(cache) == 4
    cache['old'] = (0, plan('old'))
    scanner._remember_rename_plan(plan('new'))
    assert 'old' not in cache and 'new' in cache and len(cache) == 4


def test_cache_iteration_insert_and_claim_hold_same_lock(monkeypatch, tmp_path):
    class CheckedCache(dict):
        def items(self):
            assert scanner._rename_plan_cache_lock.locked()
            return super().items()

        def __setitem__(self, key, value):
            assert scanner._rename_plan_cache_lock.locked()
            super().__setitem__(key, value)

        def pop(self, key, default):
            assert scanner._rename_plan_cache_lock.locked()
            return super().pop(key, default)

    monkeypatch.setattr(scanner, '_rename_plan_cache', CheckedCache())
    monkeypatch.setattr(scanner, 'get_db_path', lambda: tmp_path / 'fixture.db')
    scanner._remember_rename_plan({**plan(), 'cancelled': True})
    request = scanner.RenameExecuteRequest(scope='combined', plan_id='preview')
    assert scanner.rename_execute(request)['error'] == 'plan_cancelled'
    assert scanner.rename_execute(request)['error'] == 'plan_expired'

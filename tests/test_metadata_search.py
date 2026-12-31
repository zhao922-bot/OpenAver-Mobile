"""End-to-end search handlers with deterministic local transports."""
import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import scraper
from core.scrapers.errors import SourceBlocked, SourceUnreachable
from web.routers import search as api


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    cfg = {'general': {'locale': 'zh-CN'}}
    for mod in (api, scraper):
        monkeypatch.setattr(mod, 'load_config', lambda: cfg)
    monkeypatch.setattr(api, 'mark_manual_activity', lambda: None)
    monkeypatch.setattr(api, 'prefetch_dmm', Mock(return_value=SimpleNamespace(outcomes={})))
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: ['javbus', 'jav321'])
    monkeypatch.setattr('core.maker_names.known_makers', lambda: frozenset())


def batch(*numbers):
    return api.batch_search(api.BatchSearchRequest(numbers=list(numbers)))


def test_batch_deduplicates_full_ids_without_sorting_by_network_speed(monkeypatch):
    second = threading.Event()
    calls = []

    def lookup(number, *args, **kwargs):
        calls.append(number)
        if number == 'ABC-123':
            assert second.wait(2)
        else:
            second.set()
        return [dict(number=number, title='Fixture')]

    monkeypatch.setattr(api, 'smart_search', lookup)
    reply = batch('ABC-123', 'ABC-124', 'abc123', 'ＡＢＣ－１２３', 'ABC_123', 'FC2-PPV-123456', 'fc2-123456')
    assert list(reply['results']) == ['ABC-123', 'ABC-124', 'FC2-123456']
    assert sorted(calls) == list(reply['results'])
    assert reply['summary'] == {'total': 3, 'found': 3, 'not_found': 0}


def test_batch_only_normalizes_complete_numbers(monkeypatch):
    monkeypatch.setattr(api, 'smart_search', Mock(return_value=[]))
    reply = batch('ABC', 'ABC-12', 'ABC12', 'ABC-123 notes', 'abc123')
    assert list(reply['results']) == ['ABC', 'ABC-12', 'ABC12', 'ABC-123 NOTES', 'ABC-123']


def test_batch_separates_access_failures_from_clean_misses(monkeypatch):
    def lookup(number, source, **kwargs):
        if number == 'ABC-123':
            raise SourceUnreachable('https://fixture.invalid/?token=private')
        if number == 'ABC-125':
            return dict(number=number, source=source, title='Fixture')

    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    result = batch('ABC-123', 'ABC-124', 'ABC-125')
    assert result['summary'] == {'total': 3, 'found': 1, 'not_found': 1, 'failed': 1}
    assert result['results']['ABC-123']['error'] and 'private' not in str(result)
    assert result['results']['ABC-124'] == {'found': False}
    assert result['results']['ABC-125']['found']


def test_unexpected_task_exception_is_not_a_miss(monkeypatch):
    monkeypatch.setattr(api, 'smart_search', Mock(side_effect=TimeoutError('private')))
    result = batch('ABC-123')
    assert result['summary']['failed'] == 1 and result['summary']['not_found'] == 0
    assert result['results']['ABC-123']['error'] and 'private' not in str(result)


def test_batch_throttle_is_scoped_and_fallback_success_wins(monkeypatch):
    calls = []

    def lookup(number, source, **kwargs):
        calls.append(source)
        if source == 'javbus':
            raise SourceBlocked('private', status_code=429)
        return dict(number=number, source=source, title='Good')

    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    result = batch(*(f'ABC-{i}' for i in range(100, 113)))
    assert result['summary'] == {'total': 13, 'found': 13, 'not_found': 0}
    assert 1 <= calls.count('javbus') <= 2  # one other worker may already be in flight
    assert calls.count('jav321') == 13
    calls.clear()
    batch('ABC-123')
    assert calls == ['javbus', 'jav321']


async def _stream(disconnected):
    response = await api.search_stream(
        request=SimpleNamespace(is_disconnected=disconnected), q='ABC-123', limit=10, offset=0,
        maker_key=None, maker=None, spellings=None, cursor=None, dmm=None)
    return [json.loads(line.removeprefix('data: ')) async for line in response.body_iterator]


def test_stream_reports_an_access_failure_without_sending_server_text(monkeypatch):
    async def connected():
        return False

    lookup = Mock(side_effect=SourceBlocked('private', status_code=429))
    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    events = asyncio.run(_stream(connected))
    assert events[-1]['type'] == 'error'
    assert '429' in events[-1]['message'] and 'private' not in str(events)


def test_stream_disconnect_stops_before_next_site(monkeypatch):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls = []
    original = api.smart_search

    def run(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        finally:
            finished.set()

    def lookup(number, source, **kwargs):
        calls.append(source)
        started.set()
        release.wait(2)

    async def disconnected():
        assert await asyncio.to_thread(started.wait, 1)
        return True

    monkeypatch.setattr(api, 'smart_search', run)
    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    try:
        asyncio.run(_stream(disconnected))
    finally:
        release.set()
    assert finished.wait(2)
    assert calls == ['javbus']


def test_batch_post_and_disconnect_cancel_queued_numbers(monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []

    def lookup(number, source, **kwargs):
        calls.append((number, source))
        started.set()
        release.wait(2)
        return None

    async def disconnected():
        assert await asyncio.to_thread(started.wait, 1)
        return True

    async def run():
        body = api.BatchSearchRequest(numbers=[f'ABC-{n}' for n in range(100, 120)])
        request = SimpleNamespace(is_disconnected=disconnected)
        task = asyncio.create_task(api.batch_search_endpoint(body, request))
        try:
            for _ in range(100):
                if api.prefetch_dmm.called:
                    break
                await asyncio.sleep(.005)
            cancel = api.prefetch_dmm.call_args.kwargs['cancel_event']
            assert await asyncio.to_thread(cancel.wait, 1)
        finally:
            release.set()
        await task

    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    asyncio.run(run())
    assert 1 <= len(calls) <= api._BATCH_MAX_WORKERS
    assert all(site == 'javbus' for _, site in calls)


def test_batch_http_contract(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(api.router)
    monkeypatch.setattr(scraper, 'search_jav_single_source', Mock(return_value=None))
    with TestClient(app) as client:
        response = client.post('/api/batch-search', json={'numbers': ['ABC-123', 'ABC123']})
        assert response.status_code == 200
        assert response.json()['summary'] == {'total': 1, 'found': 0, 'not_found': 1}
        assert client.post('/api/batch-search', json={'numbers': []}).status_code == 400
        numbers = [f'ABC-{n}' for n in range(100, 151)]
        assert client.post('/api/batch-search', json={'numbers': numbers}).status_code == 422



def test_batch_does_not_expand_incomplete_ids_to_unrelated_movies(monkeypatch):
    partial = Mock(return_value=[dict(number='ABC-129', title='Unrelated')])
    monkeypatch.setattr(scraper, 'search_partial', partial)
    monkeypatch.setattr(scraper, 'search_jav_single_source',
                        lambda number, source, **kw: dict(number=number, source=source, title='Match'))
    result = batch('ABC-12', 'ABC-123')
    assert result['results']['ABC-123']['found']
    assert not result['results']['ABC-12']['found']
    assert '完整番号' in result['results']['ABC-12']['error']
    assert result['summary'] == dict(total=2, found=1, not_found=0, failed=1)
    partial.assert_not_called()
    assert not api.prefetch_dmm.called
    assert scraper.smart_search('ABC-12')[0]['number'] == 'ABC-129'


def test_batch_rechecks_returned_identity_and_drops_nonmatching_fields(monkeypatch):
    monkeypatch.setattr(api, 'smart_search', Mock(return_value=[dict(number='ABC-124', title='Other')]))
    result = batch('ABC-123')
    assert result['summary'] == dict(total=1, found=0, not_found=0, failed=1)
    assert '番号' in result['results']['ABC-123']['error']
    assert 'Other' not in str(result) and 'ABC-124' not in str(result)


def test_batch_filenames_and_aliases_share_one_lookup_while_preserving_input_keys(monkeypatch):
    search = Mock(return_value=[dict(number='ABC-123', title='Same')])
    monkeypatch.setattr(api, 'smart_search', search)
    result = batch('abc-123', 'ABC-123.mp4', 'ABC-123.mkv')
    assert list(result['results']) == ['ABC-123', 'ABC-123.MP4', 'ABC-123.MKV']
    assert all(item['found'] for item in result['results'].values())
    assert search.call_count == 1
    assert search.call_args.args[0] == 'ABC-123'

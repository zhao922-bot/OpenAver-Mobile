"""Offline DMM protocol and mobile batch integration tests."""
from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree import ElementTree

import pytest
import requests

from core import element_backfill as fields, enricher, mobile_name_online as online, scraper
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from core.scrapers import dmm, source_health
from core.scrapers.errors import SourceBlocked, SourceUnreachable
from core.scrapers.models import ScraperConfig
from core.search_providers.dmm import DMMProvider
from core.search_providers.types import EntityRef, Kind, Window
from web.routers import search
from web.routers import scraper as enrich_api


def detail(cid, number, title='山の風'):
    return {
        'id': cid, 'title': title, 'makerContentId': number, 'makerReleasedAt': '2026-05-05T00:00:00',
        'actresses': [None, {'name': '山田（旧名）'}], 'directors': [{'id': 'd', 'name': '監督'}],
        'series': {'id': 's', 'name': '連作'}, 'label': {'id': 'l', 'name': '首都'},
        'maker': {'name': 'Studio'}, 'description': 'Sample plot', 'duration': 3660,
        'packageImage': {'largeUrl': 'https://example.invalid/cover.jpg'},
        'sampleImages': [{'imageUrl': 'https://example.invalid/test-1.jpg'}],
        'genres': [{'name': '公園'}],
    }


def discovered(*cids):
    return {'result': {'contents': [{'id': cid} for cid in cids]}}


def ids(query):
    return re.findall(r'ppvContent\(id: "([^"]+)"\)', query)


@pytest.fixture
def api(monkeypatch, tmp_path):
    """Keep request construction, parsing, source cooldown and provider code real."""
    monkeypatch.setenv('OPENAVER_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(source_health, '_deadlines', {})
    monkeypatch.setattr(source_health, '_loaded', None)
    monkeypatch.setattr(dmm.DMMScraper, '_prefix_map', lambda self: {})
    monkeypatch.setattr('core.scrapers.base.ScraperConfig', lambda: ScraperConfig(delay=0))
    monkeypatch.setattr(scraper, 'load_config', lambda: {})
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: ['dmm'])
    monkeypatch.setattr('core.config.load_config', lambda: {})
    calls = []
    responses = []

    def send(session, request, **kwargs):
        assert request.url == dmm.DMMScraper.API_URL
        payload = json.loads(request.body)
        calls.append(payload['query'])
        if not responses:
            raise AssertionError('unexpected request')
        item = responses.pop(0)
        if callable(item):
            item = item(payload)
        if isinstance(item, Exception):
            raise item
        status, body = item if isinstance(item, tuple) else (200, {'data': item})
        resp = requests.Response()
        resp.status_code = status
        resp._content = json.dumps(body).encode('utf-8')
        resp.headers['Content-Type'] = 'application/json'
        resp._content_consumed = True
        return resp

    monkeypatch.setattr(requests.Session, 'send', send)
    return calls, responses, dmm.DMMScraper(ScraperConfig(delay=0))


def test_batch_groups_50_unique_numbers_and_binds_aliases_by_index(api):
    calls, replies, client = api
    numbers = [f'XYZ-{i:03}' for i in range(1, 52)]
    replies.extend([
        {f'a{i - 1}': detail(f'xyz{i:05}', f'XYZ-{i:03}') for i in range(50, 0, -1)},
        {'a0': detail('xyz00051', 'XYZ-051')},
    ])
    result = client.search_many([' xyz001 ', *numbers, 'FC2-1234567', 'h_123xyz300', ''])
    assert [len(ids(q)) for q in calls] == [50, 1]
    assert list(result) == numbers
    assert [v.number for v in result.values()] == numbers


def test_retry_only_unresolved_ids_with_strict_number_and_series_guards(api):
    calls, replies, client = api
    replies.extend([
        {'a0': detail('aaa00001', 'AAA-001'), 'a1': detail('bbb00002', 'XYZ-999'), 'a2': None},
        {'a0': detail('bbb002', 'BBB-002'), 'a1': detail('ccc003', 'CCC-004')},
        {'a0': discovered('dccc003', 'h_12ccc003')},
        {'a0': detail('h_12ccc003', 'CCC-888')},
    ])
    result = client.search_many(['AAA-001', 'BBB-002', 'CCC-003'])
    assert [ids(q) for q in calls] == [
        ['aaa00001', 'bbb00002', 'ccc00003'], ['bbb002', 'ccc003'], [], ['h_12ccc003'],
    ]
    assert 'queryWord: "CCC 003"' in calls[2]
    assert result['AAA-001'].number == 'AAA-001'
    assert result['BBB-002'].number == 'BBB-002'
    assert result['CCC-003'] is None


def test_title_only_search_has_no_artwork_probes_and_does_not_cache_missing_alias(api):
    calls, replies, client = api
    replies.extend([
        {'a0': {'id': 'abc00123', 'makerContentId': 'ABC-123', 'title': '星の夜'}, 'a1': None, 'a2': None},
        {'a0': None, 'a1': None},
        {'a0': discovered()},
    ])
    result = client.search_many(['ABC-123', 'ABC-124', 'ABC-125'], title_only=True)
    assert result['ABC-123'].title == '星の夜'
    assert result['ABC-124'] is None
    assert 'ABC-125' not in result
    assert len(calls) == 3
    assert all('packageImage' not in q and 'reviewSummary' not in q and 'genres' not in q for q in calls)


def test_partial_graphql_data_and_one_schema_retry_preserve_usable_details(api):
    calls, replies, client = api
    replies.extend([
        (422, {'errors': [{'message': 'Cannot query field "sampleImages" on type "Video"'}]}),
        (200, {'errors': [{'path': ['a1']}], 'data': {
            'a0': detail('abc00123', 'ABC-123'), 'r0': {'average': '4.25'},
            'a1': None, 'a2': detail('wrong-id', 'XYZ-999'),
        }}),
    ])
    result = client.fetch_details(['abc00123', 'abc00124', 'abc00125', 'abc00123'])
    assert len(calls) == 2 and 'sampleImages' in calls[0] and 'sampleImages' not in calls[1]
    assert 'genres' in calls[1] and 'reviewSummary' in calls[1]
    assert list(result) == ['abc00123']
    facts, video = result['abc00123']
    assert facts.series.id == 's' and facts.directors[0].name == '監督'
    assert video.title == '山の風' and video.date == '2026-05-05' and video.duration == 61
    assert video.sample_images == [] and video.rating == 4.25 and video.tags == ['公園']
    assert video.actresses[0].name == '山田' and video.summary == 'Sample plot'


@pytest.mark.parametrize('failure, expected', [
    ((429, {}), SourceBlocked), (requests.Timeout(), SourceUnreachable),
    ((426, {}), source_health.VersionRejected),
])
def test_network_failure_keeps_prior_hits_and_stops_remaining_batches(api, failure, expected):
    calls, replies, client = api
    replies.extend([{'a0': detail('abc00001', 'ABC-001')}, failure])
    result = client.search_many(f'ABC-{i:03}' for i in range(1, 53))
    assert len(calls) == 2
    assert result.pop('ABC-001').number == 'ABC-001'
    assert len(result) == 51 and set(result.values()) == {expected}


def test_cancel_during_request_stops_retries_and_later_chunks(api):
    calls, replies, client = api
    cancel = threading.Event()

    def cancel_now(payload):
        cancel.set()
        return {'a0': detail('abc00001', 'ABC-001')}

    replies.append(cancel_now)
    result = client.search_many([f'ABC-{i:03}' for i in range(1, 52)], cancel_event=cancel)
    assert list(result) == ['ABC-001']
    assert len(calls) == 1


def test_provider_returns_full_and_shallow_cards_without_per_item_requests(api):
    calls, replies, client = api
    replies.extend([
        {'legacySearchPPV': {'result': {'pageInfo': {'totalCount': 8, 'hasNext': True}, 'contents': [
            {'id': 'abc00123', 'title': 'First'}, {'id': 'abc00124', 'title': 'Second'},
        ]}}},
        {'a0': detail('abc00123', 'ABC-123'), 'r0': {'average': 4.25}, 'a1': None},
    ])
    provider = DMMProvider(client)
    ref = EntityRef(Kind.SERIES, 's', '連作')
    page = provider.list_entity(ref, Window(0, 2))
    first, second = [provider.enrich(item, ref) for item in page.items]
    assert len(calls) == 2 and len(ids(calls[1])) == 2
    assert page.has_next and page.total == 8
    assert first.belongs and first.card['title'] == '山の風'
    assert first.card['sample_images'] == ['https://example.invalid/testjp-1.jpg']
    assert first.card['_summary'] == 'Sample plot' and first.card['_rating'] == 4.25
    assert not second.belongs and second.card['title'] == 'Second' and second.card['number'] == 'ABC-124'


def test_legacy_keyword_lookup_falls_back_to_list_rows_when_details_are_blocked(api):
    calls, replies, client = api
    replies.extend([
        {'legacySearchPPV': {'result': {'contents': [
            {'id': 'abc00123', 'title': 'First'}, {'id': 'abc00124', 'title': 'Second'},
        ]}}},
        (403, {}),
    ])
    results = client.search_by_keyword('topic')
    assert [v.title for v in results] == ['First', 'Second']
    assert len(calls) == 2 and ids(calls[1]) == ['abc00123', 'abc00124']


def test_schema_retry_removes_all_optional_groups_when_error_is_unknown(api):
    calls, replies, client = api
    replies.extend([(422, {'errors': [{'message': 'schema'}]}), (422, {})])
    with pytest.raises(SourceUnreachable):
        client.fetch_details(['abc00123'])
    assert len(calls) == 2
    assert not any(key in calls[1] for key in ('sampleImages', 'genres', 'reviewSummary'))


def test_batch_search_uses_one_prefetch_in_workers_and_keeps_single_query_independent(api, monkeypatch):
    calls, replies, client = api
    replies.append({'a0': detail('abc00123', 'ABC-123'), 'a1': detail('xyz00456', 'XYZ-456')})
    result = search.batch_search(search.BatchSearchRequest(
        numbers=['abc-123', ' ABC-123 ', 'XYZ-456'], include_covers=False,
    ))
    assert len(calls) == 1 and ids(calls[0]) == ['abc00123', 'xyz00456']
    assert result['summary'] == {'found': 2, 'not_found': 0, 'total': 2}
    card = result['results']['ABC-123']
    assert card['original_title'] == '山の風' and card['source'] == 'dmm'
    assert not {'cover', 'cover_url', 'preview_cover_url'}.intersection(card)
    monkeypatch.setattr(client, '_fetch_by_id', lambda cid: dmm.Video(number='ABC-123', title='New'))
    assert client.search('ABC-123').title == 'New'


def test_unsupported_batch_query_retries_via_ordinary_single_search(api, monkeypatch):
    calls, replies, _ = api
    replies.extend([(422, {}), (422, {})])
    monkeypatch.setattr(dmm.DMMScraper, '_fetch_by_id', lambda self, cid: dmm.Video(
        number=self._content_id_to_number(cid), title='Compatibility', source='dmm', maker='Test',
    ))
    result = search.batch_search(search.BatchSearchRequest(numbers=['ABC-123', 'XYZ-124']))
    assert result['summary']['found'] == 2
    assert result['results']['ABC-123']['title'] == 'Compatibility'
    assert len(calls) == 2


def test_bad_detail_keeps_list_title_and_nonfinite_rating_cannot_break_json(api):
    _, replies, client = api
    replies.extend([
        {'legacySearchPPV': {'result': {'contents': [
            {'id': 'abc00123', 'title': 'First'}, {'id': 'abc00124', 'title': 'Second'},
        ]}}},
        {'a0': detail('abc00123', 'ABC-123', None), 'r1': {'average': 'NaN'},
         'a1': detail('abc00124', 'ABC-124')},
    ])
    provider = DMMProvider(client)
    cards = provider.run(Kind.KEYWORD, 'topic', Window(0, 2))
    assert [card['title'] for card in cards] == ['First', '山の風']
    json.dumps(cards, allow_nan=False)


@pytest.mark.parametrize('order', [('dmm', 'javbus'), ('javbus', 'dmm')])
def test_batch_search_respects_auto_source_order_and_blocked_fallback(api, monkeypatch, order):
    calls, replies, _ = api
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: list(order))
    monkeypatch.setattr(scraper, 'JavBusScraper', lambda lang: SimpleNamespace(
        search=lambda number: dmm.Video(number=number, title=lang, source='javbus', maker='Studio'),
    ))
    monkeypatch.setattr(scraper, 'get_javbus_lang', lambda: 'ja')
    replies.append((429, {}))
    result = search.batch_search(search.BatchSearchRequest(numbers=['AAA-001', 'BBB-002']))
    assert len(calls) == int(order[0] == 'dmm')
    assert result['summary']['found'] == 2
    assert all(card['source'] == 'javbus' and card['title'] == 'ja' for card in result['results'].values())


def test_explicit_prefetch_api_preserves_raw_keys_and_skips_non_dmm_queries(api, monkeypatch):
    calls, replies, _ = api
    monkeypatch.setattr(search, 'mark_manual_activity', lambda: None)
    replies.extend([
        {'a0': detail('abc00123', 'ABC-123'), 'a1': None}, {'a0': None}, {'a0': discovered()},
    ])
    body = search.DmmBatchRequest(numbers=['abc123', 'XYZ-123', 'FC2-1234567', 'HEYZO-1234', 'keyword'])
    reply = search.search_dmm_batch(body)['results']
    assert set(reply) == {'abc123', 'XYZ-123'}
    assert reply['abc123']['status'] == 'hit' and reply['abc123']['data']['number'] == 'ABC-123'
    assert reply['XYZ-123'] == {'status': 'miss'}
    assert len(calls) == 3 and ids(calls[0]) == ['abc00123', 'xyz00123']
    replies.append((503, {}))
    assert search.search_dmm_batch(search.DmmBatchRequest(numbers=['XYZ-123'])) == {
        'results': {'XYZ-123': {'status': 'unreachable'}},
    }
    response = search.search_dmm_batch(search.DmmBatchRequest(numbers=['ABC-123'] * 51))
    assert response.status_code == 422 and len(calls) == 4


@pytest.mark.parametrize('verdict', ['miss', 'unreachable'])
def test_stream_resume_does_not_retry_prefetched_dmm_failure(api, monkeypatch, verdict):
    calls, _, _ = api
    monkeypatch.setattr(search, 'mark_manual_activity', lambda: None)
    monkeypatch.setattr(search, 'load_config', lambda: {})
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: ['dmm', 'javbus'])
    monkeypatch.setattr(scraper, 'JavBusScraper', lambda lang: SimpleNamespace(
        search=lambda number: dmm.Video(number=number, title='Fallback', source='javbus', maker='Studio'),
    ))

    async def read_stream():
        response = await search.search_stream(
            SimpleNamespace(is_disconnected=AsyncMock(return_value=False)),
            q='ABC-123', limit=10, offset=0, maker_key=None, maker=None, dmm=verdict,
        )
        return [json.loads(line[6:]) async for line in response.body_iterator]

    events = asyncio.run(read_stream())
    assert events[-1]['data'][0]['source'] == 'javbus'
    assert not calls


@pytest.fixture
def title_job(api, monkeypatch, tmp_path):
    monkeypatch.setattr(online, 'INTERVAL', 0)
    jobs = online.Jobs()
    owner = (tmp_path / 'gallery.db', 'test')
    cache = online.TitleCache(owner[0])
    active = ['javbus', 'dmm']
    monkeypatch.setattr(online, 'providers', lambda: tuple(active))

    def start(numbers, source='dmm', refresh=False):
        snap = {'scope': 'test', 'catalog': dict(enumerate(numbers)), 'providers': tuple(active)}
        status = jobs.start(owner, snap, snap, source, scraper.search_jav, force_refresh=refresh)
        return status['job_id']

    def finish(token, cancel_before_release=None):
        if cancel_before_release is not None:
            jobs.get(owner, token, 'online-cancel')
            cancel_before_release.set()
        deadline = time.monotonic() + 5
        while jobs.latest(owner)['state'] in ('running', 'cancelling'):
            if time.monotonic() > deadline:
                pytest.fail('title worker did not finish')
            time.sleep(0.005)
        return jobs.get(owner, token, 'online-result')

    return start, finish, cache, active


def test_explicit_dmm_title_job_only_sends_uncached_ids_and_refreshes_on_request(api, title_job):
    calls, replies, _ = api
    start, finish, cache, _ = title_job
    cache.store('dmm', 'ABC-123', '記憶')
    cache.store('javbus', 'ABC-124', '別の記憶')
    replies.append({'a0': detail('abc00124', 'ABC-124'), 'a1': detail('abc00125', 'ABC-125')})
    numbers = ['ABC-123', 'ABC-124', 'ABC-125']
    result = finish(start(numbers))
    assert len(calls) == 1 and ids(calls[0]) == ['abc00124', 'abc00125']
    assert 'sampleImages' not in calls[0] and 'packageImage' not in calls[0]
    assert result['stats']['matched'] == 3 and result['stats']['cached'] == 1
    assert result['answers']['ABC-123']['title'] == '記憶'
    assert result['answers']['ABC-124']['title'] == '山の風'
    assert finish(start(numbers))['stats']['cached'] == 3 and len(calls) == 1
    replies.append({f'a{i}': detail(f'abc00{i+123}', n, '新しい題名') for i, n in enumerate(numbers)})
    refreshed = finish(start(numbers, refresh=True))
    assert refreshed['stats']['cached'] == 0 and len(calls) == 2
    assert {row['title'] for row in refreshed['answers'].values()} == {'新しい題名'}


@pytest.mark.parametrize('first', ['dmm', 'javbus'])
def test_title_job_keeps_japanese_fallback_and_never_leaks_other_provider_hits(api, title_job, monkeypatch, first):
    calls, replies, _ = api
    start, finish, cache, active = title_job
    if first == 'dmm':
        active.reverse()
    replies.extend([
        {'a0': detail('abc00123', 'ABC-123'), 'a1': detail('abc00124', 'ABC-999')},
        {'a0': None}, {'a0': discovered()},
    ])
    fallback = []

    def bus(lang):
        def lookup(number, *, title_only):
            fallback.append((number, lang, title_only))
            return dmm.Video(number=number, title='春の風', source='javbus', title_is_original=True)
        return SimpleNamespace(search=lookup)

    monkeypatch.setattr(scraper, 'JavBusScraper', bus)
    report = finish(start(['ABC-123', 'ABC-124'], source='auto'))
    assert report['stats']['matched'] == 2
    assert report['answers']['ABC-124']['title'] == '春の風'
    assert not cache.read(['dmm'], ['ABC-124'])
    if first == 'dmm':
        assert len(calls) == 3 and fallback == [('ABC-124', 'ja', True)]
    else:
        assert not calls and fallback == [('ABC-123', 'ja', True), ('ABC-124', 'ja', True)]


def test_dmm_title_job_cancel_before_retry_never_sends_next_group(api, title_job):
    calls, replies, _ = api
    start, finish, _, _ = title_job
    entered, release = threading.Event(), threading.Event()

    def hold(payload):
        entered.set()
        release.wait(3)
        return {'a0': None}

    replies.append(hold)
    token = start([f'ABC-{i:03}' for i in range(51)])
    try:
        assert entered.wait(2)
        result = finish(token, cancel_before_release=release)
    finally:
        release.set()
    assert result['stats']['state'] == 'cancelled'
    assert len(calls) == 1 and len(ids(calls[0])) == 50
    assert result['stats']['pending'] == 51


@pytest.mark.parametrize('cause', ['disabled', 'cooldown', 'blocked'])
def test_dmm_title_job_suspends_on_mid_batch_source_change(api, title_job, cause):
    calls, replies, _ = api
    start, finish, _, active = title_job

    def reject(payload):
        if cause == 'disabled':
            active.remove('dmm')
            return {'a0': None, 'a1': None}
        return (426 if cause == 'cooldown' else 429, {})

    replies.append(reject)
    result = finish(start(['ABC-123', 'ABC-124']))
    assert len(calls) == 1 and len(ids(calls[0])) == 2
    assert result['stats']['state'] == 'interrupted'
    assert result['stats']['stop_reason'] == ('version_rejected' if cause == 'cooldown' else cause)
    assert not result['stats']['matched']


@pytest.mark.parametrize('mode', ['fill_missing', 'refresh_full'])
def test_automatic_enrichment_prefetch_reaches_only_eligible_files_and_persists_metadata(
    api, monkeypatch, tmp_path, mode
):
    calls, replies, _ = api
    db = tmp_path / 'library.db'
    init_db(db)
    repo = VideoRepository(db)
    config = {'gallery': {}, 'sources': [{'id': 'javbus', 'enabled': True}, {'id': 'dmm', 'enabled': True}]}
    monkeypatch.setattr(enrich_api, 'load_config', lambda: config)
    monkeypatch.setattr(enrich_api, '_emit_notif', lambda *a, **kw: None)
    monkeypatch.setattr(enrich_api.thumbnail_cache, 'invalidate', lambda path: None)
    monkeypatch.setattr(enricher, 'VideoRepository', lambda: repo)
    monkeypatch.setattr(scraper, 'JavBusScraper', lambda lang: SimpleNamespace(
        search=lambda n: dmm.Video(number=n, title=lang, source='javbus', maker='Studio'),
    ))
    items = []
    for number in ('ABC-123', 'ABC-124', 'ABC-125'):
        path = tmp_path / f'{number}.mp4'
        path.write_bytes(b'synthetic video')
        uri = to_file_uri(str(path))
        repo.upsert(Video(path=uri, number=number))
        items.append(dict(file_path=uri, number=number, category='nfo'))
    items[-1].update(source='javbus', javbus_lang='ja')
    items.append(dict(items[0], number='XYZ-999'))
    replies.append({'a0': detail('abc00123', 'ABC-123'), 'a1': detail('abc00124', 'ABC-124')})

    async def read_stream():
        stream = await enrich_api.batch_enrich_endpoint(
            SimpleNamespace(is_disconnected=AsyncMock(return_value=False)),
            enrich_api.BatchEnrichRequest(items=items, mode=mode, write_cover=False),
        )
        return [json.loads(line[6:]) async for line in stream.body_iterator]

    events = asyncio.run(read_stream())
    assert len(calls) == 1 and ids(calls[0]) == ['abc00123', 'abc00124']
    assert events[-1]['summary'] == {'total': 3, 'success': 3, 'failed': 0}
    for item in items[:2]:
        stored = repo.get_by_path(item['file_path'])
        assert stored.original_title == '山の風' and stored.duration == 61 and stored.director == '監督'
        assert 'Sample plot' in (tmp_path / (item['number'] + '.nfo')).read_text('utf-8')
    assert repo.get_by_path(items[2]['file_path']).title == 'ja'


@pytest.fixture
def field_library(api, monkeypatch, tmp_path):
    db = tmp_path / 'catalog.db'
    init_db(db)
    repo = VideoRepository(db)
    config = {'gallery': {'directories': [str(tmp_path)]},
              'sources': [{'id': s, 'enabled': True} for s in ('jav321', 'dmm')]}
    cancel = threading.Event()
    paths = {}
    for number in ['ABC-123', 'ABC-124', 'ABC-125', 'ABC-126']:
        folder = tmp_path / number
        folder.mkdir()
        file = folder / (number + '.mp4')
        file.write_bytes(b'synthetic video')
        paths[number] = file
        repo.upsert(Video(path=to_file_uri(str(file)), number=number, title='Stored',
                          tags=['Cached'] if number == 'ABC-126' else []))

    def run(selection, **options):
        return list(fields.backfill_events(db, config, selection, cancel, **options))

    def download(url, dest, **_kw):
        Path(dest).write_bytes(b'\xff\xd8\xff\xe0' + bytes(100))
        return True

    monkeypatch.setattr(fields.enricher, 'download_image', download)
    monkeypatch.setattr(fields.thumbnail_cache, 'invalidate', lambda path: None)
    return paths, run, repo, cancel


def _missing_details(payload):
    rows = {'abc00123': detail('abc00123', 'ABC-123', 'One'), 'abc00124': detail('abc00124', 'ABC-124', 'Two'),
            'abc00126': detail('abc00126', 'ABC-126', 'Cached only')}
    return {f'a{i}': rows[cid] for i, cid in enumerate(ids(payload['query']))}


def test_field_backfill_skips_local_and_unselected_fields_and_rechecks_on_write(api, field_library, monkeypatch):
    calls, replies, _ = api
    paths, run, repo, _ = field_library
    paths['ABC-125'].with_suffix('.nfo').write_text('<movie><genre>Local</genre></movie>')
    monkeypatch.setattr(scraper, 'JAV321Scraper', lambda: SimpleNamespace(
        search=lambda n: dmm.Video(number=n, title='Other', summary='Selected plot', source='jav321', maker='Test'),
    ))

    def in_flight(payload):
        paths['ABC-124'].with_suffix('.nfo').write_text('<movie><genre>Changed</genre></movie>')
        return _missing_details(payload)

    replies.append(in_flight)
    result = run({'tags': 'dmm', 'plot': 'jav321'})
    # ABC-126 has only DB tags. ABC-124 acquired local tags during the lookup.
    assert len(calls) == 1 and sorted(ids(calls[0])) == ['abc00123', 'abc00124', 'abc00126']
    assert result[-1]['summary']['tag_results']['fetched'] == 2
    assert result[-1]['summary']['tag_results']['kept'] == 2
    assert result[-1]['summary']['failed'] == 0
    assert [e['current'] for e in result if e['type'] == 'progress'] == [0, 1, 2, 3]
    for number, expected in zip(paths, ['公園', 'Changed', 'Local', '公園']):
        row = repo.get_by_path(to_file_uri(str(paths[number])))
        assert row.tags == [expected] and row.title == 'Stored'
        assert ElementTree.parse(paths[number].with_suffix('.nfo')).findtext('plot') == 'Selected plot'
    assert run({'tags': 'dmm', 'plot': 'jav321'})[-1]['summary']['skipped'] == 8 and len(calls) == 1


@pytest.mark.parametrize('field', ['plot', 'cover', 'samples'])
def test_field_preflight_checks_disk_before_query_and_never_writes_ahead(api, field_library, field):
    calls, replies, _ = api
    paths, run, repo, _ = field_library
    for number in ('ABC-125', 'ABC-126'):
        path = paths[number]
        if field == 'plot':
            path.with_suffix('.nfo').write_text('<movie><plot>Local</plot></movie>')
        elif field == 'cover':
            path.with_suffix('.jpg').write_bytes(b'\xff\xd8\xff\xe0' + bytes(100))
        else:
            folder = path.parent / 'extrafanart'
            folder.mkdir()
            (folder / 'still.png').write_bytes(b'\xff\xd8\xff\xe0' + bytes(100))
    before = []

    def check_disk(payload):
        row = repo.get_by_path(to_file_uri(str(paths['ABC-125'])))
        before.append((bool(row.cover_path), bool(row.sample_images)))
        return _missing_details(payload)

    replies.append(check_disk)
    summary = run({field: 'dmm'})[-1]['summary']
    assert len(calls) == 1 and sorted(ids(calls[0])) == ['abc00123', 'abc00124']
    assert before == [(False, False)]
    assert not summary['failed'] and summary['total'] == 4
    assert run({field: 'dmm'})[-1]['summary']['skipped'] == 4 and len(calls) == 1


def test_field_backfill_cancel_during_prefetch_leaves_rows_untouched(api, field_library):
    calls, replies, _ = api
    paths, run, repo, cancel = field_library

    def cancel_now(payload):
        cancel.set()
        return {'a0': None}

    replies.append(cancel_now)
    result = run({'plot': 'dmm'})
    assert len(calls) == 1 and len(ids(calls[0])) == 4
    assert result[-1]['cancelled'] and result[-1]['summary']['total'] == 0
    assert all(not path.with_suffix('.nfo').exists() for path in paths.values())


def test_each_alias_requests_only_fields_missing_from_that_record(api, field_library):
    calls, replies, _ = api
    paths, run, _, _ = field_library
    paths['ABC-123'].with_suffix('.nfo').write_text('<movie><plot>Local</plot></movie>')
    paths['ABC-124'].with_suffix('.nfo').write_text('<movie><genre>Local</genre></movie>')
    for number in ('ABC-125', 'ABC-126'):
        paths[number].with_suffix('.nfo').write_text('<movie><plot>Local</plot><genre>Local</genre></movie>')
    replies.append(_missing_details)
    result = run({'tags': 'dmm', 'plot': 'dmm'})
    assert not result[-1]['summary']['failed'] and len(calls) == 1
    query = calls[0]
    assert not any(field in query for field in ('reviewSummary', 'packageImage', 'sampleImages'))
    parts = {ids(p)[0]: p for p in re.split(r'a\d+: ', query)[1:]}
    assert 'genres' in parts['abc00123'] and 'description' not in parts['abc00123']
    assert 'genres' not in parts['abc00124'] and 'description' in parts['abc00124']


def test_field_preflight_read_failure_leaves_diagnostic_to_regular_per_row_processing(
    api, field_library, monkeypatch
):
    calls, replies, _ = api
    paths, run, repo, _ = field_library
    paths['ABC-125'].with_suffix('.nfo').write_text('<movie><genre>Local</genre></movie>')
    lookup = VideoRepository.get_by_path
    failures = []

    def read(repo, path):
        if 'ABC-126' in path and not failures:
            failures.append(path)
            raise sqlite3.OperationalError('database is busy')
        return lookup(repo, path)

    monkeypatch.setattr(VideoRepository, 'get_by_path', read)
    # A temporary preflight failure excludes ABC-126 from the bulk request.
    # The per-row retry must still fetch it rather than copying the DB cache.
    def single(payload):
        assert payload['variables']['id'] == 'abc00126'
        return {'ppvContent': detail('abc00126', 'ABC-126')}

    # The single-title path fetches details, genres, samples and rating.
    replies.extend([_missing_details, single, single, single, {'reviewSummary': {'average': '4.0'}}])
    result = run({'tags': 'dmm'})
    assert failures and len(calls) == 5 and sorted(ids(calls[0])) == ['abc00123', 'abc00124']
    assert not replies and 'ProbeReview' in calls[-1]
    assert result[-1]['summary']['failed'] == 0
    assert repo.get_by_path(failures[0]).tags == ['公園']


@pytest.mark.parametrize('details', [True, False])
def test_batch_credits_request_includes_real_fields_only_when_selected(api, field_library, details):
    calls, replies, _ = api
    paths, run, repo, _ = field_library
    credits = ('actresses', 'maker {', 'directors', 'series', 'label', 'makerReleasedAt', 'duration')

    def respond(payload):
        query = payload['query']
        result = {}
        for i, cid in enumerate(ids(query)):
            number = 'ABC-' + cid[-3:]
            item = detail(cid, number, '風の物語')
            result[f'a{i}'] = {k: val for k, val in item.items() if k in query}
        return result

    replies.append(respond)
    summary = run({'plot': 'dmm'}, include_details=details)[-1]['summary']
    assert not summary['failed'] and len(calls) == 1
    assert not any(key in calls[0] for key in ('genres', 'reviewSummary', 'packageImage', 'sampleImages'))
    assert all((name in calls[0]) == details for name in credits)
    row = repo.get_by_path(to_file_uri(str(paths['ABC-123'])))
    assert row.title == 'Stored' and not row.tags
    if details:
        assert row.actresses == ['山田'] and row.maker == 'Studio' and row.director == '監督'
        assert row.series == '連作' and row.label == '首都'
        assert row.duration == 61 and row.release_date == '2026-05-05'
        assert len(summary['title_candidates']) == summary['details_count'] == 4
        assert run({'plot': 'dmm'}, include_details=True)[-1]['summary']['skipped'] == 4
        assert len(calls) == 1
    else:
        assert not row.actresses and not row.maker and 'title_candidates' not in summary


def test_field_backfill_keeps_rate_limit_status_across_windows(api, field_library, monkeypatch):
    calls, replies, _ = api
    paths, run, _, _ = field_library
    monkeypatch.setattr(fields, '_MAX_DETAILS', 2)
    replies.append((429, {}))
    result = run({'tags': 'dmm'})[-1]['summary']
    assert len(calls) == 1
    assert result['failed'] == len(paths)
    assert all('429' in item['error'] for item in result['failed_items'])
    assert all(not path.with_suffix('.nfo').exists() for path in paths.values())

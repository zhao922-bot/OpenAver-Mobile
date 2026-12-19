"""Offline checks for the source picker, probe and tag endpoints."""
import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock

import pytest
import requests

from core import element_sources as catalog, scraper, source_probe as probe
from core.metatube import probe as mt_probe, state as mt
from core.scrapers import javdb_api
from web import shell_identity
from web.routers import scanner, settings_metatube, source_probe


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def no_request(*args, **kwargs):
        pytest.fail('unexpected HTTP request')

    monkeypatch.setattr(requests.Session, 'request', no_request)
    monkeypatch.setattr(catalog, 'custom_source_views', lambda config: [])


VALID = b'{"success":true,"data":{"movies":[]}}'


def response(body=b'', status=200, headers=None):
    res = Mock(status_code=status, headers=headers or {})

    def chunks(chunk_size):
        for offset in range(0, len(body), chunk_size):
            assert offset < probe.FULL_LIMIT, 'read beyond cap'
            yield body[offset:offset + chunk_size]

    res.iter_content.side_effect = chunks
    return res


def api_target(res, host='local'):
    return probe.ProbeTarget(host, lambda: res, check=javdb_api.envelope_ok, read='full_capped')


@pytest.mark.parametrize('prefix,delta,state', [
    (b'!', -1, 'blocked'), (b'!', 0, 'unverified'), (b'!', 1, 'unverified'),
    (VALID, -1, 'ok'), (VALID, 0, 'unverified'), (VALID, 1, 'unverified'),
])
def test_cap_is_conservative_even_when_prefix_parses(prefix, delta, state):
    res = response(prefix.ljust(probe.FULL_LIMIT + delta, b' '))
    outcome = probe.probe_target(api_target(res))
    assert (outcome.state, outcome.status) == (state, 200)
    assert outcome.reason in probe.REASON_CODES
    res.close.assert_called_once()


@pytest.mark.parametrize('body', [b'[]', b'null', b'{}', b'{"success":false,"data":{}}',
                                  b'{"success":"error","data":{}}', b'{"success":1,"data":null}'])
def test_reject_invalid_envelope(body):
    outcome = probe.probe_target(api_target(response(body)))
    assert (outcome.state, outcome.reason) == ('blocked', 'app_rejected')


@pytest.mark.parametrize('status,allowed,state', [(200, False, 'reachable'), (404, True, 'reachable'),
    (410, True, 'reachable'), (404, False, 'blocked'), (503, True, 'blocked')])
def test_plain_http_cannot_validate_api(status, allowed, state):
    res = response(VALID, status)
    outcome = probe.probe_target(probe.ProbeTarget('local', lambda: res, ok_404=allowed))
    assert (outcome.state, outcome.status) == (state, status)
    res.close.assert_called_once()


def test_challenge_and_read_error_are_never_api_success():
    res = response(VALID, headers={'cf-mitigated': 'challenge'})
    assert probe.probe_target(api_target(res)).state == 'blocked'
    res.iter_content.assert_not_called()
    res = response()
    res.iter_content.side_effect = requests.ReadTimeout()
    assert probe.probe_target(api_target(res)).reason == 'timeout'
    res.close.assert_called_once()


@pytest.mark.parametrize('mode,other,expected,host', [
    ('any', VALID, 'ok', 'b'), ('all', VALID, 'unverified', 'a'),
    ('any', b'!', 'unverified', 'a'), ('all', b'!', 'blocked', 'b'),
])
def test_multi_host_result_keeps_selected_evidence(monkeypatch, mode, other, expected, host):
    targets = [api_target(response(b'!' * probe.FULL_LIMIT), 'a'), api_target(response(other), 'b')]
    plan = probe.ProbePlan(targets, mode=mode)
    monkeypatch.setattr(probe, 'build_jobs', lambda *_: ({}, {'javdb': plan}, []))
    row = source_probe.probe_sources(source_probe.SourceProbeRequest(source_ids=['javdb']))['results']['javdb']
    assert (row['state'], row['host'], row['status']) == (expected, host, 200)


def test_mobile_manual_and_separate_checks_are_skipped(monkeypatch):
    monkeypatch.setenv('OPENAVER_MOBILE', '1')
    ids = [*probe.MANUAL_ONLY_IDS, 'metatube:Test', 'custom:demo']
    rows = probe.run_probes(probe.ProxySettings(), ids)
    assert all(row['state'] == 'skipped' and row['status'] is None for row in rows.values())
    assert {rows[key]['reason'] for key in probe.MANUAL_ONLY_IDS} == {'mobile_verifier'}
    assert rows['metatube:Test']['reason'] == 'self_hosted'
    assert rows['custom:demo']['reason'] == 'custom_use_verify'
    monkeypatch.delenv('OPENAVER_MOBILE')
    monkeypatch.setattr(probe, 'desktop_kind', lambda: None)
    monkeypatch.setattr(probe.sys, 'platform', 'linux')
    assert probe.skip_reason('jable', probe.ProxySettings()) == 'windows_verifier'


def test_metatube_retry_is_routable_without_claiming_success(monkeypatch):
    state = mt.MetatubeConnectionState()
    monkeypatch.setattr(catalog, 'metatube_state', state)
    monkeypatch.setattr(scraper, 'metatube_state', state)
    now = 0
    monkeypatch.setattr(mt, '_now', lambda: now)
    sid = 'metatube:Test'
    config = {'general': {'locale': 'en'}, 'sources': [{'id': sid, 'enabled': True, 'display_name_raw': 'Test'}]}
    generation = state.connect('http://fixture.invalid', 'secret', ['Test'])
    assert 'not tested' in catalog.element_sources(config, {})['tags'][0]['label']
    state.mark_failed(sid, generation)
    now = 299.99
    assert not catalog.element_sources(config, {})['tags']
    assert scanner._validate_batch_tag_source(sid, config, shell={})
    now = 300
    rows = catalog.element_sources(config, {})
    assert all(options == [{'id': sid, 'label': 'Test (retry available, unverified)'}] for options in rows.values())
    assert scanner._validate_batch_tag_source(sid, config, shell={}) is None
    status = state.status_dict()
    assert 'secret' not in str(status) and 'fixture.invalid' not in str(status)
    provider = status['providers'][0]
    assert provider['checked_at'] and provider['retryable'] and not provider['available']
    assert state.routing_availability_map()[sid] and not state.is_available(sid)

    client = MagicMock()
    client.__enter__.return_value = client
    client.search.return_value = [{'id': '12'}]
    client.get_info.return_value = {'number': 'MV-12', 'provider': 'Test', 'title': 'Title', 'genres': ['tag']}
    monkeypatch.setattr(scraper, 'MetatubeHttpClient', lambda *_: client)
    card = scraper.search_jav_single_source('MV-12', source=sid, javbus_lang='ja')
    assert card['tags'] == ['tag'] and card['_source'] == sid
    client.search.assert_called_once_with('Test', 'MV-12')
    assert state.is_available(sid) and not state.provider_statuses()[0]['retryable']
    assert catalog.element_sources(config, {})['tags'][0]['label'] == 'Test'
    state.disconnect()
    state.mark_available(sid, generation)
    now += 301
    assert not catalog.element_sources(config, {})['tags']
    state.connect('http://other.invalid', '', ['Other'])
    state.mark_failed(sid, generation)
    assert not catalog.element_sources(config, {})['tags']


@pytest.mark.parametrize('payload', [None, {}, {'error': 'no data'}, {'provider': 'Other', 'title': 'x'}])
def test_metatube_invalid_sample_is_not_a_success(payload):
    client = Mock()
    client.get_info.return_value = payload
    assert not mt_probe.probe_provider(client, 'FANZA')


def test_disconnect_cannot_start_retest(monkeypatch):
    state = mt.MetatubeConnectionState()
    state.connect('http://fixture.invalid', '', ['FANZA'])
    state.disconnect()
    monkeypatch.setattr(settings_metatube, 'state', state)
    fire = Mock()
    monkeypatch.setattr(settings_metatube, '_fire_probe', fire)
    assert not asyncio.run(settings_metatube.test_connection())['success']
    fire.assert_not_called()


def custom(name, field='tags', routable=True, fetch='plain'):
    spec = SimpleNamespace(name=name, fields=[SimpleNamespace(name=field)], fetch=fetch)
    return SimpleNamespace(config=SimpleNamespace(id='custom:' + name),
                           loaded=SimpleNamespace(spec=spec), routable=routable)


def test_tag_picker_and_validator_share_one_catalog(monkeypatch):
    config = {'sources': [{'id': sid, 'enabled': True} for sid in probe.BUILTIN_IDS]}
    shell = {'available': True, 'sites': ['jable', 'fc-javten']}
    monkeypatch.setattr(shell_identity, 'cf_availability_here', lambda _: shell)
    monkeypatch.setattr(scanner, 'load_config', lambda: config)
    monkeypatch.setattr(catalog, 'custom_source_views', lambda config: [custom('demo'), custom('cover', 'cover'),
                                                               custom('off', routable=False), custom('other', fetch='cf')])
    options = scanner.get_element_backfill_sources(None)['sources']
    tags = {row['id'] for row in options['tags']}
    assert tags == {*probe.BUILTIN_IDS, 'jable', 'fc-javten', 'custom:demo', 'custom:other'}
    assert 'jable' not in {row['id'] for row in options['samples']}
    for sid in tags:
        assert scanner._validate_batch_tag_source(sid, config, shell=shell) is None
    for sid in ['auto', 'unknown', 'javlibrary', 'custom:cover', 'custom:off', 'metatube:missing']:
        assert scanner._validate_batch_tag_source(sid, config, shell=shell)
    shell['available'] = False
    config['sources'].clear()
    assert scanner.get_element_backfill_sources(None)['sources']['tags'] == [{'id': 'custom:demo', 'label': 'demo'}]
    for sid in tags - {'custom:demo'}:
        assert scanner._validate_batch_tag_source(sid, config, shell=shell)


@pytest.mark.parametrize('route', [scanner.run_tag_source_update, scanner.preview_tag_source_update])
def test_request_shell_is_rechecked_before_tag_writes(monkeypatch, route):
    async def stream(request, generator):
        return [json.loads(s.removeprefix('data: ')) for s in generator(threading.Event())]

    monkeypatch.setattr(scanner, '_cancelable_sse_response', stream)
    monkeypatch.setattr(scanner, 'load_config', lambda: {'sources': []})
    monkeypatch.setattr(shell_identity, 'cf_availability_here', lambda _: {'available': True, 'sites': []})
    monkeypatch.setattr(scanner, 'get_db_path', lambda: pytest.fail('invalid source opened the library'))
    events = asyncio.run(route(None, 'jable', numbers=None))
    assert [event['type'] for event in events] == ['error']


@pytest.mark.parametrize('dry_run', [False, True])
def test_tag_summary_skipped_is_never_success(dry_run):
    groups = [(None, ['a', 'b']), (None, ['c'])]
    summary = {'mode': 'preview' if dry_run else 'update', 'success': 2,
               'items': [{'path': 'a', 'status': 'no_tags'}, {'path': 'b', 'status': 'no_tags'}],
               'failed_items': [{'path': 'c', 'error': 'source_lookup_failed'}]}
    result = scanner._normalize_tag_source_summary(summary, groups)
    assert result['total'] == 2
    assert result['success'] == result['changed'] == result['unchanged'] == 0
    assert result['skipped'] == result['failed'] == 1
    assert result['no_nfo'] == 0


def test_tag_summary_mixed_groups_use_actual_diff_and_count_once():
    groups = [(None, ['a', 'b']), (None, ['c']), (None, ['d']), (None, ['e', 'f'])]
    summary = {'items': [{'path': 'a', 'status': 'no_tags'},
                         {'path': 'b', 'status': 'changed', 'number': 'MV-12', 'added': ['tag'], 'nfo_path': 'b.nfo'},
                         {'path': 'c', 'status': 'unchanged', 'nfo_path': ''},
                         {'path': 'd', 'status': 'no_tags'},
                         {'path': 'e', 'status': 'changed'}],
               'failed_items': [{'path': 'f', 'error': 'lost'}]}
    result = scanner._normalize_tag_source_summary(summary, groups)
    assert result['total'] == result['success'] + result['skipped'] + result['failed'] == 4
    assert result['success'] == result['changed'] + result['unchanged'] == 2
    assert result['no_nfo'] == 1
    assert result['changed_numbers'] == ['MV-12']
    assert result['items'][0]['added'] == ['tag']
    assert result['items'][0]['member_paths'] == ['a', 'b']


def test_connect_reserves_one_initial_probe_until_saved(monkeypatch):
    state = mt.MetatubeConnectionState()
    client = MagicMock()
    client.__enter__.return_value.list_providers.return_value = {'FANZA': {}}
    loop, probe_all = Mock(), Mock()
    monkeypatch.setattr(settings_metatube, 'state', state)
    monkeypatch.setattr(settings_metatube, 'asyncio', SimpleNamespace(get_running_loop=lambda: loop))
    monkeypatch.setattr(settings_metatube, 'MetatubeHttpClient', lambda *_: client)
    monkeypatch.setattr(settings_metatube, '_verify_token_canary', Mock())
    monkeypatch.setattr(settings_metatube, 'probe_all', probe_all)

    def save(_mutator):
        assert not state.status_dict()['probe_done']
        assert asyncio.run(settings_metatube.test_connection())['success']
        loop.run_in_executor.assert_not_called()

    monkeypatch.setattr(settings_metatube, 'mutate_config', save)
    url = 'http://fixture.invalid'
    result = settings_metatube._connect_sync_impl(url, '', False)
    gen = result['generation']
    assert settings_metatube._fire_probe(url, '', ['FANZA'], gen)
    assert not settings_metatube._fire_probe(url, '', ['FANZA'], gen)
    assert asyncio.run(settings_metatube.test_connection())['success']
    loop.run_in_executor.assert_called_once()
    loop.run_in_executor.call_args.args[1]()
    assert state.probe_done
    probe_all.assert_called_once()
    assert not settings_metatube._fire_probe(url, '', ['FANZA'], gen)
    assert asyncio.run(settings_metatube.test_connection())['success']
    assert loop.run_in_executor.call_count == 2
    assert not state.probe_done
    new_gen = state.connect(url, '', ['Test'], reserve_probe=True)
    loop.run_in_executor.call_args.args[1]()  # old retest was queued during reconnect
    probe_all.assert_called_once()
    assert not state.probe_done and not settings_metatube._fire_probe(url, '', ['FANZA'], gen)
    assert settings_metatube._fire_probe(url, '', ['Test'], new_gen)
    state.disconnect()
    loop.run_in_executor.call_args.args[1]()
    probe_all.assert_called_once()
    assert state.probe_done and not state.probe_snapshot()[0]


def test_executor_rejection_releases_initial_reservation(monkeypatch):
    state = mt.MetatubeConnectionState()
    url = 'http://fixture.invalid'
    gen = state.connect(url, '', ['FANZA'], reserve_probe=True)
    loop = Mock()
    loop.run_in_executor.side_effect = RuntimeError('closed')
    monkeypatch.setattr(settings_metatube, 'state', state)
    monkeypatch.setattr(settings_metatube, 'asyncio', SimpleNamespace(get_running_loop=lambda: loop))
    with pytest.raises(RuntimeError, match='closed'):
        settings_metatube._fire_probe(url, '', ['FANZA'], gen)
    assert state.probe_done
    assert state.set_probe_started(gen)


@pytest.mark.parametrize('results,detail', [
    ([{'id': '12', 'provider': 'Other'}], {'title': 'fixture'}),
    ([{'id': '12'}], {'title': 'fixture', 'provider': 'Other'}),
    ([{'id': '12'}], {'error': 'invalid', 'title': ' '}),
    ([{'id': '12'}], None),
])
def test_invalid_retry_cannot_mark_another_provider_successful(monkeypatch, results, detail):
    state = mt.MetatubeConnectionState()
    now = 0
    monkeypatch.setattr(mt, '_now', lambda: now)
    monkeypatch.setattr(scraper, 'metatube_state', state)
    gen = state.connect('http://fixture.invalid', '', ['Test'])
    state.mark_failed('metatube:Test', gen)
    now = 300
    before = state.provider_statuses()
    client = MagicMock()
    client.__enter__.return_value = client
    client.search.return_value = results
    client.get_info.return_value = detail
    monkeypatch.setattr(scraper, 'MetatubeHttpClient', lambda *_: client)
    assert scraper.search_jav_single_source('MV-12', source='metatube:Test', javbus_lang='ja') is None
    if results[0].get('provider'):
        client.get_info.assert_not_called()
    assert state.provider_statuses() == before
    client.search.side_effect = scraper.MetatubeUnavailable('offline')
    assert scraper.search_jav_single_source('MV-12', source='metatube:Test', javbus_lang='ja') is None
    assert not state.provider_statuses()[0]['retryable']


def test_policy_skip_never_overwrites_measured_check_or_extends_cooldown(monkeypatch):
    state = mt.MetatubeConnectionState()
    now = 0
    monkeypatch.setattr(mt, '_now', lambda: now)
    gen = state.connect('http://fixture.invalid', '', ['SOD'])
    sid = 'metatube:SOD'
    state.mark_failed(sid, gen, checked=False)
    assert state.provider_statuses()[0]['checked_at'] is None
    now = 300
    state.mark_failed(sid, gen, checked=False)
    assert state.provider_statuses()[0]['retryable']
    state.mark_available(sid, gen)
    status = state.provider_statuses()
    state.mark_failed(sid, gen, checked=False)
    assert state.provider_statuses() == status


def test_cancelling_http_request_does_not_leave_reserved_connection(monkeypatch):
    state = mt.MetatubeConnectionState()
    monkeypatch.setattr(settings_metatube, 'state', state)
    monkeypatch.setattr(settings_metatube, 'resolve_secret_for_url', lambda *_: '')
    monkeypatch.setattr(settings_metatube, 'read_secret', lambda *_: '')

    async def exercise():
        started, saved, scheduled = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def fake_thread(fn, *args):
            if fn is settings_metatube.validate_metatube_url:
                return None
            if fn is settings_metatube.load_config:
                return {}
            assert fn is settings_metatube._connect_sync
            generation = state.connect(args[0], '', ['Test'], reserve_probe=True)
            started.set()
            await saved.wait()
            return {'ok': True, 'generation': generation, 'names': ['Test']}

        def submit(url, token, names, gen):
            assert state.set_probe_started(gen, initial=True)
            state.set_probe_done(gen)
            scheduled.set()

        monkeypatch.setattr(settings_metatube, 'asyncio', SimpleNamespace(to_thread=fake_thread, shield=asyncio.shield))
        monkeypatch.setattr(settings_metatube, '_fire_probe', submit)
        req = settings_metatube.ConnectRequest(url='http://fixture.invalid')
        request = asyncio.create_task(settings_metatube.connect(req))
        await started.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        saved.set()
        await scheduled.wait()
        assert state.probe_done

    async def run():
        await asyncio.wait_for(exercise(), timeout=3)

    asyncio.run(run())


@pytest.mark.parametrize('dry_run', [True, False])
def test_tag_stream_counts_multifile_skips_once_and_refuses_misattributed_tags(tmp_path, monkeypatch, dry_run):
    videos = [SimpleNamespace(path=key, number='MV-12' if key in 'ab' else 'MV-13', tags=[]) for key in 'abc']
    repo = Mock()
    repo.get_all.return_value = videos
    monkeypatch.setattr(scanner, 'get_db_path', lambda: tmp_path)
    monkeypatch.setattr(scanner, 'VideoRepository', lambda _: repo)
    monkeypatch.setattr(scanner, 'load_config', lambda: {'sources': [{'id': 'javbus', 'enabled': True}]})
    monkeypatch.setattr(scanner, '_logical_groups_for_paths', lambda *_: [(None, ['a', 'b']), (None, ['c'])])
    monkeypatch.setattr(scanner, 'get_javbus_lang', lambda: 'ja')
    monkeypatch.setattr(scanner, 'search_jav', lambda number, **kw: {'tags': []} if number == 'MV-12'
                        else {'tags': ['foreign'], 'source': 'javbus', '_source': 'other'})
    events = [json.loads(row.removeprefix('data: ')) for row in scanner.generate_tag_source_update('javbus', dry_run=dry_run)]
    last_progress = [e for e in events if e['type'] == 'progress'][-1]
    assert last_progress['total'] == 2 and last_progress['success'] == 0 and last_progress['skipped'] == 1
    assert events[-1]['type'] == 'done'
    summary = events[-1]['summary']
    assert summary['success'] == 0 and summary['failed'] == 1 and summary['skipped'] == 1
    repo.update_tags_if_changed.assert_not_called()

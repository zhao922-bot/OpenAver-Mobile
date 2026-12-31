"""Offline contract for on-demand CF verification. No site or account is used."""
import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from core import cf_handoff, element_backfill as fill
from core.cf_transport import CfChallengeRequired, CfTransportUnavailable
from web.routers import cf_mobile, scanner
from test_element_backfill import library  # noqa: F401


def test_legacy_detail_flag_cannot_force_a_verification_overlay():
    request = scanner.ElementRescrapeRequest(
        file_path='file:///library/ABC-123.mp4', sources={'tags': 'jable'}, verify_jable=True)
    assert not getattr(request, 'verify_jable', False)
    assert request.sources == {'tags': 'jable'}


@pytest.fixture
def broker(monkeypatch):
    current = cf_handoff.Broker()
    monkeypatch.setattr(cf_handoff, '_broker', current)
    token = cf_handoff.current_key.set('loopback')
    current.register_shell('loopback', cf_handoff.CF_SITE_ORIGINS, shell='mobile')
    try:
        yield current
    finally:
        cf_handoff.current_key.reset(token)


class Dialog:
    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self.closed = threading.Event()
        self.passed = threading.Event()
        self.check_error = CfChallengeRequired('challenge')

    def check_site(self, origin, source):
        self.calls.append(('check', source))
        if self.check_error:
            raise self.check_error
        return True

    def begin_solve(self, origin, source):
        self.calls.append(('show', source))
        self.started.set()

    def is_ready(self, source):
        return self.passed.is_set()

    def cancel_solve(self, source):
        self.calls.append(('close', source))
        self.closed.set()


def _start(broker, transport, key='loopback', source='jable', **kwargs):
    return broker.sessions.begin(key, source, transport, cf_handoff.CF_SITE_ORIGINS[source],
                                 poll=.005, timeout=kwargs.pop('timeout', 1.0), **kwargs)


def test_concurrent_challenges_and_settings_join_one_overlay(broker):
    dialog = Dialog()
    original = _start(broker, dialog)
    assert dialog.started.wait(1)
    copies = [_start(broker, dialog, check=True) for _ in range(10)]
    assert broker.sessions.status('loopback', 'jable')['state'] == 'verifying'
    assert broker.sessions.status('loopback', 'javlibrary')['state'] == 'unknown'
    original.release()
    assert not dialog.closed.is_set()
    dialog.passed.set()
    for ticket in copies:
        assert ticket.wait(threading.Event()) == 'ready'
        ticket.release()
    assert dialog.calls == [('show', 'jable')]
    state = broker.sessions.status('loopback', 'jable')
    assert state['state'] == 'ready' and state['checked_at'] > 0


def test_cancel_last_waiter_releases_window_then_can_retry(broker):
    dialog = Dialog()
    ticket = _start(broker, dialog)
    assert dialog.started.wait(1)
    stop = threading.Event()
    stop.set()
    assert ticket.wait(stop) == 'cancelled'
    ticket.release()
    assert dialog.closed.wait(1)
    assert ticket.done.wait(1)
    assert broker.sessions.status('loopback', 'jable')['state'] == 'closed'
    dialog.passed.set()
    second = _start(broker, dialog)
    assert second.wait(threading.Event()) == 'ready'
    second.release()
    assert dialog.calls == [('show', 'jable'), ('close', 'jable'), ('show', 'jable')]


def test_same_shell_queues_different_sites_but_never_mixes_identities(broker):
    first, second, remote = Dialog(), Dialog(), Dialog()
    a = _start(broker, first)
    assert first.started.wait(1)
    b = _start(broker, second, source='javlibrary')
    c = _start(broker, remote, key='another-client')
    assert remote.started.wait(1)
    assert not second.started.is_set()
    assert broker.sessions.status('loopback', 'javlibrary')['state'] == 'queued'
    remote.passed.set()
    assert c.wait(threading.Event()) == 'ready'
    assert not second.started.is_set()
    first.passed.set()
    assert second.started.wait(1)
    second.passed.set()
    assert a.wait(threading.Event()) == b.wait(threading.Event()) == 'ready'
    for t in (a, b, c):
        t.release()


def test_valid_session_check_is_silent_but_a_new_challenge_can_open_again(broker):
    dialog = Dialog()
    dialog.check_error = None
    first = _start(broker, dialog, check=True)
    assert first.wait(threading.Event()) == 'ready'
    first.release()
    assert dialog.calls == [('check', 'jable')]
    dialog.passed.set()
    second = _start(broker, dialog)
    assert second.wait(threading.Event()) == 'ready'
    second.release()
    assert dialog.calls == [('check', 'jable'), ('show', 'jable')]


@pytest.mark.parametrize('error,state', [
    (CfTransportUnavailable('HTTP 403'), 'denied'),
    (CfTransportUnavailable('HTTP 429'), 'limited'),
    (CfTransportUnavailable('HTTP 503'), 'server_error'),
    (CfTransportUnavailable('Verification closed'), 'closed'),
    (TimeoutError('private'), 'timeout'),
    (ValueError('https://example.invalid/?secret=1'), 'unavailable'),
])
def test_manual_check_failure_does_not_open_or_leak_data(broker, error, state):
    dialog = Dialog()
    dialog.check_error = error
    ticket = _start(broker, dialog, check=True)
    assert ticket.wait(threading.Event()) == state
    ticket.release()
    assert dialog.calls == [('check', 'jable')]
    info = broker.sessions.status('loopback', 'jable')
    assert info['state'] == state and set(info) == {'state', 'checked_at'}
    assert 'private' not in str(info) and 'secret' not in str(info)


def test_timed_out_overlay_is_closed_and_a_queued_cancellation_never_opens(broker):
    first, second = Dialog(), Dialog()
    a = _start(broker, first, timeout=.15)
    assert first.started.wait(1)
    b = _start(broker, second, source='fc-javten')
    b.release()
    assert b.done.wait(1)
    assert a.wait(threading.Event()) == 'timeout'
    a.release()
    assert first.closed.is_set() and second.calls == []
    assert broker.sessions.status('loopback', 'jable')['state'] == 'timeout'


def test_metadata_workers_open_only_one_prompt_for_two_different_films(broker, monkeypatch):
    dialog = Dialog()
    monkeypatch.setattr(fill, 'get_cf_transport', lambda: dialog)
    monkeypatch.setattr(fill, '_CF_POLL_SECONDS', .005)
    monkeypatch.setattr(fill, '_CF_WAIT_SECONDS', 2)
    both = threading.Barrier(3)

    def movie(n):
        token = cf_handoff.current_key.set('loopback')
        try:
            steps = fill._wait_for_cf('jable', 1, 1, {'number': n}, threading.Event(), 'zh-CN')
            e = next(steps)
            both.wait(2)
            return [e, *steps]
        finally:
            cf_handoff.current_key.reset(token)

    with ThreadPoolExecutor(2) as executor:
        jobs = [executor.submit(movie, n) for n in ('ABC-123', 'ABC-124')]
        both.wait(2)
        assert dialog.started.wait(1)
        dialog.passed.set()
        for job in jobs:
            assert job.result(timeout=3)[0]['cf_wait']
    assert dialog.calls == [('show', 'jable')]


def test_session_status_uses_real_responses_and_new_challenges_override_history(broker, monkeypatch):
    calls = []

    def dispatch(key, kind, args):
        calls.append((key, kind, args['cache_key']))
        if len(calls) == 2:
            raise CfChallengeRequired('fresh page needed')
        if len(calls) == 3:
            raise CfTransportUnavailable('HTTP 429')
        return '<html>Fixture</html>'

    monkeypatch.setattr(broker, 'submit', dispatch)
    transport = cf_handoff.transport()
    origin = cf_handoff.CF_SITE_ORIGINS['jable']
    assert transport.fetch(origin, 'jable')
    assert broker.sessions.status('loopback', 'jable')['state'] == 'ready'
    with pytest.raises(CfChallengeRequired):
        transport.fetch(origin, 'jable')
    assert broker.sessions.status('loopback', 'jable')['state'] == 'required'
    with pytest.raises(CfTransportUnavailable):
        transport.fetch(origin, 'jable')
    assert broker.sessions.status('loopback', 'jable')['state'] == 'limited'
    assert calls == [('loopback', 'fetch', 'jable')] * 3


def test_queued_reply_cannot_reopen_a_just_completed_verification(broker):
    previous = broker.sessions.generation('loopback', 'jable')
    dialog = Dialog()
    dialog.passed.set()
    for _ in range(2):
        ticket = _start(broker, dialog, generation=previous)
        assert ticket.wait(threading.Event()) == 'ready'
        ticket.release()
    assert dialog.calls == [('show', 'jable')]


def test_web_and_mobile_share_the_same_window_and_do_not_navigate_during_verification(broker, monkeypatch):
    calls = []
    ready = threading.Event()
    opened = threading.Event()

    def dispatch(key, kind, args):
        assert key == 'loopback'
        calls.append(kind)
        if kind == 'begin_solve':
            opened.set()
        if kind == 'is_ready':
            return ready.is_set()
        return True

    monkeypatch.setattr(broker, 'submit', dispatch)
    transport = cf_handoff.transport()
    site = 'fc-javten'
    origin = cf_handoff.CF_SITE_ORIGINS[site]
    transport.begin_solve(origin, site)
    assert opened.wait(1)
    try:
        with pytest.raises(CfChallengeRequired):
            transport.navigate_and_settle(origin, site)
        with pytest.raises(CfChallengeRequired):
            transport.fetch(origin, site)
        joined = cf_handoff.verification(transport, site, origin)
        assert not transport.is_ready(site)
        broker.sessions.abandon('loopback', site)
    finally:
        ready.set()
    assert joined.done.wait(2)
    assert transport.is_ready(site)
    joined.release()
    assert calls.count('begin_solve') == 1
    assert 'fetch' not in calls and 'navigate_and_settle' not in calls and 'cancel_solve' not in calls


@pytest.fixture
def mobile_client(broker, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(cf_mobile.router)
    monkeypatch.setattr(cf_mobile, 'shell_key', lambda request: 'loopback')

    @app.middleware('http')
    async def bind_key(request, call_next):
        token = cf_handoff.current_key.set('loopback')
        try:
            return await call_next(request)
        finally:
            cf_handoff.current_key.reset(token)

    with TestClient(app, client=('127.0.0.1', 41234)) as client:
        yield client


API = '/api/cf/mobile'


def test_sessions_are_passive_and_use_the_registered_mobile_sites(mobile_client, broker, monkeypatch):
    broker.register_shell('loopback', ['jable'], shell='mobile')
    monkeypatch.setattr(broker, 'submit', lambda *a: pytest.fail('status reads must be local'))
    response = mobile_client.get(API + '/sessions')
    assert response.status_code == 200
    rows = response.json()['sites']
    assert set(rows) == {'javlibrary', 'fc-javten', 'jable'}
    assert rows['jable'] == {'state': 'unknown', 'checked_at': None, 'available': True}
    assert not rows['javlibrary']['available'] and not rows['fc-javten']['available']
    assert mobile_client.post(API + '/verify', json={'site': 'javlibrary'}).status_code == 409
    assert mobile_client.get(API + '/sessions', headers={'Origin': 'https://example.invalid'}).status_code == 403
    assert mobile_client.post(API + '/verify', headers={'Sec-Fetch-Site': 'cross-site'},
                              json={'site': 'jable'}).status_code == 403
    assert mobile_client.post(API + '/verify', json={'site': 'custom'}).status_code == 422


@pytest.mark.parametrize('site', list(cf_handoff.CF_SITE_ORIGINS))
@pytest.mark.parametrize('challenge', [False, True])
def test_settings_checks_only_fixed_site_and_prompts_only_when_needed(
        mobile_client, broker, monkeypatch, site, challenge):
    calls = []

    def dispatch(key, kind, args):
        assert key == 'loopback' and args['cache_key'] == site
        calls.append(kind)
        if kind in ('check_site', 'begin_solve'):
            assert args['origin_url'] == cf_handoff.CF_SITE_ORIGINS[site]
        if kind == 'check_site' and challenge:
            raise CfChallengeRequired('secret')
        return True

    monkeypatch.setattr(broker, 'submit', dispatch)
    response = mobile_client.post(API + '/verify', json={'site': site})
    assert response.status_code == 200 and response.json()['state'] == 'ready'
    assert calls == (['check_site', 'begin_solve', 'is_ready'] if challenge else ['check_site'])
    snapshot = mobile_client.get(API + '/sessions').json()
    assert snapshot['sites'][site]['state'] == 'ready'
    assert 'https://' not in str(snapshot) and 'secret' not in str(snapshot)
    assert all(kind in cf_handoff.TIMEOUTS for kind in calls + ['cancel_solve'])


def test_api_disconnect_releases_only_the_settings_waiter(broker, monkeypatch):
    dialog = Dialog()
    existing = _start(broker, dialog)
    assert dialog.started.wait(1)

    class Request:
        async def is_disconnected(self):
            return True

    monkeypatch.setattr(cf_mobile, '_require_key', lambda request: 'loopback')
    try:
        asyncio.run(cf_mobile.verify(cf_mobile.VerifyBody(site='jable'), Request()))
        assert not dialog.closed.is_set()
    finally:
        dialog.passed.set()
        existing.release()
    assert existing.done.wait(1)


def test_immediate_retry_waits_for_cancel_to_finish_and_opens_fresh_window(broker):
    first, second = Dialog(), Dialog()
    cleaning = threading.Event()
    resume = threading.Event()

    def close(site):
        cleaning.set()
        assert resume.wait(2)
        first.closed.set()

    first.cancel_solve = close
    ticket = _start(broker, first)
    assert first.started.wait(1)
    ticket.release()
    assert cleaning.wait(1)
    try:
        retry = _start(broker, second)
        assert not second.started.is_set()
        second.passed.set()
    finally:
        resume.set()
    assert retry.wait(threading.Event()) == 'ready'
    retry.release()
    assert first.closed.is_set() and second.calls == [('show', 'jable')]
    assert broker.sessions.status('loopback', 'jable')['state'] == 'ready'


def test_evicted_history_does_not_treat_a_new_challenge_as_solved(broker):
    dialog = Dialog()
    dialog.passed.set()
    passed = _start(broker, dialog)
    assert passed.wait(threading.Event()) == 'ready'
    passed.release()
    generation = broker.sessions.generation('loopback', 'jable')
    for key in range(130):
        broker.sessions.observe(key, 'jable', 'ready')
    assert broker.sessions.status('loopback', 'jable')['state'] == 'unknown'
    retry = _start(broker, dialog, generation=generation)
    assert retry.wait(threading.Event()) == 'ready'
    retry.release()
    assert dialog.calls == [('show', 'jable'), ('show', 'jable')]


@pytest.mark.parametrize('block', [403, 429, 503])
def test_batch_pauses_only_denied_site_and_next_run_reuses_verification(
        broker, library, monkeypatch, block):
    from core import scraper
    from test_jable_source import DETAIL_HTML

    rows = [library.add(number, number=number, directory=library.media / number)
            for number in ('ABC-123', 'DEF-456', 'GHI-789')]
    calls = []
    blocked, granted = True, False

    def dispatch(key, kind, args):
        nonlocal granted
        assert key == 'loopback' and args['cache_key'] == 'jable'
        calls.append(kind)
        if kind == 'fetch':
            if blocked:
                raise CfTransportUnavailable(f'HTTP {block}')
            if not granted:
                raise CfChallengeRequired('fixture')
            number = args['url'].rstrip('/').rsplit('/', 1)[-1].upper()
            return DETAIL_HTML.replace('SSIS-448', number)
        if kind == 'is_ready':
            granted = True
            return True
        assert kind == 'begin_solve'

    def lookup(number, source, **kwargs):
        if source == 'jable':
            return scraper.search_jav_single_source(number, source, **kwargs)
        assert source == 'jav321'
        return library.search(number, source, **kwargs)

    monkeypatch.setattr(broker, 'submit', dispatch)
    monkeypatch.setattr(fill, 'get_cf_transport', cf_handoff.transport)
    monkeypatch.setattr('core.scrapers.jable.get_cf_transport', cf_handoff.transport)
    monkeypatch.setattr('core.source_activity.record_detail', lambda _source: None)
    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    events = library.run({'tags': 'jable', 'plot': 'jav321'})
    report = events[-1]['summary']
    assert calls == ['fetch']
    assert report['failed'] == report['success'] == 3
    assert all(f['source'] == 'jable' and str(block) in f['error'] for f in report['failed_items'])
    assert all(not library.repo.get_by_path(uri).tags for _, uri in rows)
    assert not any(e.get('cf_wait') for e in events)

    blocked = False
    calls.clear()
    resumed = library.run({'tags': 'jable'})
    assert resumed[-1]['summary']['success'] == 3
    assert calls == ['fetch', 'begin_solve', 'is_ready', 'fetch', 'fetch', 'fetch']
    assert sum(bool(e.get('cf_wait')) for e in resumed) == 1
    assert all(library.repo.get_by_path(uri).tags == ['Tag A', 'Tag B'] for _, uri in rows)
    assert broker.sessions.status('loopback', 'jable')['state'] == 'ready'


@pytest.mark.parametrize(('error', 'message'), [
    (CfChallengeRequired('challenge'), '片源验证'),
    (CfTransportUnavailable('HTTP 403'), 'HTTP 403'),
    (CfTransportUnavailable('HTTP 429'), 'HTTP 429'),
    (CfTransportUnavailable('HTTP 503'), 'HTTP 503'),
    (CfTransportUnavailable('raw private error'), '重新打开'),
])
def test_exact_lookup_on_mobile_points_to_the_right_source_without_an_implicit_window(
        broker, monkeypatch, error, message):
    from core import scraper
    from web.routers import search

    calls = []

    def lookup(number, source, **kwargs):
        calls.append(source)
        raise error

    monkeypatch.setattr(search, 'load_config', lambda: {'general': {'locale': 'zh-CN'}})
    monkeypatch.setattr(search, 'mark_manual_activity', lambda: None)
    monkeypatch.setattr(scraper, 'search_jav_single_source', lookup)
    response = search.search(q='ABC-123', source='jable', mode='exact', limit=10, offset=0,
                             maker_key=None, since=None, discovery=False, skip_format_check=False)
    assert calls == ['jable']
    assert not response['success'] and response['data'] == []
    assert 'Jable' in response['error'] and message in response['error']
    assert '桌面' not in response['error'] and 'private' not in response['error']
    assert not broker.sessions.checking('loopback', 'jable')


def test_lost_local_report_releases_only_its_claim_and_duplicate_delivery_is_safe(
        mobile_client, broker):
    claimed = broker._enqueue('loopback', 'fetch', {'cache_key': 'jable'})
    assert broker.claim('loopback')['id'] == claimed.id
    delivered = broker._enqueue('loopback', 'fetch', {'cache_key': 'jable'})
    assert broker.claim('loopback')['id'] == delivered.id
    report = {'id': delivered.id, 'ok': True, 'value': 'ok'}
    assert mobile_client.post(API + '/result', json=report).json()['accepted']
    assert not mobile_client.post(API + '/result', json=report).json()['accepted']
    broker.register_shell('other', ['jable'], shell='mobile')
    foreign = broker._enqueue('other', 'fetch', {'cache_key': 'jable'})
    assert broker.claim('other')['id'] == foreign.id
    for job in (foreign, delivered, claimed):
        assert mobile_client.post(API + '/poll', json={
            'sites': ['jable'], 'hold': 0, 'undelivered': job.id,
        }).status_code == 200
    assert delivered.value == 'ok' and delivered.ok
    assert not foreign.done.is_set()
    assert claimed.done.is_set() and claimed.error == 'unavailable'
    with pytest.raises(CfTransportUnavailable, match='Result delivery failed'):
        broker._raise_for(claimed)

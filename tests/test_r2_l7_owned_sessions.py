from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from core.custom_source import fetch, interpret
from core.metatube import probe
from core.metatube.state import MetatubeConnectionState
from core.scraper import _MetatubeShim
from web.routers import settings_metatube


@pytest.mark.parametrize('borrowed', [True, False])
@pytest.mark.parametrize('fail', [True, False])
def test_custom_scrape_releases_only_owned_session(monkeypatch, borrowed, fail):
    config = SimpleNamespace(timeout=1, proxy_settings=None)
    spec = SimpleNamespace(fetch='plain', id='fixture', steps=[None], number_pattern=None)
    session = Mock()
    response = session.get.return_value
    response.headers = {}
    response.status_code = 200
    if fail:
        response.iter_content.side_effect = requests.Timeout()
    else:
        response.iter_content.return_value = [b'fixture']
    create = Mock(return_value=session)
    monkeypatch.setattr(fetch, 'new_session', create)
    caller_transport = fetch.PlainTransport('fixture', config) if borrowed else None

    def read_page(spec, canon, transport, config):
        raw = transport.request('https://fixture.test/movie')
        assert raw.body_bytes == b'fixture'
        return interpret.ScrapeResult('ok')

    monkeypatch.setattr(interpret, '_single_stage', read_page)
    result = interpret.scrape(spec, 'MV-12', config, transport=caller_transport, budget_s=10)
    assert result.status == ('error' if fail else 'ok')
    if fail:
        assert result.reason == 'timeout'
    create.assert_called_once()
    response.close.assert_called_once()
    if borrowed:
        session.close.assert_not_called()
        caller_transport.close()
    session.close.assert_called_once()


def reply(data=None, status=200):
    response = Mock(status_code=status)
    response.json.return_value = {'data': data}
    return response


def test_metatube_search_uses_one_session_per_search_including_no_match(monkeypatch):
    first, second = Mock(), Mock()
    first.get.side_effect = [reply([{'id': '1'}]), reply({'provider': 'Sample', 'number': 'MV-12', 'title': 'Fixture'})]
    second.get.return_value = reply(None)
    factory = Mock(side_effect=[first, second])
    monkeypatch.setattr(requests, 'Session', factory)
    monkeypatch.setattr('core.scraper.metatube_state', Mock())
    shim = _MetatubeShim('Sample', 'http://localhost', '')
    factory.assert_not_called()
    assert shim.search('MV-12').title == 'Fixture'
    assert first.get.call_count == 2
    first.close.assert_called_once()
    assert shim.search('MV-13') is None
    second.close.assert_called_once()


def test_metatube_probe_closes_worker_session_on_missing_movie(monkeypatch):
    session = Mock()
    session.get.return_value = reply(status=404)
    monkeypatch.setattr(requests, 'Session', lambda: session)
    state = MetatubeConnectionState()
    state.connect('http://localhost', '', ['FANZA'])
    assert probe.probe_all('http://localhost', '', state, ['FANZA']) == {'FANZA': False}
    session.close.assert_called_once()


@pytest.mark.parametrize('startup', [True, False])
def test_metatube_settings_closes_listing_and_token_check_sessions(monkeypatch, startup):
    listing, check = Mock(), Mock()
    listing.get.return_value = reply({'movie_providers': {'FANZA': 'sample'}})
    check.get.return_value = reply(status=401)
    monkeypatch.setattr(requests, 'Session', Mock(side_effect=[listing, check]))
    monkeypatch.setattr(settings_metatube, 'validate_metatube_url', lambda *args, **kwargs: None)
    config = {'url': 'http://localhost', 'token': 'fixture', 'enabled': True}
    if startup:
        assert settings_metatube.startup_reconnect({'metatube': config}) is None
    else:
        assert settings_metatube._connect_sync(config['url'], config['token'], False)['ok'] is False
    listing.close.assert_called_once()
    check.close.assert_called_once()

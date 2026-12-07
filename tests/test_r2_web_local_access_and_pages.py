import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request

from web import lan_listener
from web.routers import config, scanner

# Importing the production app normally installs a file handler in the user's home.
with patch('core.logger.setup_logging'):
    from web import app as web


def request(peer):
    return Request({'type': 'http', 'method': 'GET', 'scheme': 'http', 'path': '/', 'query_string': b'',
                    'headers': [], 'client': (peer, 1) if peer else None, 'server': ('localhost', 80)})


@pytest.mark.parametrize('peer,server_mode,allowed,reads', [
    ('::ffff:127.0.0.1', False, True, 0), ('::1', False, True, 0),
    ('192.0.2.10', False, False, 1), ('192.0.2.10', True, True, 1), (None, False, False, 1),
])
def test_lan_gate_reads_config_off_loop_only_for_remote(monkeypatch, peer, server_mode, allowed, reads):
    threads = []
    def load():
        threads.append(threading.get_ident())
        return {'general': {'server_mode': server_mode}}
    monkeypatch.setattr(web, 'load_config', load)
    downstream = AsyncMock(return_value='allowed')
    response = asyncio.run(web.lan_access_gate(request(peer), downstream))
    assert (response == 'allowed') == allowed
    assert len(threads) == reads and threading.get_ident() not in threads
    if not allowed:
        assert response.status_code == 403


@pytest.mark.parametrize('peer,allowed', [('::ffff:127.0.0.1', True), ('192.0.2.10', False), (None, False)])
def test_server_mode_uses_peer_before_listener_mutation(monkeypatch, peer, allowed):
    stop = Mock()
    save = Mock()
    monkeypatch.setattr(config, 'is_synology', lambda: False)
    monkeypatch.setattr(config, 'get_config_locale', lambda: 'en')
    monkeypatch.setattr(lan_listener.lan_listener, 'stop', stop)
    monkeypatch.setattr(config, 'mutate_config', save)
    result = config.update_general_field('server_mode', config.GeneralFieldRequest(value=False), request(peer))
    assert result['success'] == allowed
    assert save.call_count == stop.call_count == int(allowed)


@pytest.mark.parametrize('peer,expected', [('::ffff:127.0.0.1', 200), ('127.0.0.1', 200), ('192.0.2.10', 403), (None, 403)])
def test_http_browse_authorizes_before_lookup(monkeypatch, peer, expected):
    application = FastAPI()
    application.include_router(scanner.router)
    browse = Mock(return_value={'entries': []})
    monkeypatch.setattr(scanner, '_browse_dir_impl', browse)
    async def get():
        transport = httpx.ASGITransport(app=application, client=(peer, 1234) if peer else None)
        async with httpx.AsyncClient(transport=transport, base_url='http://localhost') as client:
            return await client.get('/api/gallery/browse-dir')
    response = asyncio.run(get())
    assert response.status_code == expected
    assert browse.call_count == int(expected == 200)


@pytest.mark.parametrize('page', ['search', 'scanner', 'showcase', 'insights', 'settings', 'help'])
def test_pages_build_context_and_render_in_worker(monkeypatch, page):
    main_thread = threading.get_ident()
    def context(_):
        assert threading.get_ident() != main_thread
        return {'config': {}}
    def render(_, template, ctx):
        assert threading.get_ident() != main_thread
        return ctx['page']
    monkeypatch.setattr(web, 'get_common_context', context)
    monkeypatch.setattr(web.templates, 'TemplateResponse', render)
    monkeypatch.setattr(lan_listener, 'get_lan_ip', lambda: None)
    monkeypatch.setattr(web, 'snapshot', lambda: None)
    def cold_load():
        assert threading.get_ident() != main_thread
        return SimpleNamespace(enabled=False)
    monkeypatch.setattr(web, 'load_snapshot', cold_load)
    assert asyncio.run(getattr(web, page + '_page')(request('::1'))) == page


def test_index_reads_config_on_worker_and_preserves_legacy_redirect(monkeypatch):
    main_thread = threading.get_ident()
    def load():
        assert threading.get_ident() != main_thread
        return {'general': {'default_page': 'gallery'}}
    monkeypatch.setattr(web, 'load_config', load)
    response = asyncio.run(web.index(request('::1')))
    assert response.status_code == 302 and response.headers['location'] == '/scanner'

"""Offline regressions for public, per-source diagnostics."""
import asyncio
import json
from types import SimpleNamespace

import pytest
import requests

from core.scrapers.actress import orchestrator as actors, xcity, graphis, gfriends, wiki_ja, avbase
from web.routers import actress


@pytest.fixture
def empty(monkeypatch):
    for module, key in ((graphis,'scrape_graphis_photo'), (avbase,'scrape_avbase'),
                        (wiki_ja,'scrape_wiki_ja'), (gfriends,'lookup_gfriends')):
        monkeypatch.setattr(module, key, lambda *a, **k: None)


@pytest.mark.parametrize('code,text,reason', [
    (401, '', 'restricted'), (403, '', 'restricted'), (429, '', 'restricted'),
    (503, '', 'unreachable'), (404, '', 'not_found'),
    (200, '<a title="Other" href="detail/1/">Other</a>', 'not_found'),
    (200, '<a title="Demo" href="detail/1/">Demo</a>', 'layout'),
    (200, '<html><title>Just a moment...</title></html>', 'restricted'),
])
def test_preview_classifies_site_without_adding_fake_profiles(monkeypatch, empty, code, text, reason):
    monkeypatch.setattr(requests, 'get', lambda *a, **k: SimpleNamespace(status_code=code, text=text))
    out = actors.get_actress_profile_preview('Demo')
    assert out['source_issues']['xcity'] == reason
    assert not any(out['sources'].values())


def test_avatar_picker_reports_sources_independently_and_contains_no_queries(monkeypatch):
    monkeypatch.setattr(actress, '_load_actress', lambda name: (None, SimpleNamespace(name=name, photo_source='upload')))
    monkeypatch.setattr(actress, '_get_random_videos_with_covers', lambda *a: [])
    monkeypatch.setattr(actress, 'graphis_candidates', lambda *a: [])
    monkeypatch.setattr(requests, 'head', lambda *a, **k: SimpleNamespace(status_code=404))

    def get(url, **kwargs):
        if 'wikipedia.org' in url:
            raise requests.Timeout('sensitive URL')
        return SimpleNamespace(status_code=403, text='')
    monkeypatch.setattr(requests, 'get', get)

    async def collect():
        response = await actress.list_photo_candidates('Demo', 0, '')
        return ''.join([x async for x in response.body_iterator])

    raw = asyncio.run(collect())
    assert 'Demo' not in raw and 'sensitive' not in raw
    data = json.loads(raw.split('event: done\ndata: ')[-1])
    assert data['total'] == 0
    issues = data['source_issues']
    assert issues['gfriends'] == 'not_found'
    assert issues['wiki'] == 'timeout'
    assert issues['xcity'] == 'restricted'


def test_partial_timeout_does_not_poison_profile_cache(monkeypatch, empty):
    def slow(*args):
        raise requests.Timeout()
    monkeypatch.setattr(xcity, 'scrape_xcity', slow)
    monkeypatch.setattr(wiki_ja, 'scrape_wiki_ja', lambda *a: {'height': 162})
    profile = actors.get_actress_profile('fixture-issues-01')
    assert profile.data['height'] == 162
    assert profile.source_issues['xcity'] == 'timeout' and profile.timed_out
    assert actors.get_cached_profile('fixture-issues-01') is None

def test_visible_library_profile_waits_for_first_late_text_without_resubmitting(monkeypatch, empty):
    from concurrent import futures
    from threading import Event
    calls = []
    release = Event()
    wait = futures.wait

    def controlled_wait(tasks, timeout, **options):
        if options.get('return_when') == futures.FIRST_COMPLETED:
            release.set()
        return wait(tasks, timeout=timeout, **options)

    def wiki(name):
        calls.append(name)
        assert release.wait(2)
        return {'hometown': 'Text arrived'}

    monkeypatch.setattr(actors, '_cache', {})
    monkeypatch.setattr(actors, '_FETCH_BUDGET_S', 0.05)
    monkeypatch.setattr(futures, 'wait', controlled_wait)
    monkeypatch.setattr(wiki_ja, 'scrape_wiki_ja', wiki)
    monkeypatch.setattr(xcity, 'scrape_xcity', lambda *a: None)
    monkeypatch.setattr(graphis, 'scrape_graphis_photo', lambda *a: {'prof_url': 'https://example.test/img'})
    try:
        profile = actors.get_actress_profile('Visible', wait_for_text=True)
        assert profile.data['text']['hometown'] == 'Text arrived'
        assert calls == ['Visible']
    finally:
        release.set()

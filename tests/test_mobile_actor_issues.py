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


@pytest.mark.parametrize('display,ja', [('示例芽衣','示例めい'), ('花泽优','花澤ゆう')])
def test_verified_chinese_titles_use_same_person_for_japanese_lookup_and_keep_local_name(
        display, ja, empty, monkeypatch):
    from core.scrapers.actress import photo_albums as albums
    monkeypatch.setattr(actors, '_cache', {})
    monkeypatch.setattr(xcity,'scrape_xcity',lambda *a:None)
    monkeypatch.setattr(wiki_ja,'scrape_wiki_ja',lambda n: {'height':'164cm'} if n == ja else None)

    def get(url, *, params=None):
        if 'zh.wikipedia.org/w/api' in url:
            assert params['titles'] == display and params['converttitles'] == 1
            return json.dumps({'query':{'pages':[{'title':display, 'pageprops':{'wikibase_item':'Q123'},
                 'langlinks':[{'lang':'ja','title':ja}]}]}})
        if 'wikidata.org' in url:
            def claim(value):
                return {'mainsnak':{'datavalue':{'value':value}}}
            return json.dumps({'entities':{'Q123':{
                'claims':{'P31':[claim({'id':'Q5'})], 'P106':[claim({'id':'Q1079215'})],
                          'P569':[claim({'time':'+1995-10-01T00:00:00Z','precision':11})]},
                'labels':{'ja':{'value':ja}, 'en':{'value':'Example Person'}},
                'sitelinks':{'jawiki':{'title':ja}, 'zhwiki':{'title':display}}}}})
        assert 'zh.wikipedia.org/wiki/' in url
        return """<table class="infobox"><tr><th>身高／体重</th><td>170 厘米</td></tr>
        <tr><th>三围</th><td>82 - 58 - 85 cm</td></tr>
        <tr><th>别名</th><td>Other</td></tr></table>"""
    monkeypatch.setattr(albums, '_get', get)
    data = actors.get_actress_profile(display,wait_for_text=True,refresh=True).data
    assert data and data['name'] == display
    assert data['text']['height'] == '164cm' and data['text']['waist'] == '58cm'
    assert data['text']['birth'] == '1995-10-01' and data['text']['name_en'] == 'Example Person'
    assert ja in data['text']['aliases'] and ja in data['lookup_names']
    assert 'Other' not in data['lookup_names']


@pytest.mark.parametrize('props,job', [({'disambiguation':'','wikibase_item':'Q42'},'Q1079215'),
                                        ({'wikibase_item':'Q42'},'Q99999')])
def test_ambiguous_or_non_performer_page_never_relabels_a_library_actor(monkeypatch,empty,props,job):
    from core.scrapers.actress import photo_albums as albums
    def get(url, *, params=None):
        if 'wikipedia' in url:
            return json.dumps({'query':{'pages':[{'title':'同名人物','pageprops':props,
                'langlinks':[{'lang':'ja','title':'別人'}]}]}})
        return json.dumps({'entities':{'Q42':{'claims':{
            'P31':[{'mainsnak':{'datavalue':{'value':{'id':'Q5'}}}}],
            'P106':[{'mainsnak':{'datavalue':{'value':{'id':job}}}}]},
            'sitelinks':{'jawiki':{'title':'別人'}}}}})
    monkeypatch.setattr(albums,'_get',get)
    monkeypatch.setattr(xcity,'scrape_xcity',lambda n:{'height':'160cm'} if n=='別人' else None)
    assert actors.get_actress_profile('同名人物', wait_for_text=True,refresh=True).data is None


def test_confirmed_linked_infobox_still_resolves_when_wikidata_times_out(monkeypatch,empty):
    from core.scrapers.actress import photo_albums as albums
    def get(url, *,params=None):
        if 'w/api' in url and 'zh.wikipedia.org' in url:
            return json.dumps({'query':{'pages':[{'title':'示例姓名',
                'pageprops':{'wikibase_item':'Q123'}, 'langlinks':[{'lang':'ja','title':'見本あい'}]}]}})
        if 'wikidata.org' in url:
            raise requests.Timeout()
        return """<link hreflang="ja" href="https://ja.wikipedia.org/wiki/見本あい"/>
            <table class="infobox"><tr><th class="role">AV女優</th></tr>
            <tr><th>身高</th><td>168 厘米</td></tr></table>"""
    monkeypatch.setattr(albums,'_get',get)
    monkeypatch.setattr(xcity,'scrape_xcity',lambda n:{'cup':'C'} if n=='見本あい' else None)
    result = actors.get_actress_profile('示例姓名',wait_for_text=True,refresh=True)
    assert result.data and result.data['text']['cup']=='C'
    assert result.data['text']['height']=='168cm'


@pytest.mark.parametrize('target,expected',[
    ('https://zh.wikipedia.org/wiki/範例亞', '見本あい'),
    ('https://outside.test/wiki/範例亞', None),
    ('https://zh.wikipedia.org/wiki/Category:範例亞', None),
])
def test_cjk_fallback_only_accepts_an_exact_same_site_article_redirect(target,expected,monkeypatch):
    from core.scrapers.actress import linked_profiles, photo_albums as albums, diagnostics
    def get(url, *, params=None):
        from urllib.parse import unquote
        if 'api.php' in url:
            raise requests.Timeout()
        if unquote(url).endswith('范例亚'):
            response = requests.Response()
            response.status_code = 301
            response.headers['location'] = target
            raise requests.HTTPError(response=response)
        assert unquote(url)=='https://zh.wikipedia.org/wiki/範例亞'
        return """<link hreflang="ja" href="https://ja.wikipedia.org/wiki/見本あい"/>
            <table class="infobox"><tr><th class="role">AV女優</th></tr>
            <tr><th>身高</th><td>169 厘米</td></tr></table>"""
    monkeypatch.setattr(albums, '_get', get)
    result,_ = diagnostics.observe(linked_profiles.resolve,'范例亚')
    assert (result or {}).get('query') == expected


def test_japanese_names_do_not_wait_to_start_the_ordinary_sources(monkeypatch, empty):
    from threading import Event
    from core.scrapers.actress import linked_profiles
    started = Event()
    observed = []

    def linked(name):
        observed.append(started.wait(1))
        return dict(query=name, names=["中文名"], zh="", fields={"birth": "1995-01-01"})

    def ordinary(name):
        started.set()
        return {"height": "165cm"}

    monkeypatch.setattr(linked_profiles, "resolve", linked)
    monkeypatch.setattr(xcity, "scrape_xcity", ordinary)
    result = actors.get_actress_profile("試験めい", wait_for_text=True, refresh=True)
    assert observed == [True]
    assert result.data["text"]["birth"] == "1995-01-01"
    assert result.data["text"]["height"] == "165cm"
    assert result.data["lookup_names"] == ["中文名"]

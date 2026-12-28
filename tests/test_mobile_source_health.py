"""Public metadata and version rejection regression tests, all network calls mocked."""

from types import SimpleNamespace
import json

import pytest
import requests
from core import scraper, source_probe
from core.scrapers import javdb, javdb_api
from core.scrapers.errors import SourceBlocked


def answer(code=200, body=None, *, url='https://example.invalid/api'):
    r = requests.Response()
    r.status_code = code
    r.url = url
    r.headers['Content-Type'] = 'application/json'
    r._content = json.dumps(body or {}).encode('utf8')
    r._content_consumed = True
    return r


@pytest.fixture
def guard(monkeypatch):
    from core.scrapers import source_health

    monkeypatch.setattr(source_health, '_deadlines', {})
    monkeypatch.setattr(source_health, '_now', lambda: 100.0)
    return source_health


def test_javdb_upgrade_stops_mirrors_and_all_api_consumers_without_affecting_html(monkeypatch, guard):
    attempts = []

    def version(*args, **kwargs):
        attempts.append(1)
        return answer(body={'success': False, 'action': 'UpgradeRequired'})

    monkeypatch.setattr(javdb_api, '_signed_get', version)
    for operation in [
        lambda: javdb_api.api_search('ABC-123'),
        lambda: javdb_api.api_movie_detail('id'),
        lambda: javdb_api.api_search_page('ABC', 1),
        lambda: javdb_api.api_search_typed('actor', 'test'),
    ]:
        with pytest.raises(guard.VersionRejected):
            operation()
    assert attempts == [1]
    assert guard.paused('javdb:api') and not guard.paused('javdb')
    scraper_instance = javdb.JavDBScraper()
    monkeypatch.setattr(javdb, 'rate_limit', lambda _: None)
    monkeypatch.setattr(scraper_instance, 'search_via_html', lambda number, **kw: 'usable page')
    assert scraper_instance.search('ABC-123') == 'usable page'
    assert scraper_instance.search('ABC-123', title_only=True) == 'usable page'
    assert attempts == [1]
    monkeypatch.setattr(guard, '_now', lambda: 100.0 + guard.COOLDOWN + 1)
    monkeypatch.setattr(
        javdb_api, '_signed_get', lambda *a, **kw: answer(body={'success': 1, 'data': {'rows': [1]}})
    )
    assert javdb_api.api_get('/api/example') == {'rows': [1]}


@pytest.mark.parametrize(
    'status,body',
    [
        (426, {}),
        (200, {'code': 'CLIENT_VERSION_TOO_OLD'}),
        (200, {'success': False, 'error': {'code': 'upgrade_required'}}),
        (200, {'errors': [{'extensions': {'code': 'UnsupportedClientVersion'}}]}),
    ],
)
def test_other_metadata_endpoints_pause_only_explicit_version_rejections(
    guard, monkeypatch, status, body
):
    from core.proxy_policy import new_session, ProxySettings

    calls = []

    def send(self, request, **kwargs):
        calls.append(1)
        return answer(status, body, url=request.url)

    monkeypatch.setattr(requests.Session, 'send', send)
    for _ in range(2):
        with pytest.raises(guard.VersionRejected):
            new_session('dmm', settings=ProxySettings()).post('https://example.invalid/graphql', json={})
    assert len(calls) == 1 and guard.paused('dmm') and not guard.paused('javbus')


@pytest.mark.parametrize(
    'data',
    [
        {'success': False, 'action': 'NoResults'},
        {'success': True, 'action': 'UpgradeRequired', 'data': {}},
        {'title': 'UpgradeRequired'},
        {'success': False, 'message': 'upgrade required'},
        {'errors': [{'extensions': {'code': 'NOT_FOUND'}}]},
    ],
)
def test_no_false_version_outages(guard, data):
    guard.observe_response('jav321', answer(200, data))
    assert not guard.paused('jav321')


def test_timeout_and_malformed_envelope_still_try_another_endpoint(guard, monkeypatch):
    def valid(*a, **kw):
        if len(calls) == 0:
            calls.append(1)
            raise requests.Timeout()
        return answer(200, {'success': True, 'data': {'id': 'right'}})

    calls = []
    monkeypatch.setattr(javdb_api, '_signed_get', valid)
    assert javdb_api.api_get('/x') == {'id': 'right'} and not guard.paused('javdb:api')


def test_javdb_rejects_interstitial_without_marking_the_app_version_bad(guard, monkeypatch):
    from core.scrapers import javdb

    data = (
        '<title>Just a moment...</title><script src="/cdn-cgi/challenge-platform/"></script>'
        + ' ' * 24000
    )
    fake = SimpleNamespace(status_code=200, text=data)
    client = javdb.JavDBScraper()
    monkeypatch.setattr(
        client, '_new_session', lambda: SimpleNamespace(get=lambda *a, **kw: fake, close=lambda: None)
    )
    with pytest.raises(SourceBlocked):
        client._get_html_plain('https://javdb.com/search')
    assert not guard.paused('javdb:api')


def test_javdb_web_fallback_supplies_full_fields_with_japanese_labels(guard, monkeypatch):
    monkeypatch.setattr(javdb, 'rate_limit', lambda _: None)
    monkeypatch.setattr(
        javdb_api, '_signed_get', lambda *a, **kw: answer(200, {'action': 'UpgradeRequired'})
    )
    search = '<div class="movie-list"><div class="item"><a href="/v/x"><span class="video-title"><strong>ABC-123</strong></span></a></div></div>'
    info = '<div class="video-detail"><h2><span class="origin-title">ABC-123 春の雨</span><strong class="current-title">译名</strong></h2></div>'
    for tag, value in [
        ('品番', 'ABC-123'),
        ('発売日', '2024-05-05'),
        ('出演者', '<a>テスト</a><strong class="female"></strong>'),
        ('ジャンル', '<a>履歴</a><a>映像</a>'),
        ('収録時間', '97 分'),
        ('メーカー', '東'),
        ('監督', '山田'),
        ('シリーズ', '旅'),
        ('レーベル', '文庫'),
    ]:
        info += (
            f'<div class="panel-block"><strong>{tag}:</strong><span class="value">{value}</span></div>'
        )
    info += '<div class="video-cover"><img data-src="https://img.example/cover.jpg"></div>'
    info += (
        '<div class="preview-images"><a class="tile-item" href="https://img.example/a.jpg"></a></div>'
    )
    monkeypatch.setattr(
        javdb.JavDBScraper, '_get_html', lambda self, url: search if 'search?' in url else info
    )
    card = scraper.search_jav('ABC-123', source='javdb')
    assert card['title'] == '春の雨' and card['number'] == 'ABC-123'
    assert card['actors'] == ['テスト'] and card['tags'] == ['履歴', '映像']
    assert card['cover'] == 'https://img.example/cover.jpg' and card['sample_images'] == [
        'https://img.example/a.jpg'
    ]
    assert card['maker'] == '東' and card['director'] == '山田' and card['duration'] == 97
    assert card['label'] == '文庫' and card['series'] == '旅' and card['date'] == '2024-05-05'
    info = info.replace('>ABC-123</span>', '>XYZ-999</span>')
    assert not scraper.search_jav('ABC-123', source='javdb')


def test_no_silent_lookup_of_an_unrelated_jav321_number(guard, monkeypatch):
    from core.scrapers import jav321

    def doc(code):
        return f'<a href="/video/one"></a><h3>春の光</h3><div class="col-md-9"><b>品番</b>: {code}<br><b>ジャンル</b> <a href="/genres/a">旅</a><a href="/genres/b">空</a><br></div>'

    monkeypatch.setattr(jav321, 'rate_limit', lambda _: None)
    monkeypatch.setattr(jav321, 'post_html', lambda *a, **kw: doc('ZZZ-999'))
    assert not jav321.JAV321Scraper().search('ABC-123')
    monkeypatch.setattr(jav321, 'post_html', lambda *a, **kw: doc('abc-123'))
    assert jav321.JAV321Scraper().search('ABC-123').tags == ['旅', '空']


def test_heyzo_current_japanese_page_and_thumbnail_parser(monkeypatch):
    from core.scrapers import heyzo

    html = """<meta property="og:image" content="/images/main.jpg"><main>
    <h1>青空</h1>
    <div class="Movie_item__abc"><span>出演</span><a>星</a></div>
    <div class="Movie_item__abc"><span>配信日</span>2025年3月9日</div>
    <div class="Movie_item__abc"><span>シリーズ</span><a>旅</a></div>
    <div class="Movie_item__abc"><span>タグ</span><a>花</a><a>夏</a></div>
    <div class="Movie_item__abc"><span>評価</span>4.6 <a>コメント 21 件</a></div>
    <p class="Movie_memo__abc">テスト</p>
    <img src="/_next/image?url=%2Fgallery%2Fthumbnail_001.jpg&amp;w=122">
    <img src="/gallery/thumbnail_001.jpg"><img src="/banner.jpg"></main>"""
    cli = heyzo.HEYZOScraper()

    def get(url, **kw):
        assert url == 'https://www.heyzo.com/movie/0783'
        return SimpleNamespace(status_code=200, content=html.encode(), url=url)

    monkeypatch.setattr(cli._session, 'get', get)
    monkeypatch.setattr(heyzo, 'rate_limit', lambda *a: None)
    card = cli.search('HEYZO-0783')
    assert card.title == '青空' and card.title_is_original
    assert (card.date, card.rating, card.votes, card.series, card.summary) == (
        '2025-03-09',
        4.6,
        21,
        '旅',
        'テスト',
    )
    assert card.cover_url == 'https://www.heyzo.com/images/main.jpg'
    assert card.tags == ['花', '夏'] and card.actresses[0].name == '星'
    assert card.sample_images == ['https://www.heyzo.com/gallery/001.jpg']
    html = '<html><body><h1>お探しのページ</h1></body></html>'
    assert not cli.search('HEYZO-0783')


def test_avsox_approved_domain_no_redirect_or_mismatched_detail(monkeypatch):
    from core.scrapers.avsox import AVSOXScraper

    client = AVSOXScraper()
    assert client.BASE_DOMAINS == ['https://avsox.shop']

    def get(url, **kw):
        assert kw['allow_redirects'] is False
        return SimpleNamespace(
            url='https://elsewhere.invalid/cn',
            status_code=200,
            text='<meta name="csrf-token" content="fake">',
        )

    monkeypatch.setattr(client._session, 'get', get)
    assert client._ensure_session() == (None, None)
    monkeypatch.setattr(client, '_search_movie_id', lambda _: '01')
    data = {'movieId': '01', 'movieFanHao': 'XYZ-999', 'title_ja': '雨'}
    monkeypatch.setattr(client, '_get_movie', lambda _: data)
    assert client._lookup('ABC-123', client.BASE_DOMAINS[0]) is None
    data.update(movieFanHao='ABC-123')
    assert client._lookup('ABC-123', client.BASE_DOMAINS[0]).title_is_original


def test_version_pause_survives_phone_restart_and_connection_test(guard, monkeypatch, tmp_path):
    monkeypatch.setenv('OPENAVER_MOBILE', '1')
    monkeypatch.setenv('OPENAVER_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(guard, '_loaded', None)
    client = javdb.JavDBScraper()
    plan = client.probe_plan(1)
    assert len(plan.targets) == 1
    pr = source_probe.ProbeResponse(200, {}, b'{"success":false,"action":"UpgradeRequired"}', True)
    assert not plan.targets[0].check(pr)
    guard._deadlines.clear()
    guard._loaded = None
    assert guard.paused('javdb:api')
    assert [t.host for t in client.probe_plan(1).targets] == ['javdb.com']
    with pytest.raises(guard.VersionRejected):
        plan.targets[0].send()


@pytest.mark.parametrize(
    'sid,number',
    [
        ('jav321', 'ABC-123'),
        ('javbus', 'ABC-123'),
        ('dmm', 'ABC-123'),
        ('heyzo', 'HEYZO-0783'),
        ('avsox', '123456-123'),
        ('fc2', 'FC2-1234567'),
        ('d2pass', '123456-123'),
    ],
)
def test_disabled_channel_surfaces_as_failure_at_metadata_dispatch(guard, monkeypatch, sid, number):
    def no_network(*a, **kw):
        pytest.fail('network should have been skipped')

    monkeypatch.setattr(requests.Session, 'send', no_network)
    with pytest.raises(guard.VersionRejected):
        guard.observe(sid, 426)
    with pytest.raises(guard.VersionRejected):
        scraper.search_jav(number, source=sid, surface_access_errors=True)


def test_d2pass_uses_only_matching_movie_id_and_japanese_title(guard):
    from core.scrapers.d2pass import D2PassScraper

    d = D2PassScraper()
    data = dict(Status=True, MovieID='101111_111', Title='青空')
    assert not d._parse_json(data, '1pondo', '120415_201')
    data.update(MovieID='120415_201')
    assert d._parse_json(data, '1pondo', '120415_201').title_is_original
    data.update(Title='', TitleEn='Translated')
    assert not d._parse_json(data, '1pondo', '120415_201').title_is_original


def test_4xx_version_response_is_not_retried(guard, monkeypatch):
    calls = []

    def rejected(*a, **kw):
        calls.append(1)
        return answer(400, dict(code='UnsupportedAppVersion'))

    monkeypatch.setattr(javdb_api, '_signed_get', rejected)
    for _ in range(2):
        with pytest.raises(guard.VersionRejected):
            javdb_api.api_get('/v')
    assert len(calls) == 1


@pytest.mark.parametrize('sid,code', [('fc2', 'FC2-1234567'), ('d2pass', '120415_201')])
def test_other_sources_access_denied_is_not_a_miss(sid, code, guard, monkeypatch):
    calls = []

    def denied(self, *a, **kw):
        calls.append(1)
        return answer(403)

    monkeypatch.setattr(requests.Session, 'send', denied)
    with pytest.raises(SourceBlocked):
        scraper.search_jav(code, source=sid, surface_access_errors=True, title_only=True)
    assert calls == [1] and not guard.paused(sid)


@pytest.mark.parametrize(
    'credits,names',
    [
        ({'seller': {'name': 'Studio'}}, []),
        (
            {'actor': [{'@type': 'Person', 'name': 'Aki'}, None, 'Haru', {'name': 'Aki'}]},
            ['Aki', 'Haru'],
        ),
        ({'performer': {'@type': 'Person', 'name': 'Hana'}}, ['Hana']),
        ({'actor': {'@type': 'Organization', 'name': 'Label'}}, []),
    ],
)
def test_fc2_distinguishes_performers_from_seller(credits, names):
    from core.scrapers.fc2_official import FC2OfficialScraper

    assert FC2OfficialScraper._cast(credits) == names


def test_version_pause_saved_on_first_launch_even_before_catalog(guard, tmp_path, monkeypatch):
    root = tmp_path / 'first' / 'private'
    monkeypatch.setenv('OPENAVER_MOBILE', '1')
    monkeypatch.setenv('OPENAVER_DATA_DIR', str(root))
    monkeypatch.setattr(guard, '_loaded', None)
    with pytest.raises(guard.VersionRejected):
        guard.observe('jav321', 426)
    assert set(json.loads((root / 'source-version-breaks.json').read_text())) == {'jav321'}


def test_javdb_current_gender_classes_and_legacy_markers_are_scoped_to_the_cast_block():
    from bs4 import BeautifulSoup

    def cast(links):
        soup = BeautifulSoup(
            '<div class="panel-block"><strong>演員:</strong><span class="value">'
            + links
            + '</span></div>',
            'html.parser',
        )
        return [v.name for v in javdb._parse_panel_blocks(soup)['actresses']]

    assert cast(
        '<a class="actor-female">A</a><a>B</a><a class="actor-male">C</a><a class="actor-female">A</a>'
    ) == ['A']
    assert cast('<a>A</a><i class="female"></i><a>B</a><i class="male"></i>') == ['A']
    assert cast('<a>A</a><a>B</a>') == ['A', 'B']


def test_fc2_metadata_description_preserves_prose_without_markup_or_a_duplicate_title():
    from core.scrapers.fc2_official import FC2OfficialScraper as F

    assert F._summary({'description': '<p>海の声</p><p>星の光</p>'}, '空') == '海の声 星の光'
    assert F._summary({'description': '空'}, '空') == ''
    assert F._summary(None, '空') == ''
    assert F._summary({'description': []}, '空') == ''

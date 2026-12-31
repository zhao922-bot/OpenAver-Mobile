"""Only metadata belonging to the requested work may reach the library."""
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from core import element_backfill as fill, element_sources, scraper
from core.metatube import state as mt
from core.scrapers import jav321, javbus, javdb, jable
from test_element_backfill import library  # noqa: F401


def _bare(cls, source):
    instance = object.__new__(cls)
    instance.source_name = source
    instance.config = SimpleNamespace(timeout=3, delay=0)
    instance._proxy_kwargs = lambda: {}
    return instance


@pytest.fixture
def metatube(library, monkeypatch):
    state = mt.MetatubeConnectionState()
    state.connect('http://fixture.invalid', '', ['Demo'])
    for mod in (scraper, element_sources):
        monkeypatch.setattr(mod, 'metatube_state', state)
    monkeypatch.setattr(fill, 'search_jav_single_source', scraper.search_jav_single_source)
    client = MagicMock()
    client.__enter__.return_value = client
    monkeypatch.setattr(scraper, 'MetatubeHttpClient', lambda *a, **kw: client)
    client.search.return_value = [
        dict(id='1', number='ＡＢＣ＿１２３', provider='Demo'),
        dict(id='2', number='ABC-124', provider='Demo', homepage='https://video.dmm.co.jp/2'),
    ]
    client.get_info.side_effect = lambda provider, key: dict(
        id=key, number='ABC-123' if key == '1' else 'ABC-124', provider=provider,
        title='Fixture', genres=['Demo'], actors=['Demo'], summary='Fixture plot',
        cover_url='https://fixture.invalid/image.jpg', preview_images=['https://fixture.invalid/frame.jpg'])
    return client


def test_exact_provider_number_precedes_release_type(metatube):
    card = scraper.search_jav_single_source('ABC-123', source='metatube:Demo', javbus_lang='ja')
    assert card['number'] == 'ABC-123'
    metatube.get_info.assert_called_once_with('Demo', '1')


@pytest.mark.parametrize('different', ['list', 'detail', 'id', 'unverified'])
@pytest.mark.parametrize('single', [False, True])
def test_metatube_never_writes_a_neighbouring_result(library, metatube, single, different):
    file, uri = library.add()
    client = metatube
    if different == 'list':
        client.search.return_value = client.search.return_value[1:]
    else:
        client.search.return_value = [{'id': '1', 'number': 'ABC-123'}]
        payload = client.get_info.side_effect('Demo', '2')
        if different == 'detail':
            payload['id'] = '1'
        if different == 'id':
            payload['number'] = 'ABC-123'
        if different == 'unverified':
            client.search.return_value = [{'id': '2'}]
            del payload['number']
        client.get_info.side_effect = None
        client.get_info.return_value = payload
    sources = dict.fromkeys(('cover', 'plot', 'samples', 'tags'), 'metatube:Demo')
    result = list(fill.backfill_events(
        library.db, library.config, sources, threading.Event(), file_path=uri if single else None,
        include_details=single))[-1]['summary']
    assert not any(result['fields_filled'].values())
    assert not library.downloads and not file.with_suffix('.nfo').exists()
    assert not library.repo.get_by_path(uri).tags
    if different == 'list':
        client.get_info.assert_not_called()


def _page321(number='ABC-123', heading='h1'):
    return f"""
    <div class="panel">
      <div class="panel-heading"><{heading}>Fixture<small>Tail</small></{heading}></div>
      <div class="panel-body"><div class="row">
        <div class="col-md-3"><img src="/actual.jpg"></div>
        <div class="col-md-9"><b>品番：</b> {number}<br>
        <b>メーカー</b>: <a href="/maker/1">Studio</a><br>
        <a href="/star/1">Performer</a><a href="/genres/2">Tag</a> 2025-02-01</div>
      </div><div class="row"><div class="col-md-12">Synopsis</div></div></div>
    </div>
    <div class="row"><a href="/video/abc00124">Related</a><a href="/star/2">Other</a></div>
    """


@pytest.mark.parametrize('heading', ['h1', 'h3'])
def test_jav321_redirected_detail_never_follows_recommendations(monkeypatch, heading):
    page = '<div class="col-md-3"><img src="/other.jpg"></div>2020-01-01' + _page321('abc00123', heading)
    monkeypatch.setattr(jav321, 'post_html', Mock(return_value=page))
    fetch = Mock(return_value=None)
    monkeypatch.setattr(jav321, 'get_html', fetch)
    card = _bare(jav321.JAV321Scraper, 'jav321').search('ABC-123')
    fetch.assert_not_called()
    assert card.title == 'Fixture' and card.cover_url.endswith('/actual.jpg')
    assert card.maker == 'Studio' and card.tags == ['Tag'] and card.date == '2025-02-01'
    assert [actor.name for actor in card.actresses] == ['Performer']
    assert card.summary == 'Synopsis'


@pytest.mark.parametrize('page', [
    _page321('ABC-124'), _page321('ABC-123').replace('>Fixture', '>ABC-124 Fixture'),
    '<div class="row"><a href="/video/abc00124">Other</a></div>',
    '<div class="row"><a href="https://other.invalid/video/abc00123">ABC-123</a></div>',
], ids=['other-id', 'other-heading', 'related', 'foreign-host'])
def test_jav321_rejects_conflicting_or_foreign_details(monkeypatch, page):
    monkeypatch.setattr(jav321, 'post_html', Mock(return_value=page))
    fetch = Mock(return_value=_page321())
    monkeypatch.setattr(jav321, 'get_html', fetch)
    assert not _bare(jav321.JAV321Scraper, 'jav321').search('ABC-123')
    fetch.assert_not_called()


def test_jav321_follows_only_matching_list_entry(monkeypatch):
    page = '<div class="row"><a href="/video/abc00124"></a><a href="/video/abc00123"></a></div>'
    monkeypatch.setattr(jav321, 'post_html', Mock(return_value=page))
    fetch = Mock(return_value=_page321())
    monkeypatch.setattr(jav321, 'get_html', fetch)
    card = _bare(jav321.JAV321Scraper, 'jav321').search('ABC-123')
    assert card.title == 'Fixture'
    assert fetch.call_args.args[0] == 'https://www.jav321.com/video/abc00123'
    fetch.assert_called_once()


@pytest.mark.parametrize('heading,canonical', [
    ('ＡＢＣ－１２４', ''), ('ABC-124', ''), ('ABC-123', 'abc-124'),
    ('FC2-PPV-1234568', 'fc2-1234567'),
])
def test_jable_does_not_trust_just_one_of_the_page_ids(heading, canonical):
    number = 'FC2-1234567' if heading.startswith('FC2') else 'ABC-123'
    html = f"""<link rel="canonical" href="https://jable.tv/videos/{canonical}/">
    <meta property="og:title" content="{number} Correct">
    <div class="info-header"><h4>{heading} Fixture</h4></div>
    <h5 class="tags"><a href="/tags/x/">Tag</a></h5>"""
    assert not jable.parse_detail(html, number, jable.detail_url_for(number))


def test_jable_skips_login_and_related_content():
    page = '<title>Sign in</title><nav><h5 class="tags"><a>Site</a></h5></nav>'
    url = jable.detail_url_for('ABC-123')
    assert not jable.parse_detail(page, 'ABC-123', url)
    page = """<div class="info-header"><h4>ABC-123 Fixture</h4></div>
    <section class="recommendations">
      <h5 class="tags"><a href="/tags/1/">Related</a></h5>
      <a class="model">Someone</a><span class="duration">59:00</span>
      <video poster="/other.jpg"></video><div class="description">Other</div>
    </section>"""
    fields = jable.parse_detail(page, 'ABC-123', url)
    assert fields['title'] == 'Fixture'
    assert not any(fields[k] for k in ('tags', 'actresses', 'cover_url', 'summary', 'duration'))


def _bus_response(section, title='ABC-123 Fixture', path='ABC-123'):
    html = f"""<h3>{title}</h3><div class="info col-md-3">{section}</div>
    <a class="bigImage" href="//images.invalid/cover.jpg"></a>
    <div id="sample-waterfall"><a href="//images.invalid/sample.jpg"></a>
    <a href="/local.jpg"></a><a href="javascript:void(0)"></a></div>"""
    instance = _bare(javbus.JavBusScraper, 'javbus')
    instance.lang = 'ja'
    instance._session = Mock()
    instance._session.get.return_value = SimpleNamespace(
        status_code=200, text=html, url='https://www.javbus.com/ja/' + path)
    return instance


@pytest.mark.parametrize('section,title,path', [
    ('<p>識別碼: ABC-124</p>', 'ABC-123 Title', 'ABC-123'),
    ('<p>品番: ABC-123</p>', 'ABC-124 Title', 'ABC-123'),
    ('<p>品番: ABC-123</p>', 'ABC-123 Title', 'ABC-124'),
])
def test_javbus_checks_all_strong_ids(section, title, path):
    instance = _bus_response(section, title, path)
    assert not instance.search('ABC-123')
    assert not instance.search('ABC-123', title_only=True)


def test_javbus_parses_link_fields_without_taking_the_next_label():
    section = """<p>品番：ABC-123</p><p>ジャンル:</p>
    <p>出演者:<a href="/star/y">Actor</a></p>
    <p>シリーズ:<a href="/series/x">ジャンル Test</a></p>"""
    card = _bus_response(section).search('ABC-123')
    assert card.title == 'Fixture' and not card.tags
    assert [actor.name for actor in card.actresses] == ['Actor']
    assert card.series == 'ジャンル Test'
    assert card.cover_url == 'https://images.invalid/cover.jpg'
    assert card.sample_images == ['https://images.invalid/sample.jpg', 'https://www.javbus.com/local.jpg']


def test_javbus_keeps_continuations_and_localized_labels():
    section = """<p>識別碼：ABC-123</p><p>類別:</p><p><a href="/genre/x">Genre</a></p>
    <p>演員:</p><p><a href="/star/y">Actor</a></p>"""
    card = _bus_response(section).search('ABC-123')
    assert card.tags == ['Genre'] and card.actresses[0].name == 'Actor'


@pytest.mark.parametrize('listed', ['ABC-123', 'ABC_123', 'ＡＢＣ－１２３'])
def test_javdb_checks_rest_of_same_page_without_requesting_nonmatches(listed):
    def item(code):
        return f'<div class="item"><a href="/v/key"><div class="video-title"><strong>{code}</strong></div></a></div>'

    instance = _bare(javdb.JavDBScraper, 'javdb')
    others = ''.join(item(f'ABC-123{i}') for i in range(6))
    results = f'<div class="movie-list">{others}{item(listed)}</div>'
    detail = """<div class="video-detail"><h2>ABC-123 Fixture</h2>
    <div class="panel-block"><strong>番號:</strong><span class="value">ＡＢＣ＿１２３</span></div></div>"""
    instance._get_html = Mock(side_effect=[results, detail])
    card = instance.search_via_html('ABC-123')
    assert card.title == 'Fixture' and instance._get_html.call_count == 2


@pytest.mark.parametrize('text', [
    '4.58分, 由48人評價', '4.58分, 由48人评价', '4.58点、48人が評価', '4.58 from 48 users',
])
def test_javdb_rating_and_votes(text):
    assert javdb._parse_rating_votes(text) == (4.58, 48)


@pytest.mark.parametrize('text', ['4..5分', '48人が評価', '8.7分', '2025-03-01'])
def test_javdb_never_mistakes_counts_or_dates_for_ratings(text):
    assert javdb._parse_rating_votes(text)[0] is None


@pytest.mark.parametrize('only', [False, True])
def test_javdb_api_checks_full_page_and_normalizes_both_stages(monkeypatch, only):
    from core.scrapers import javdb_api

    candidates = [dict(number=f'ABC-123{i}', id=str(i)) for i in range(6)]
    candidates.extend([dict(number='ABC-123'), dict(number='ＡＢＣ＿１２３', id='correct')])
    monkeypatch.setattr(javdb_api, 'api_search', Mock(return_value=candidates))
    detail = Mock(return_value=dict(id='correct', number='ABC_123', origin_title='Fixture'))
    monkeypatch.setattr(javdb_api, 'api_movie_detail', detail)
    card = javdb_api.fetch_video('ABC-123', title_only=only)
    assert card.title == 'Fixture' and card.title_is_original
    detail.assert_called_once_with('correct')


@pytest.mark.parametrize('detail', [
    dict(id='other', number='ABC-123', title='Other'),
    dict(id='expected', number='ABC-123', title='ABC-124 Other'),
    dict(id='expected', number='ABC-123', title='Fixture', origin_title='ABC-124 Other'),
    dict(title='Unverified'),
])
def test_javdb_api_verifies_the_requested_detail_before_artwork(monkeypatch, detail):
    from core.scrapers import javdb_api

    monkeypatch.setattr(javdb_api, 'api_search', Mock(return_value=[dict(number='ABC-123', id='expected')]))
    monkeypatch.setattr(javdb_api, 'api_movie_detail', Mock(return_value=detail))
    images = Mock()
    monkeypatch.setattr(javdb_api, '_assert_image_urls_proxyable', images)
    assert not javdb_api.fetch_video('ABC-123', title_only=True)
    assert not javdb_api.fetch_video('ABC-123')
    images.assert_not_called()


def test_metatube_rejects_unidentified_detail_after_exact_list_hit(metatube):
    metatube.get_info.side_effect = None
    metatube.get_info.return_value = dict(provider='Demo', title='Unverified')
    assert not scraper.search_jav_single_source('ABC-123', source='metatube:Demo', javbus_lang='ja')


@pytest.mark.parametrize('expected,actual,source,ok', [
    ('MCSR-042', 'MCSR-042-01', 'dmm', True),
    ('OLM-343', 'OLM-343M', 'dmm', True),
    ('OLM-343', 'OTHER-343M', 'dmm', False),
    ('ABC-123', 'ABC-124-01', 'dmm', False),
    ('ABC-123', 'abc00123', 'dmm', True),
    ('ABC-123', 'ABC-123-01', 'javbus', False),
    ('ABC-123', 'ABC-1230', 'jav321', False),
    ('123456-01', '123456_01', 'd2pass', True),
    ('123456-01', '123456-001', 'd2pass', False),
    ('FC2-1234567', 'FC2 PPV 1234567', 'fc2', True),
])
def test_release_aliases_are_provider_scoped(expected, actual, source, ok):
    from core.scrapers.utils import matches_source_number

    assert matches_source_number(expected, actual, source) is ok


@pytest.mark.parametrize('score', ['NaN', 'Infinity', '-1', '50', True])
def test_javdb_api_discards_invalid_numbers_without_losing_a_valid_title(score):
    import json
    from core.scrapers import javdb_api

    video = javdb_api.to_video(
        dict(title='Fixture', score=score, reviews_count=-1),
        'ABC-123',
    )
    assert video.title == 'Fixture'
    assert (video.rating, video.duration, video.votes) == (None, None, None)
    json.dumps(scraper.build_card(video, 'ABC-123'), allow_nan=False)


@pytest.mark.parametrize('invalid', [float('inf'), -1, 3.5, True])
def test_javdb_api_invalid_counts_do_not_abort_other_fields(invalid):
    from core.scrapers import javdb_api

    video = javdb_api.to_video(
        dict(title='Fixture', score='4.58', duration=invalid, reviews_count=invalid), 'ABC-123',
    )
    assert (video.rating, video.duration, video.votes) == (4.58, None, None)


def test_javdb_valid_rating_and_counts_survive_api_parsing():
    from core.scrapers import javdb_api

    video = javdb_api.to_video(
        dict(title='Fixture', score='4.58', duration='120', reviews_count='1234'), 'ABC-123',
    )
    assert (video.rating, video.duration, video.votes) == (4.58, 120, 1234)


@pytest.mark.parametrize('text,expected', [
    ('4.58 / 5 from 1,234 users', 4.58), ('9.8/5 by 1,234 users', None),
    ('-1分 1,234人', None), ('5.3分 1,234人', None),
])
def test_javdb_rating_uses_the_numerator_and_valid_range(text, expected):
    assert javdb._parse_rating_votes(text) == (expected, 1234)

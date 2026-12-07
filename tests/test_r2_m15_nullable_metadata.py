from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.metatube.client import pick_movie_result
from core.metatube.mapper import map_movie_info
from core.scrapers.avsox import AVSOXScraper
from core.scrapers.base import BaseScraper
from core.scrapers.d2pass import D2PassScraper
from core.scrapers.heyzo import HEYZOScraper
from core.scrapers.models import ScraperConfig


@pytest.fixture
def local_session(monkeypatch):
    session = Mock()
    monkeypatch.setattr(BaseScraper, '_new_session', lambda self: session)
    return session


@pytest.mark.parametrize('stars,genres,names,tags', [
    (None, None, [], []),
    ([None, {'starName': 'Aki'}], [None, {'genreName': 'Drama'}], ['Aki'], ['Drama']),
])
def test_avsox_nullable_detail_keeps_available_fields(local_session, stars, genres, names, tags):
    scraper = AVSOXScraper()
    movie = scraper._build_video('MV-12', 'https://source.test', {
        'movieId': '12', 'star': stars, 'genre': genres, 'studio': None, 'series': None,
        'releaseDate': None, 'posterLarge': None, 'title_ja': None,
    })
    assert movie.number == 'MV-12' and movie.date == movie.cover_url == movie.title == ''
    assert [a.name for a in movie.actresses] == names and movie.tags == tags


@pytest.mark.parametrize('responses', [
    [{'data': None}],
    [{'data': [None, {'movieFanHao': None}, {'movieFanHao': 'MV-12', 'movieId': '12'}]}, {'data': None}],
])
def test_avsox_missing_search_or_detail_is_no_match(local_session, monkeypatch, responses):
    scraper = AVSOXScraper()
    api = Mock(side_effect=responses)
    monkeypatch.setattr(scraper, '_api_post', api)
    assert scraper._lookup('MV-12', 'https://source.test') is None
    assert api.call_count == len(responses)


def test_d2pass_null_members_preserve_title_cast_and_tags(local_session):
    video = D2PassScraper()._parse_json({
        'Status': True, 'Title': 'Sample', 'Release': None,
        'ActressesList': {'1': None, '2': {'NameJa': None, 'NameEn': 'Aki'}},
        'UCNAME': [None, '720p', 'Drama'], 'SampleImages': [None, 'still.jpg'],
    }, '1pondo', '012345_123')
    assert (video.title, video.date, video.tags) == ('Sample', '', ['Drama'])
    assert [a.name for a in video.actresses] == ['Aki'] and video.sample_images == ['still.jpg']


def test_heyzo_null_rating_and_image_keep_movie(local_session):
    local_session.get.return_value = SimpleNamespace(status_code=200, content=b'''
        <script type="application/ld+json">{"@type":"Movie","name":"Sample",
        "aggregateRating":null,"image":null}</script>''')
    movie = HEYZOScraper(ScraperConfig(delay=0)).search('HEYZO-0012')
    assert (movie.title, movie.rating, movie.votes, movie.cover_url) == ('Sample', None, None, '')
    local_session.get.assert_called_once()


def test_metatube_nullable_fields_leave_sample_previews_aligned():
    info = dict.fromkeys(('title', 'maker', 'director', 'label', 'series', 'homepage', 'cover_url', 'release_date'))
    info.update(provider='Sample', number='MV-12', actors=[None, 'Aki'], genres=['Drama', None],
                preview_images=[None, 'https://images.test/a.jpg'])
    video = map_movie_info(info, base_url='https://library.test')
    assert video.title == video.maker == video.director == video.detail_url == video.cover_url == ''
    assert video.tags == ['Drama'] and [a.name for a in video.actresses] == ['Aki']
    assert video.sample_images == ['https://images.test/a.jpg']
    assert len(video.preview_sample_images) == 1 and video.preview_sample_images[0].startswith('https://library.test/')


@pytest.mark.parametrize('missing', ['provider', 'number'])
def test_metatube_missing_identifier_keeps_raw_images_without_invalid_preview(missing):
    info = {'provider': 'Sample', 'number': 'MV-12', 'cover_url': 'https://images.test/cover.jpg',
            'preview_images': ['https://images.test/still.jpg']}
    info[missing] = None
    video = map_movie_info(info, base_url='https://library.test')
    assert video.cover_url == info['cover_url'] and video.preview_cover_url == ''
    assert video.sample_images == info['preview_images'] and video.preview_sample_images == ['']


def test_metatube_picks_movie_among_null_search_entries():
    first = {'id': '1', 'homepage': None}
    preferred = {'id': '2', 'homepage': 'https://video.dmm.co.jp/sample'}
    assert pick_movie_result([None, first]) == first
    assert pick_movie_result([None, first, preferred]) == preferred

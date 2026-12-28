"""Regression coverage for metadata from sources in the December release."""
from types import SimpleNamespace
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import pytest
import requests

from core.scrapers.actress import gfriends, xcity
from core.scrapers.javlibrary import JavLibraryScraper
from core.scraper import internal_nfo_carriers
from core.enricher import _scraper_to_meta
from core.organizer import generate_nfo
from core.mobile_name_check import _number
from core.gallery_scanner import VideoScanner
from core.actress_photo import validate_photo_url


@pytest.mark.parametrize("stem,number", [
    ("ABC-123-cd1-4k", "ABC-123"),
    ("ABC-123-R1-8K", "ABC-123"),
    ("ABC-123-H265-1080p", "ABC-123"),
    ("ABC_123-R2-4K", "ABC-123"),
    ("ABC-123-CD01", "ABC-123"),
    ("ABC-123-part01-8k", "ABC-123"),
    ("ABC-123 HEVC H264-720p", "ABC-123"),
    ("hhd800.com@T28-103", "T28-103"),
    ("T28-103-H265-1080p", "T28-103"),
    ("R18-123", "R18-123"),
    ("FC2-PPV-1234567-cd1-4k", "FC2-1234567"),
    ("ABC-123", "ABC-123"),
])
def test_scanner_and_original_title_lookup_agree_on_source_id(stem, number):
    assert (_number(stem), VideoScanner().find_num_from_filename(stem+'.mkv')) == (number, number)


@pytest.mark.parametrize('review,want', [('7.9', '7.9'), ('10.0','10.0'),('4.0','4.0'), ('', None)])
def test_javlibrary_rating_round_trips_on_10_point_nfo_scale(tmp_path, review, want):
    html = f'<h3 class="post-title">ABC-123 Test</h3><div id="video_review"><span>({review})</span></div>'
    video = JavLibraryScraper()._video_from_detail_html(html, 'ABC-123', 'https://example.invalid/')
    meta = _scraper_to_meta(internal_nfo_carriers(video))
    target = tmp_path/'movie.nfo'
    assert generate_nfo('ABC-123', 'Test', rating=meta['rating'], output_path=str(target))
    assert ET.parse(target).findtext('rating') == want


def test_xcity_name_search_follows_new_public_search_contract(monkeypatch):
    def get(url, **kwargs):
        if '/idol/?' in url:
            links = '<a title="テスト" href="detail/42/">test</a>'
            results = links if kwargs.get("cookies", {}).get("xcity_js") == "1" else ''
            return SimpleNamespace(status_code=200, text=results)
        assert url.endswith('/idol/detail/42/')
        return SimpleNamespace(status_code=200, text=(
            '<section id="avidolDetails"><h1>テスト</h1>'
            '<img class="actressThumb" src="//faws.xcity.jp/sample.jpg"/></section>'))
    monkeypatch.setattr(requests, 'get', get)
    assert xcity.scrape_xcity("テスト") == {'name_ja': 'テスト','photo_url': 'https://faws.xcity.jp/sample.jpg'}


@pytest.mark.parametrize('unavailable,expected', [(False,'raw.githubusercontent.com'),(True,'cdn.jsdelivr.net')])
def test_actor_photo_primary_and_backup_only_use_permitted_hosts(monkeypatch, unavailable, expected):
    def head(url, **kwargs):
        if unavailable and urlparse(url).hostname == 'raw.githubusercontent.com':
            raise requests.Timeout()
        return SimpleNamespace(status_code=200)
    monkeypatch.setattr(requests,'head',head)
    result = gfriends._check_gfriends_url('7-S1','テスト')
    assert urlparse(result).hostname == expected
    assert validate_photo_url(result, "gfriends")

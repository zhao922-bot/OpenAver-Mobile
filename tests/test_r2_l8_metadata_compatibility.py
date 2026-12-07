from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.scrapers import jable
from core.scrapers.actress import gfriends
from core.title_language import normalize_translation_text
from core.translate_service import GeminiTranslateService


@pytest.mark.parametrize('image,expected', [('//cdn.test/p.jpg', 'https://cdn.test/p.jpg'),
                                            ('/img/p.jpg', 'https://jable.tv/img/p.jpg'),
                                            ('poster.jpg', 'https://jable.tv/videos/mv-12/poster.jpg')])
def test_jable_resolves_open_graph_cover(image, expected):
    html = f'<meta property="og:title" content="MV-12 Sample"><meta property="og:image" content="{image}">'
    movie = jable.parse_detail(html, 'MV-12', 'https://jable.tv/videos/mv-12/')
    assert movie['title'] == 'Sample' and movie['cover_url'] == expected


def test_jable_poster_without_title_is_no_match():
    html = '<div class="info-header"><h4>MV-12</h4></div><video poster="/img/poster.jpg"></video>'
    assert jable.parse_detail(html, 'MV-12', 'https://jable.tv/videos/mv-12/') is None


@pytest.mark.parametrize('first_status', [200, 404])
def test_gfriends_encodes_folder_and_name_for_each_candidate(monkeypatch, first_status):
    head = Mock(side_effect=[SimpleNamespace(status_code=first_status), SimpleNamespace(status_code=200)])
    monkeypatch.setattr(gfriends.requests, 'head', head)
    monkeypatch.setattr(gfriends, 'proxy_kwargs', lambda *_: {})
    url = gfriends._check_gfriends_url('A B', '花 #1/2?')
    directory = f'{gfriends.CDN_BASE}/A%20B/'
    name = '%E8%8A%B1%20%231%2F2%3F.jpg'
    expected = [directory + 'AI-Fix-' + name]
    if first_status != 200:
        expected.append(directory + name)
    assert [call.args[0] for call in head.call_args_list] == expected
    assert url == expected[-1]


@pytest.mark.parametrize('text,expected', [('“「書名」”', '書名'), ('「A “quote”」', 'A “quote”'),
                                          ('"Sample"', 'Sample'), ("'Sample'", 'Sample'),
                                          ('“書名」', '“書名」'), ('「書名「', '「書名「')])
def test_translation_strips_only_matched_quote_pairs(text, expected):
    assert normalize_translation_text(text) == expected


@pytest.mark.parametrize('model,expected', [(None, 'gemini-flash-lite-latest'), ('', 'gemini-flash-lite-latest'),
                                           ('  ', 'gemini-flash-lite-latest'), ('custom-model', 'custom-model')])
def test_gemini_configured_model_fallback(model, expected):
    assert GeminiTranslateService({'api_key': 'fixture', 'model': model}).model == expected

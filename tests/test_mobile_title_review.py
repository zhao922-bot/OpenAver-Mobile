"""Verified provider cards may propose titles. Only a reviewed choice writes them."""
import json
from xml.etree import ElementTree as ET

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import element_backfill as fill, mobile_title_review as review
from core.database import VideoRepository
from test_element_backfill import library, PLOT  # noqa: F401
from web.routers import scanner


@pytest.fixture
def movie(library, monkeypatch):
    original = '空を旅する' * 13 + ' 最後の物語'
    stem = ('ABC-123 ' + original).encode('utf8')[:180].decode('utf8', 'ignore')
    file, uri = library.add(name=stem, original_title=stem)
    nfo = file.with_suffix('.nfo')
    nfo.write_text(f'<movie><num>ABC-123</num><title>Stored title</title><originaltitle>{stem}</originaltitle>'
                   '<tag>local</tag><custom>keep</custom></movie>', encoding='utf8')
    extra = {'original_title': original, 'title': 'ABC-123 ' + original}

    def lookup(*args, **kw):
        return dict(library.search(*args, **kw), **extra)

    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    monkeypatch.setattr(scanner, 'get_db_path', lambda: library.db)
    monkeypatch.setattr(scanner, 'load_config', lambda: library.config)
    app = FastAPI()
    app.include_router(scanner.router)

    def check(detail=False, enabled=True, review_all=False):
        payload = dict(sources={'plot': 'jav321'}, include_details=enabled)
        if review_all:
            payload['review_all_titles'] = True
        if detail:
            payload['file_path'] = uri
        operation = 'rescrape' if detail else 'backfill'
        response = client.post(f'/api/gallery/{operation}-elements', json=payload)
        assert response.status_code == 200
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        assert events[-1]['type'] == 'done', events[-1]
        return events[-1]['summary'].get('title_candidates', [])

    with TestClient(app) as client:
        def post(item, *, confirm=True, title=False, original=False, **kwargs):
            response = client.post('/api/gallery/title-review', json=dict(
                key=item['key'], confirmed=confirm, title=title, original=original, **kwargs))
            assert response.status_code == 200
            return response.json()
        yield file, uri, nfo, original, extra, check, post


@pytest.mark.parametrize('detail', [False, True])
@pytest.mark.parametrize('title,original', [(True, False), (False, True), (True, True)])
def test_requires_one_time_review_and_saves_only_checked_fields(library, movie, detail, title, original):
    file, uri, nfo, full, extra, check, post = movie
    item, = check(detail)
    assert item['file_path'] == uri
    assert item['number'] == 'ABC-123' and item['suspect'] and item['provider']
    assert item['suggested_title'] == item['suggested_original'] == full
    assert item['title'] == 'Stored title' and item['original'] == file.stem
    assert ET.parse(nfo).findtext('originaltitle') == file.stem and file.is_file()
    before = nfo.read_bytes()
    assert not post(item, confirm=False, title=True)['success']
    assert not post(item)['success']
    assert nfo.read_bytes() == before
    result = post(item, title=title, original=original)
    assert result['success'] and not post(item, title=title, original=original)['success']
    row = library.repo.get_by_path(uri)
    tree = ET.parse(nfo)
    assert row.title == (full if title else 'Stored title')
    assert tree.findtext('originaltitle') == row.original_title == (full if original else file.stem)
    assert row.title in tree.findtext('title')
    assert [tree.findtext(key) for key in ('custom', 'plot', 'tag')] == ['keep', PLOT, 'local']
    assert file.read_bytes() == b'video'
    assert library.calls == [('ABC-123', 'jav321')]


@pytest.mark.parametrize('modified', ['new-disk-title', 'db-edit', 'video-replaced', 'moved-library'])
def test_review_refuses_stale_local_changes(library, movie, modified):
    file, uri, nfo, full, extra, check, post = movie
    item, = check()
    if modified == 'new-disk-title':
        nfo.write_bytes(nfo.read_bytes().replace(b'Stored title', b'Manual edit'))
    elif modified == 'db-edit':
        library.repo.update_titles(uri, 'My change', '', nfo.stat().st_mtime)
    elif modified == 'video-replaced':
        file.write_bytes(b'replacement video')
    else:
        library.config['gallery']['directories'] = []
    before = nfo.read_bytes()
    assert not post(item, title=True)['success'] and nfo.read_bytes() == before
    assert library.repo.get_by_path(uri).title != full


def test_title_only_card_and_no_nfo_can_be_reviewed(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    nfo.unlink()
    extra['_summary'] = ''
    item, = check(True)
    assert not nfo.exists()
    assert post(item, original=True)['success']
    assert ET.parse(nfo).findtext('originaltitle') == full


def test_unverified_translation_is_never_offered_as_an_original(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    extra.update(original_title='', title='ABC-123 Translated title')
    item, = check(True)
    assert item['suggested_title'] == 'Translated title' and not item['suggested_original']
    assert not post(item, original=True)['success']
    assert post(item, title=True)['success']
    assert library.repo.get_by_path(uri).original_title == file.stem


def test_never_offer_another_number_a_clipped_response_or_unselected_source(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    assert not check(True, False)
    extra.update(title='ABC-123 Short…', original_title='Cut...')
    assert not check(True)
    extra.update(title='XYZ-321 Wrong', original_title='XYZ-321 間違い')
    assert not check(True)
    extra.update(number='XYZ-321', title='Longer title', original_title=full)
    assert not check(True)


def test_review_db_failure_restores_nfo(library, movie, monkeypatch):
    file, uri, nfo, full, extra, check, post = movie
    item, = check()
    before = nfo.read_bytes()
    monkeypatch.setattr(VideoRepository, 'update_titles', lambda *args, **kwargs: False)
    assert not post(item, title=True)['success'] and nfo.read_bytes() == before
    assert library.repo.get_by_path(uri).title == 'Stored title'


def test_old_cutoff_can_prompt_lookup_even_with_no_other_gaps(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    extra.update(maker='Film', label='L', series='S', duration=102, director='D', date='2000-01-01')
    check()
    # A fresh process has no in-memory candidate. Revisit an old clipped row
    # even if all of its synopsis and production fields were previously filled.
    review.clear()
    item, = check()
    assert item['suggested_original'] == full and item['suspect']
    assert post(item, original=True)['success']
    assert not check()
    assert len(library.calls) == 2


def test_only_explicit_full_review_rechecks_complete_misnamed_movies(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    extra.update(maker='Film', label='L', series='S', duration=102, director='D', date='2000-01-01')
    check()
    assert library.repo.update_titles(uri, 'Wrong', '誤記', nfo.stat().st_mtime)
    review.clear()
    before = nfo.read_bytes()
    assert not check() and not check(enabled=False, review_all=True) and len(library.calls) == 1
    item, = check(review_all=True)
    assert item['suggested_title'] == full and item['original'] == '誤記'
    assert len(library.calls) == 2 and nfo.read_bytes() == before
    assert post(item, title=True)['success']
    row = library.repo.get_by_path(uri)
    assert row.title == full and row.original_title == '誤記'


def test_empty_title_results_have_cooldown_and_manual_refresh_bypasses_it(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    extra.update(title='', original_title='', maker='Film', label='L', series='S', duration=102,
                 director='D', date='2000-01-01')
    assert not check()
    assert not check()
    assert len(library.calls) == 1
    extra.update(title=full, original_title=full)
    item, = check(True)
    assert item['suggested_title'] == full and len(library.calls) == 2


def test_newer_candidate_invalidates_earlier_review(library, movie):
    file, uri, nfo, full, extra, check, post = movie
    first, = check(True)
    extra.update(title='新しい候補')
    latest, = check(True)
    assert not post(first, title=True)['success']
    assert post(latest, title=True)['success']
    assert library.repo.get_by_path(uri).title == '新しい候補'


def _rescan_pair(library, movie, title, original):
    from core.database import Video
    from core.gallery_scanner import VideoScanner
    from core.title_writeback import apply_title_writeback

    file, uri, _nfo, *_ = movie
    saved = apply_title_writeback(library.repo, library.repo.get_by_path(uri),
                                  title, original, library.config, {})
    assert saved['success']
    scanned = Video.from_video_info(VideoScanner().scan_file(str(file)))
    assert (scanned.title, scanned.original_title) == (title, original)
    library.repo.upsert(scanned)
    review.clear()


@pytest.mark.parametrize('detail,review_all', [(False, False), (False, True), (True, False)])
@pytest.mark.parametrize('translated', ['小港镇的冒险 第3集', 'Adventure in a small port town', '小さな町での冒険'])
def test_rescan_does_not_offer_to_replace_a_translation_or_custom_name(
        library, movie, translated, detail, review_all):
    file, uri, nfo, full, extra, check, _ = movie
    _rescan_pair(library, movie, translated, full)
    assert check(detail=detail, review_all=review_all) == []
    assert library.repo.get_by_path(uri).title == translated
    assert translated in ET.parse(nfo).findtext('title')


@pytest.mark.parametrize('remote', [
    {'title': 'ABC-123 港の冒険　第３話'},
    {'title': '另一个译名', 'original_title': '港の冒険 第３話'},
    {'title': '港の冒険！第3話', 'original_title': ''},
])
def test_title_review_compares_originals_across_provider_formatting(library, movie, remote):
    _, _, _, _, extra, check, _ = movie
    _rescan_pair(library, movie, '港口的冒险 第3集', '[ABC-123]港の冒険 第3話')
    extra.clear()
    extra.update(remote)
    assert not check(review_all=True)


@pytest.mark.parametrize('original', ['', '港の冒険', '港の冒険…', '別の原題です'])
def test_translation_kept_when_only_original_needs_attention(library, movie, original):
    _, uri, nfo, _, extra, check, post = movie
    translated = '港口的冒险 第3集'
    _rescan_pair(library, movie, translated, original)
    extra.update(title='ABC-123 港の冒険 第3話', original_title='港の冒険 第3話')
    item, = check(review_all=True)
    assert item['suggested_title'] == ''
    assert item['suggested_original'] == '港の冒険 第3話'
    assert not post(item, title=True)['success']
    assert post(item, original=True)['success']
    assert library.repo.get_by_path(uri).title == translated
    assert translated in ET.parse(nfo).findtext('title')
    assert not check(review_all=True)


def test_matching_original_does_not_hide_a_genuinely_clipped_display_title(library, movie):
    _, _, _, full, _, check, _ = movie
    _rescan_pair(library, movie, full[:15] + '…', full)
    item, = check(review_all=True)
    assert item['suspect'] and item['suggested_title'] == full
    assert not item['suggested_original']


def test_verified_title_can_be_reviewed_with_typed_number_and_opaque_id(movie):
    _, _, nfo, full, _, check, post = movie
    original = nfo.read_text(encoding='utf8').replace(
        '<num>ABC-123</num>', '<uniqueid type="num">ABC-123</uniqueid><id>7654321</id>')
    nfo.write_text(original, encoding='utf8')
    item, = check()
    assert post(item, original=True)['success']
    assert ET.parse(nfo).findtext('originaltitle') == full
    assert ET.parse(nfo).findtext('id') == '7654321'

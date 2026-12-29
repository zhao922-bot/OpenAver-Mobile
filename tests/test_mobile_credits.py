"""Offline regression coverage for opt-in synopsis credits and batch preflight."""
import threading
import xml.etree.ElementTree as ET

import pytest

from core import element_backfill as fill, mobile_cast
from core.database import Video, VideoRepository
from core.path_utils import to_file_uri
from test_element_backfill import PLOT, library  # noqa: F401


def direct(library, **kw):
    file = library.media / 'ABC-123 Local.mp4'
    file.write_bytes(b'video')
    uri = to_file_uri(str(file))
    library.repo.upsert(Video(path=uri, number='ABC-123', title='Local', user_tags=['Mine'], **kw))
    return file.with_suffix('.nfo'), uri


def service(library, monkeypatch, **fields):
    def lookup(*args, **kw):
        data = library.search(*args, **kw)
        data.update(actors=['Actor', 'Actor'], maker='Studio', director='Director',
                    series='Series', label='Label', date='2025-06-02', duration=101)
        data.update(fields)
        return data
    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)


def run(library, path=None, sources=None, **kwargs):
    return list(fill.backfill_events(library.db, library.config, sources or {'plot': 'jav321'},
                                     threading.Event(), file_path=path, include_details=True, **kwargs))[-1]['summary']


@pytest.mark.parametrize('detail', [True, False])
def test_direct_or_sd_movie_one_card_persists_cast_and_production_without_tags(library, monkeypatch, detail):
    nfo, uri = direct(library)
    service(library, monkeypatch)
    summary = run(library, uri if detail else None)
    assert not summary['failed_items'] and summary['details_count'] == 1
    assert sum(summary['details_filled'].values()) == 7
    row = library.repo.get_by_path(uri)
    assert (row.title, row.actresses, row.cast_source, row.maker, row.director, row.series, row.label,
            row.release_date, row.duration, row.tags, row.user_tags) == (
        'Local', ['Actor'], 'scrape:jav321', 'Studio', 'Director', 'Series', 'Label', '2025-06-02', 101, [], ['Mine'])
    root = ET.parse(nfo).getroot()
    assert root.findtext('plot') == PLOT
    assert not root.findall('genre') and not root.findall('tag')
    assert [n.text for n in root.findall('actor/name')] == ['Actor']
    assert 'Local' in root.findtext('title')
    assert [root.findtext(k) for k in ('studio', 'director', 'set/name', 'label', 'premiered', 'runtime')] == [
        'Studio', 'Director', 'Series', 'Label', '2025-06-02', '101']
    assert mobile_cast.cast(library.db, [uri])['source'] == 'scrape:jav321'
    before = nfo.read_bytes()
    assert run(library)['skipped'] == 1 and nfo.read_bytes() == before
    assert library.calls == [('ABC-123', 'jav321')]


def test_fills_holes_when_plot_exists_and_keeps_local_and_manual_edits(library, monkeypatch):
    nfo, uri = direct(library, maker='My studio', tags=['My tag'], actresses=['Initial'])
    nfo.write_text('<movie><plot>Original</plot><custom>A</custom><genre>Real</genre>'
                   '<actor><name>Initial</name></actor><director>My director</director></movie>')
    snap = mobile_cast.cast(library.db, [uri])
    mobile_cast.cast(library.db, [uri], mobile_cast.CastEdit(path=uri, revision=snap['revision'], names=[]))
    service(library, monkeypatch)
    summary = run(library)
    assert summary['details_count'] == 1 and summary['translation_count'] == 0
    row = library.repo.get_by_path(uri)
    assert (row.actresses, row.maker, row.director, row.series, row.tags) == (
        [], 'My studio', 'My director', 'Series', ['My tag'])
    tree = ET.parse(nfo)
    assert [tree.findtext(k) for k in ('plot', 'custom', 'genre', 'actor/name', 'studio', 'director')] == [
        'Original', 'A', 'Real', 'Initial', 'My studio', 'My director']
    state = mobile_cast.cast(library.db, [uri])
    assert state['custom'] and state['before'][0]['names'] == ['Initial']


def test_only_fill_credits_from_requested_synopsis_source(library, monkeypatch):
    nfo, uri = direct(library)
    service(library, monkeypatch)
    run(library, sources={'tags': 'javbus'})
    assert not library.repo.get_by_path(uri).actresses
    run(library, sources={'plot': 'jav321', 'tags': 'dmm'})
    assert library.repo.get_by_path(uri).tags == ['javbus-tag']
    assert ET.parse(nfo).findtext('genre') == 'javbus-tag'
    assert library.calls == [('ABC-123', 'javbus'), ('ABC-123', 'jav321')]


def test_credits_survive_empty_synopsis_with_partial_report(library, monkeypatch):
    nfo, uri = direct(library)
    service(library, monkeypatch, _summary='')
    summary = run(library, uri)
    assert summary['failed'] == 1 and summary['details_count'] == 1
    assert not ET.parse(nfo).findtext('plot') and library.repo.get_by_path(uri).actresses == ['Actor']
    assert not summary['fields_filled']['plot'] and not summary['translation_count']


def test_unavailable_credits_do_not_repeat_or_block_explicit_refresh(library, monkeypatch):
    nfo, uri = direct(library)
    service(library, monkeypatch, director='', actors=[], duration=None)
    assert run(library)['success'] == 1
    assert run(library)['skipped'] == 1 and len(library.calls) == 1
    service(library, monkeypatch)
    assert run(library, uri)['success'] == 1 and len(library.calls) == 2
    assert ET.parse(nfo).findtext('director') == 'Director'


def test_wrong_number_is_not_applied(library, monkeypatch):
    nfo, uri = direct(library)
    service(library, monkeypatch, number='WRONG-123')
    assert run(library)['failed'] == 1 and not nfo.exists()
    assert not library.repo.get_by_path(uri).maker


def test_db_failure_rolls_back_new_credits_and_synopsis(library, monkeypatch):
    nfo, uri = direct(library)
    nfo.write_text('<movie><title>Keep</title><genre>Personal</genre></movie>')
    before = nfo.read_bytes()
    service(library, monkeypatch)

    def fail(*args, **kwargs):
        raise OSError('db busy')
    monkeypatch.setattr(VideoRepository, 'replace_detail_element', fail)
    assert run(library)['failed'] == 1 and nfo.read_bytes() == before
    assert not library.repo.get_by_path(uri).actresses


def test_batch_reuses_loaded_rows_and_sidecars_if_finished(library, monkeypatch):
    for i in range(8):
        file, _ = library.add(name=f'TST-{100+i}', number=f'TST-{100+i}', tags=['Genre'])
        file.with_suffix('.nfo').write_text('<movie><plot>Hello</plot><genre>Genre</genre></movie>')
    reads = []
    locate = fill.locate_nfo_for_video

    def count(*args, **kw):
        reads.append(args[0].path)
        return locate(*args, **kw)
    monkeypatch.setattr(fill, 'locate_nfo_for_video', count)
    monkeypatch.setattr(VideoRepository, 'get_by_path', lambda *a: pytest.fail('unnecessary row fetch'))
    result = library.run({'plot': 'jav321', 'tags': 'javbus'})[-1]['summary']
    assert result['skipped'] == 16 and len(reads) == 8 and not library.calls


def test_two_selected_sites_overlap_and_keep_one_request_per_movie(library, monkeypatch):
    from contextvars import ContextVar

    marker = ContextVar('request_marker', default='')
    marker.set('active')
    barrier = threading.Barrier(2, timeout=2)

    def lookup(number, source, **kwargs):
        assert marker.get() == 'active'
        barrier.wait()
        return library.search(number, source, **kwargs)

    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    for i in range(2):
        library.add(name=f'TST-{i+100}', number=f'TST-{i+100}')
    result = run(library, sources={'plot': 'jav321', 'tags': 'javbus'})
    assert result['success'] == 4 and len(library.calls) == len(set(library.calls)) == 4


def test_parallel_request_cancel_prevents_every_write(library, monkeypatch):
    cancel = threading.Event()
    gate = threading.Barrier(2, timeout=2)
    for i in range(2):
        library.add(name=f'TST-{100+i}', number=f'TST-{100+i}')

    def lookup(number, source, **kwargs):
        gate.wait()
        cancel.set()
        return library.search(number, source, **kwargs)

    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    result = list(fill.backfill_events(library.db, library.config, {'plot': 'jav321', 'tags': 'javbus'},
                                       cancel, include_details=True))[-1]
    assert result['cancelled'] and not result['summary']['success']
    assert not list(library.media.glob('*.nfo')) and len(library.calls) <= 2


@pytest.mark.parametrize('credits', [False, True])
def test_quick_refetch_creates_nfo_for_new_movie_and_honors_toggle(library, monkeypatch, credits):
    from web.routers import showcase_plot

    nfo, uri = direct(library)
    monkeypatch.setattr(showcase_plot, 'get_db_path', lambda: library.db)
    monkeypatch.setattr(showcase_plot, 'load_config', lambda: library.config)
    monkeypatch.setattr(showcase_plot, 'get_javbus_lang', lambda: 'ja')

    def lookup(number, **kwargs):
        assert kwargs['source'] == 'auto'
        return dict(library.search(number, 'jav321'), actors=['New actor'], label='New label')

    monkeypatch.setattr(showcase_plot, 'search_jav', lookup)
    result = showcase_plot.refetch_video_plot(
        showcase_plot.PlotRefetchRequest(file_path=uri, source='auto', include_details=credits))
    assert result['success'] and result['plot'] == PLOT
    row = library.repo.get_by_path(uri)
    assert row.actresses == (['New actor'] if credits else [])
    assert row.label == ('New label' if credits else '')
    assert row.tags == [] and not ET.parse(nfo).findall('genre')
    assert len(library.calls) == 1


def test_real_index_keeps_long_title_and_number_on_custom_short_disk_name(library, monkeypatch):
    from core import database, mobile_download

    monkeypatch.setattr(database, 'get_db_path', lambda: library.db)
    monkeypatch.setattr(mobile_download, 'load_config', lambda: library.config)
    path = library.media / '短い名前.mp4'
    path.write_bytes(b'video')
    title = 'TST-278 ' + '長い題名' * 130 + ' 完結'
    uri = mobile_download._index(path, mobile_download._download_meta({'title': title}))
    row = library.repo.get_by_path(uri)
    assert row.title == title and row.number == 'TST-278'
    assert not row.actresses and not row.tags
    assert not path.with_suffix('.nfo').exists()


@pytest.mark.parametrize('manual_first', [True, False])
@pytest.mark.parametrize('detail', [True, False])
@pytest.mark.parametrize('field', ['plot', 'tags'])
def test_plain_title_edit_and_metadata_do_not_invent_an_original(
    library, monkeypatch, manual_first, detail, field,
):
    from core.gallery_scanner import VideoScanner
    from web.routers import showcase

    nfo, uri = direct(library)
    service(library, monkeypatch, title='Candidate', original_title='新しい候補')

    def edit_title():
        row = library.repo.get_by_path(uri)
        assert not row.original_title
        # A normal editor sends both fields, including a deliberately empty original.
        body = showcase.TitleWritebackRequest(file_path=uri, title='Restored title', original_title='')
        assert showcase._apply_title_writeback(library.repo, row, body, library.config, {})['success']

    if manual_first:
        edit_title()
    result = run(library, uri if detail else None, {field: 'jav321'})
    assert not result['failed']
    if not manual_first:
        edit_title()
    row = library.repo.get_by_path(uri)
    assert row.title == 'Restored title' and not row.original_title
    assert not ET.parse(nfo).findtext('originaltitle')
    scanned = VideoScanner().scan_file(str(nfo.with_suffix('.mp4')))
    assert scanned.title == 'Restored title' and not scanned.originaltitle

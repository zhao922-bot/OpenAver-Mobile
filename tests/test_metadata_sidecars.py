"""Exercise the real per-field commits using only temporary media and SQLite."""
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from core import element_backfill as fill
from core.database import VideoRepository
from core.nfo_locator import locate_nfo_for_video
from test_element_backfill import library, PLOT  # noqa: F401


def _fill(lib, fields, uri=None, *, credits=False):
    events = list(fill.backfill_events(
        lib.db, lib.config, fields, threading.Event(), file_path=uri, include_details=credits))
    return events[-1]['summary']


def _parts(lib, *, tags=None):
    items = [lib.add(name=f'ABC-123-CD{i}', tags=tags or []) for i in (1, 2)]
    return items, lib.media / 'ABC-123.nfo'


def _resolved(lib, uri):
    row = lib.repo.get_by_path(uri)
    path, error = locate_nfo_for_video(row, lib.config, {}, allow_shared_parts=True, repo=lib.repo)
    assert not error
    return Path(path)


@pytest.mark.parametrize('fields', [{'plot': 'jav321'}, {'tags': 'javbus'}, {'plot': 'jav321', 'tags': 'javbus'}])
def test_batch_does_not_shadow_a_complete_multipart_nfo(library, fields):
    parts, shared = _parts(library, tags=['Original'])
    original = (b'<movie><num>ABC-123</num><genre>Original</genre>'
                b'<plot>Translation</plot><originalplot>Source</originalplot><custom>X</custom></movie>')
    shared.write_bytes(original)
    summary = _fill(library, fields)
    assert not library.calls and summary['skipped'] == len(fields)
    assert [_resolved(library, uri) for _, uri in parts] == [shared, shared]
    assert shared.read_bytes() == original
    assert list(library.media.glob('*.nfo')) == [shared]


@pytest.mark.parametrize('credits', [False, True])
def test_batch_fills_shared_file_once_and_indexes_both_parts(library, credits):
    parts, shared = _parts(library)
    shared.write_bytes(b'<movie><num>ABC-123</num><title>Mine</title><custom>X</custom></movie>')
    fields = dict(plot='jav321', tags='jav321')
    result = _fill(library, fields, credits=credits)
    assert result['success'] == 2 and result['translation_count'] == 1
    assert library.calls == [('ABC-123', 'jav321')]
    assert list(library.media.glob('*.nfo')) == [shared]
    root = ET.parse(shared)
    assert [root.findtext(k) for k in ('title', 'custom', 'genre', 'plot')] == ['Mine', 'X', 'jav321-tag', PLOT]
    for _, uri in parts:
        row = library.repo.get_by_path(uri)
        assert _resolved(library, uri) == shared
        assert row.tags == ['jav321-tag']
        assert row.nfo_mtime == pytest.approx(shared.stat().st_mtime, abs=0.01, rel=0)


@pytest.mark.parametrize('field,credits', [('tags', False), ('plot', False), ('plot', True)])
def test_detail_replaces_only_selected_part_keeps_other_shared_fields(library, field, credits):
    parts, shared = _parts(library, tags=['Local'])
    original = (b'<movie><num>ABC-123</num><genre>Local</genre><plot>Translated</plot>'
                b'<originalplot>Original</originalplot><custom>Keep</custom></movie>')
    shared.write_bytes(original)
    (_, first), (second, uri) = parts
    result = _fill(library, {field: 'jav321'}, uri, credits=credits)
    assert result['success'] == 1 and not result['failed']
    assert _resolved(library, first) == shared and shared.read_bytes() == original
    assert library.repo.get_by_path(first).tags == ['Local']
    assert _resolved(library, uri) == second.with_suffix('.nfo')
    root = ET.parse(second.with_suffix('.nfo'))
    assert root.findtext('custom') == 'Keep'
    assert root.findtext('plot') == (PLOT if field == 'plot' else 'Translated')
    assert root.findtext('originalplot') == (PLOT if field == 'plot' else 'Original')
    assert root.findtext('genre') == ('jav321-tag' if field == 'tags' else 'Local')


def test_detail_shared_nfo_survives_failed_commit(library, monkeypatch):
    parts, shared = _parts(library)
    original = b'<movie><num>ABC-123</num><custom>Keep</custom></movie>'
    shared.write_bytes(original)
    second, uri = parts[1]

    def fail(*args, **kwargs):
        raise OSError('transaction failed')

    monkeypatch.setattr(VideoRepository, 'replace_detail_element', fail)
    assert _fill(library, {'tags': 'jav321'}, uri)['failed'] == 1
    assert not second.with_suffix('.nfo').exists()
    assert all(_resolved(library, path) == shared for _, path in parts)
    assert shared.read_bytes() == original


@pytest.mark.parametrize('single', [True, False])
@pytest.mark.parametrize('mismatch', ['source', 'renumbered', 'replaced'])
def test_stale_or_unrelated_metadata_never_reaches_disk_or_index(library, monkeypatch, single, mismatch):
    file, uri = library.add()

    def lookup(number, source, **kwargs):
        card = library.search(number, source)
        if mismatch == 'source':
            card['number'] = 'ABC-124'
        else:
            with library.repo._get_connection() as con:
                what = "number='ABC-124'" if mismatch == 'renumbered' else 'id=id+1'
                con.execute(f'UPDATE videos SET {what} WHERE path=?', (uri,))
        return card

    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    fields = dict.fromkeys(('plot', 'tags', 'cover', 'samples'), 'jav321')
    result = _fill(library, fields, uri if single else None)
    assert not result['success'] and result['failed'] == len(fields)
    assert not library.downloads and not library.repo.get_by_path(uri).tags
    assert list(library.media.iterdir()) == [file]


@pytest.mark.parametrize('single', [True, False])
@pytest.mark.parametrize('ext', ['.nfo', '.nfo.xml', '.nfo (1).xml'])
def test_conflicting_sidecar_not_migrated_or_overwritten(library, ext, single):
    file, uri = library.add()
    nfo = file.with_suffix(ext)
    original = b'<movie><num>ABC-124</num><custom>Keep</custom></movie>'
    nfo.write_bytes(original)
    result = _fill(library, dict(plot='jav321', tags='jav321'), uri if single else None)
    assert result['failed'] == 2 and not result['success']
    assert nfo.read_bytes() == original and not library.repo.get_by_path(uri).tags
    assert set(library.media.iterdir()) == {file, nfo}


def test_explicit_number_wins_over_an_opaque_provider_id(library):
    file, uri = library.add()
    nfo = file.with_suffix('.nfo')
    nfo.write_bytes(b'<movie><uniqueid type="num">ABC-123</uniqueid><id>1234567</id><genre>Local</genre></movie>')
    result = _fill(library, {'plot': 'jav321'}, uri, credits=True)
    assert not result['failed'] and result['success'] == 1
    root = ET.parse(nfo)
    assert [root.findtext(k) for k in ('genre', 'id', 'plot')] == ['Local', '1234567', PLOT]


@pytest.mark.parametrize('single', [False, True])
def test_private_legacy_part_with_a_conflict_cannot_overwrite_a_shared_file(library, single):
    parts, shared = _parts(library, tags=['Local'])
    shared.write_bytes(b'<movie><num>ABC-123</num><genre>Local</genre></movie>')
    initial = shared.read_bytes()
    second, uri = parts[1]
    legacy = second.with_suffix('.nfo.xml')
    legacy.write_bytes(b'<movie><num>ABC-999</num><custom>Other</custom></movie>')
    before = legacy.read_bytes()
    result = _fill(library, dict(tags='jav321'), uri if single else None)
    assert result['failed'] == 1
    assert legacy.read_bytes() == before and shared.read_bytes() == initial
    assert not second.with_suffix('.nfo').exists()
    assert library.repo.get_by_path(uri).tags == ['Local']


def test_recheck_disk_number_inside_credit_write(library, monkeypatch):
    file, uri = library.add()
    nfo = file.with_suffix('.nfo')
    original = b'<movie><num>ABC-124</num><title>Other</title></movie>'
    read = fill._Movie._read_text

    def changed(movie, path):
        nfo.write_bytes(original)
        return read(movie, path)

    monkeypatch.setattr(fill._Movie, '_read_text', changed)
    result = _fill(library, {'plot': 'jav321'}, uri, credits=True)
    assert result['failed'] == 1
    assert nfo.read_bytes() == original


def test_complete_folder_is_listed_only_once_during_preflight(library, monkeypatch):
    from core import nfo_locator

    for i in range(10):
        number = f'ABC-{i + 100}'
        file, _ = library.add(name=number, number=number, tags=['Local'])
        file.with_suffix('.nfo').write_bytes(b'<movie><genre>Local</genre><plot>Already here</plot></movie>')
    listed = []
    original = nfo_locator._list_nfos

    def track(folder):
        listed.append(folder)
        return original(folder)

    monkeypatch.setattr(nfo_locator, '_list_nfos', track)
    result = _fill(library, {'tags': 'jav321', 'plot': 'jav321'})
    assert result['skipped'] == 20 and not library.calls
    assert listed == [library.media.resolve()]


def test_preflight_snapshot_does_not_authorize_a_later_write(library, monkeypatch):
    files = {}
    for number in ('ABC-100', 'ABC-101'):
        file, _ = library.add(name=number, number=number)
        files[number] = file.with_suffix('.NFO')
    original = b'<movie><num>ABC-999</num><custom>Do not overwrite</custom></movie>'

    def changed(number, source, **kwargs):
        for target in files.values():
            target.write_bytes(original)
        return library.search(number, source)

    monkeypatch.setattr(fill, 'search_jav_single_source', changed)
    result = _fill(library, {'tags': 'jav321'})
    assert not result['success'] and result['failed'] == 2
    assert all(nfo.read_bytes() == original for nfo in files.values())
    assert len([p for p in library.media.iterdir() if p.suffix.lower() == '.nfo']) == 2


@pytest.mark.parametrize('single', [False, True])
@pytest.mark.parametrize('field', ['cover', 'samples'])
def test_change_during_artwork_request_does_not_attach_another_movies_images(library, monkeypatch, single, field):
    from core import image_host_policy, organizer
    from test_element_backfill import JPEG

    file, uri = library.add()
    fetched = []

    def delayed(url, **kwargs):
        fetched.append(url)
        with library.repo._get_connection() as con:
            con.execute("UPDATE videos SET number = 'ABC-124' WHERE path = ?", (uri,))
        return JPEG + bytes(1024), 'image/jpeg', url

    monkeypatch.setattr(image_host_policy, 'fetch_safe_image', delayed)
    monkeypatch.setattr(fill.enricher, 'download_image', organizer.download_image)
    result = _fill(library, {field: 'jav321'}, uri if single else None)
    assert len(fetched) == 1
    assert not result['success'] and result['failed'] == 1
    row = library.repo.get_by_path(uri)
    assert row.number == 'ABC-124' and not row.cover_path and not row.sample_images
    assert [p for p in library.media.rglob('*') if p.is_file()] == [file]


@pytest.mark.parametrize('field', ['plot', 'tags', 'cover', 'samples'])
def test_changed_row_at_database_commit_rolls_back_published_files(library, monkeypatch, field):
    file, path = library.add()
    original = VideoRepository.replace_detail_element
    seen = []

    def swap(repo, *args, **kwargs):
        with repo._get_connection() as con:
            con.execute("UPDATE videos SET number = 'ABC-124' WHERE path = ?", (path,))
        seen.append(field)
        return original(repo, *args, **kwargs)

    monkeypatch.setattr(VideoRepository, 'replace_detail_element', swap)
    result = _fill(library, {field: 'jav321'}, path, credits=True)
    assert seen == [field] and result['failed'] == 1
    row = library.repo.get_by_path(path)
    assert row.number == 'ABC-124' and not row.cover_path and not row.sample_images and not row.tags
    assert list(library.media.iterdir()) == [file]


@pytest.mark.parametrize('field,credits', [('tags', False), ('plot', False), ('plot', True)])
def test_shared_target_rechecks_other_part_after_lookup(library, monkeypatch, field, credits):
    parts, shared = _parts(library)
    original = b'<movie><num>ABC-123</num><custom>Keep</custom></movie>'
    shared.write_bytes(original)
    second = parts[1][1]

    def lookup(number, source, **kwargs):
        with library.repo._get_connection() as con:
            con.execute("UPDATE videos SET number='ABC-124' WHERE path=?", (second,))
        return library.search(number, source)

    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    result = _fill(library, {field: 'jav321'}, credits=credits)
    assert result['failed'] == 1
    assert shared.read_bytes() == original
    assert list(library.media.glob('*.nfo')) == [shared]
    assert all(not library.repo.get_by_path(uri).tags for _, uri in parts)

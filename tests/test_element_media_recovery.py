"""Offline regression tests for element recovery, publication and retry."""
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core import element_backfill as fill, element_rescrape as replace
from core.cf_transport import CfTransportUnavailable
from core.database import VideoRepository
from core.path_utils import to_file_uri, uri_to_local_fs_path
from test_element_backfill import JPEG, detail, library  # noqa: F401


@pytest.fixture
def activity(monkeypatch):
    details, images = [], []
    monkeypatch.setattr(fill, 'record_detail', details.append)
    monkeypatch.setattr(fill, 'record_image', images.append)
    return details, images


def test_failed_source_still_repairs_local_fields_and_skips_filled(library, monkeypatch, activity):
    _, first = library.add(directory=library.media / 'a')
    file, second = library.add(name='DEF-456', number='DEF-456', directory=library.media / 'b')
    file.with_suffix('.nfo').write_text('<movie><genre>Restored</genre><plot>Kept</plot></movie>')
    cover = file.with_suffix('.jpg')
    cover.write_bytes(JPEG)
    rows = [library.repo.get_by_path(uri) for uri in (first, second)]
    monkeypatch.setattr(VideoRepository, 'get_all', lambda self: rows)

    def unavailable(number, **kwargs):
        library.calls.append(number)
        raise CfTransportUnavailable('fixture')

    monkeypatch.setattr(fill, 'search_jav_single_source', unavailable)
    summary = library.run(dict(tags='jable', cover='jable', plot='jable'))[-1]['summary']
    assert (summary['failed'], summary['success'], summary['skipped']) == (3, 2, 1)
    assert {item['file_path'] for item in summary['failed_items']} == {first}
    row = library.repo.get_by_path(second)
    assert row.tags == ['Restored'] and row.cover_path == to_file_uri(str(cover))
    assert library.calls == ['ABC-123'] and activity == ([], [])


@pytest.mark.parametrize('indexed', [False, True])
def test_zero_byte_media_are_repaired_even_when_indexed(library, indexed, activity):
    file, uri = library.add()
    cover = file.with_suffix('.jpg')
    sample = library.media / 'extrafanart' / 'fanart1.jpg'
    sample.parent.mkdir()
    cover.touch()
    sample.touch()
    if indexed:
        library.repo.update_cover_path_preserve_focal(uri, to_file_uri(str(cover)), '')
        library.repo.update_sample_images(uri, [to_file_uri(str(sample))])
    sources = dict(cover='fc2', samples='fc2')
    assert library.run(sources)[-1]['summary']['success'] == 2
    assert cover.read_bytes() == sample.read_bytes() == JPEG
    row = library.repo.get_by_path(uri)
    assert row.cover_path == to_file_uri(str(cover)) and row.sample_images == [to_file_uri(str(sample))]
    assert library.run(sources)[-1]['summary']['skipped'] == 2
    assert activity == (['fc2'], ['fc2', 'fc2'])
    sample.write_bytes(b'')
    assert library.run(sources)[-1]['summary']['success'] == 1
    assert sample.read_bytes() == JPEG and activity == (['fc2'] * 2, ['fc2'] * 3)


@pytest.mark.parametrize('readonly', [False, True])
def test_partial_retry_preserves_slots_even_if_source_reorders(library, monkeypatch, activity, tmp_path, readonly):
    if readonly:
        output = tmp_path / 'managed'
        output.mkdir()
        library.config['gallery']['directories'] = [dict(path=str(library.media), readonly=True, output_path=str(output))]
        library.config['scraper'] = {'external_manager': 'jellyfin'}
    _, uri = library.add()
    a, b = 'https://fixture/a', 'https://fixture/b'
    urls = [a, a, b]
    fail = {b}

    def search(*args, **kwargs):
        return dict(library.search(*args, **kwargs), sample_images=list(urls))

    def download(url, dest, **kwargs):
        library.downloads.append(url)
        if url in fail:
            return False
        Path(dest).write_bytes(JPEG + url.encode())
        return True

    monkeypatch.setattr(fill, 'search_jav_single_source', search)
    monkeypatch.setattr(fill.enricher, 'download_image', download)
    selected = {'samples': 'fc2'}
    assert library.run(selected)[-2]['partial']
    first, = library.repo.get_by_path(uri).sample_images
    folder = Path(uri_to_local_fs_path(first, {})).parent
    assert folder.is_relative_to(output if readonly else library.media)
    # A failed retry with zero new files must not claim progress or skip.
    retry = library.run(selected)[-1]['summary']
    assert retry['failed'] == 1 and retry['fields_filled']['samples'] == 0
    assert activity == (['fc2', 'fc2'], ['fc2'])
    urls[:] = [a]
    truncated = library.run(selected)[-1]['summary']
    assert truncated['failed'] == 1 and truncated['fields_filled']['samples'] == 0
    fail.clear()
    urls[:] = [b, a]
    assert library.run(selected)[-1]['summary']['success'] == 1
    assert library.run(selected)[-1]['summary']['skipped'] == 1
    assert library.downloads == [a, b, b, b]
    assert activity == (['fc2'] * 4, ['fc2'] * 2)
    assert [p.read_bytes() for p in sorted(folder.iterdir())] == [JPEG + url.encode() for url in (a, b)]
    assert library.repo.get_by_path(uri).sample_images == [to_file_uri(str(p)) for p in sorted(folder.iterdir())]


def test_existing_partial_gallery_keeps_user_files_and_repairs_holes(library, monkeypatch):
    _, uri = library.add()
    folder = library.media / 'extrafanart'
    folder.mkdir()
    one, three, extra, custom = folder / 'fanart1.jpg', folder / 'Fanart3.png', folder / 'my.png', library.media / 'mine.jpg'
    for path in (one, three, extra, custom):
        path.write_bytes(JPEG + path.name.encode())
    library.repo.update_sample_images(uri, ['extrafanart/fanart1.jpg', to_file_uri(str(one)), 'mine.jpg'])
    urls = ['https://fixture/' + str(i) for i in range(1, 5)]
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert library.downloads == [urls[1], urls[3]]
    for path in (one, three, extra, custom):
        assert path.read_bytes() == JPEG + path.name.encode()
    samples = library.repo.get_by_path(uri).sample_images
    assert len(samples) == 6 and set(samples) == {'mine.jpg', *(to_file_uri(str(p)) for p in folder.iterdir())}
    three.unlink()
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert library.downloads == [urls[1], urls[3], urls[2]]


@pytest.mark.parametrize('rescrape', [False, True])
def test_preview_pairs_after_empty_and_duplicate_urls(library, monkeypatch, activity, rescrape):
    _, uri = library.add()
    a, b, c = ['https://fixture/' + name for name in 'abc']
    source = 'metatube:fixture'
    card = {'source': source, 'sample_images': [a, '', a, b, c],
            'preview_sample_images': [a + '-preview', '', a + '-duplicate', b + '-preview']}
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *args, **kwargs: card)

    def download(url, dest, **kwargs):
        library.downloads.append((url, kwargs.get('fallback_url'), Path(dest).name))
        Path(dest).write_bytes(JPEG)
        return True

    monkeypatch.setattr(fill.enricher, 'download_image', download)
    selected = {'samples': source}
    events = detail(library, uri, selected) if rescrape else library.run(selected)
    assert events[-1]['summary']['success'] == 1
    assert library.downloads == [(a, a + '-preview', 'fanart1.jpg'), (b, b + '-preview', 'fanart2.jpg'),
                                 (c, None, 'fanart3.jpg')]
    assert activity == ([source], [source])


@pytest.mark.parametrize('sidecar', [True, False])
def test_detail_tags_include_derived_subtitle_once(library, sidecar):
    file, uri = library.add(name='ABC-123' if sidecar else 'ABC-123-C', tags=['Old', '中文字幕'])
    if sidecar:
        file.with_suffix('.zh.srt').touch()
    nfo = file.with_suffix('.nfo')
    nfo.write_text('<movie><genre>Old</genre><user_tag>Private</user_tag></movie>')
    assert detail(library, uri, {'tags': 'dmm'})[-1]['summary']['success'] == 1
    row = library.repo.get_by_path(uri)
    assert row.tags == ['dmm-tag', '中文字幕'] and row.user_tags == ['Personal']
    root = ET.parse(nfo).getroot()
    assert [tag.text for tag in root.findall('genre')] == row.tags
    assert root.findtext('user_tag') == 'Private'


def test_staged_download_rollback_only_uses_empty_directory_fallback(library, monkeypatch, activity):
    _, uri = library.add()
    folder = library.media / 'extrafanart'
    removed = []
    original = Path.rmdir

    def deny_direct(path):
        if path == folder:
            raise PermissionError('mock removable storage')
        return original(path)

    def fail(*args):
        raise OSError('mock DB rollback')

    monkeypatch.setattr(Path, 'rmdir', deny_direct)
    monkeypatch.setattr(VideoRepository, 'replace_detail_element', fail)
    monkeypatch.setattr(replace.android_storage, 'delete', lambda path: pytest.fail('generic delete'))
    monkeypatch.setattr(replace.android_storage, 'delete_empty_directory', removed.append)
    assert detail(library, uri, {'samples': 'fc2'})[-1]['summary']['failed'] == 1
    assert removed == [str(folder)] and not list(folder.iterdir())
    assert activity == (['fc2'], [])


def test_failed_or_wrong_source_never_records_image(library, monkeypatch, activity):
    library.add()
    monkeypatch.setattr(fill.enricher, 'download_image', lambda *args, **kwargs: False)
    assert library.run(dict(cover='fc2', samples='fc2'))[-1]['summary']['failed'] == 2
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *args, **kwargs: {'source': 'wrong'})
    assert library.run({'tags': 'dmm'})[-1]['summary']['failed'] == 1
    assert activity == (['fc2'], [])


@pytest.mark.parametrize('failure', ['cancel', 'storage'])
def test_interrupted_gallery_indexes_completed_writes_and_retries_missing(library, monkeypatch, activity, failure):
    _, uri = library.add()
    cancel = threading.Event()
    urls = ['https://fixture/a', 'https://fixture/b']
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})

    def download(url, dest, **kwargs):
        library.downloads.append(url)
        if url == urls[1] and failure == 'storage':
            raise fill.AndroidStoragePermissionError('fixture')
        Path(dest).write_bytes(JPEG)
        if failure == 'cancel':
            cancel.set()
        return True

    with monkeypatch.context() as patch:
        patch.setattr(fill.enricher, 'download_image', download)
        events = library.run({'samples': 'fc2'}, cancel)
    assert events[-1]['cancelled'] == (failure == 'cancel')
    assert events[-1]['summary']['fields_filled']['samples'] == 1
    assert events[-1]['summary']['failed'] == int(failure == 'storage')
    assert activity == (['fc2'], ['fc2'])
    assert len(library.repo.get_by_path(uri).sample_images) == 1
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert len(library.repo.get_by_path(uri).sample_images) == 2
    assert library.downloads.count(urls[0]) == 1 and library.downloads[-1] == urls[1]


def test_batch_failed_index_retries_locally_without_stamping_online_success(library, monkeypatch, activity):
    _, uri = library.add()
    with monkeypatch.context() as patch:
        patch.setattr(VideoRepository, 'update_sample_images', lambda *args: False)
        assert library.run({'samples': 'fc2'})[-1]['summary']['failed'] == 1
    assert library.repo.get_by_path(uri).sample_images == []
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert activity == (['fc2'], [])
    assert len(library.downloads) == len(library.repo.get_by_path(uri).sample_images) == 1


def test_multipart_retries_failed_slot_only_once_per_group(library, monkeypatch, activity):
    uris = [library.add(name=f'ABC-123-cd{i}')[1] for i in (1, 2)]
    urls = ['https://fixture/a', 'https://fixture/b']
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})

    def download(url, dest, **kwargs):
        library.downloads.append(url)
        if url == urls[0]:
            return False
        Path(dest).write_bytes(JPEG)
        return True

    with monkeypatch.context() as patch:
        patch.setattr(fill.enricher, 'download_image', download)
        assert library.run({'samples': 'fc2'})[-2]['partial']
    assert library.downloads == urls
    assert all(len(library.repo.get_by_path(uri).sample_images) == 1 for uri in uris)
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert all(len(library.repo.get_by_path(uri).sample_images) == 2 for uri in uris)
    assert library.downloads == urls + [urls[0]] and activity == (['fc2'] * 2, ['fc2'] * 2)


@pytest.mark.parametrize('rescrape', [False, True])
def test_tag_writes_keep_first_spelling_in_index_and_nfo(library, monkeypatch, rescrape):
    file, uri = library.add()
    card = {'source': 'dmm', 'tags': ['One', ' TWO ', 'one', 'two']}
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *args, **kwargs: card)
    selected = {'tags': 'dmm'}
    events = detail(library, uri, selected) if rescrape else library.run(selected)
    assert events[-1]['summary']['success'] == 1
    root = ET.parse(file.with_suffix('.nfo')).getroot()
    assert library.repo.get_by_path(uri).tags == ['One', 'TWO']
    for name in ('tag', 'genre'):
        assert [node.text for node in root.findall(name)] == ['One', 'TWO']


def test_unmanaged_samples_are_restored_locally(library, activity):
    _, uri = library.add()
    folder = library.media / 'extrafanart'
    folder.mkdir()
    custom = folder / 'still.png'
    custom.write_bytes(JPEG)
    assert library.run({'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert library.run({'samples': 'fc2'})[-1]['summary']['skipped'] == 1
    assert library.repo.get_by_path(uri).sample_images == [to_file_uri(str(custom))]
    assert library.calls == library.downloads == [] and activity == ([], [])


def test_missing_sidecar_uses_selected_tags_instead_of_cached_tags(library, activity, monkeypatch):
    file, uri = library.add(tags=['One', 'one', 'Two'])
    def selected(number, source, **kwargs):
        return {'source': source, 'tags': ['New', 'new', 'Tag']}

    monkeypatch.setattr(fill, 'search_jav_single_source', selected)
    assert library.run({'tags': 'dmm'})[-1]['summary']['success'] == 1
    root = ET.parse(file.with_suffix('.nfo')).getroot()
    assert library.repo.get_by_path(uri).tags == [node.text for node in root.findall('genre')] == ['New', 'Tag']
    assert activity == (['dmm'], [])


def test_short_source_cannot_hide_missing_legacy_index_entry(library, monkeypatch):
    folder = library.media / 'extrafanart'
    folder.mkdir()
    first = folder / 'fanart1.jpg'
    first.write_bytes(JPEG)
    missing = folder / 'fanart2.jpg'
    _, uri = library.add(sample_images=[to_file_uri(str(first)), to_file_uri(str(missing))])
    urls = ['https://fixture/first']
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})
    selected = {'samples': 'fc2'}
    assert library.run(selected)[-1]['summary']['failed'] == 1
    assert library.downloads == []
    urls.append('https://fixture/second')
    assert library.run(selected)[-1]['summary']['success'] == 1
    assert library.downloads == urls[1:] and missing.read_bytes() == JPEG
    assert len(library.repo.get_by_path(uri).sample_images) == 2


@pytest.mark.parametrize('changed', [True, False])
def test_partial_retry_with_changed_or_resigned_sample(library, monkeypatch, changed):
    _, uri = library.add()
    base = 'https://fixture/image?id='
    a, b, c = (base + name for name in 'abc')
    urls = [a + '&token=old', b]
    selected = {'samples': 'fc2'}
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})

    def download(url, dest, **kwargs):
        library.downloads.append(url)
        if url == b and library.downloads.count(b) == 1:
            return False
        Path(dest).write_bytes(JPEG + url.encode())
        return True

    monkeypatch.setattr(fill.enricher, 'download_image', download)
    assert library.run(selected)[-2]['partial']
    urls[:] = [c if changed else a + '&token=new', b]
    assert library.run(selected)[-1]['summary']['success'] == 1
    assert library.run(selected)[-1]['summary']['skipped'] == 1
    expected = [a + '&token=old', b] + ([c] if changed else [])
    assert library.downloads == [expected[0], b] + expected[1:]
    paths = [Path(uri_to_local_fs_path(p, {})) for p in library.repo.get_by_path(uri).sample_images]
    assert [p.read_bytes() for p in paths] == [JPEG + url.encode() for url in expected]
    # Losing A later still retrieves A in slot one, even after seeing C instead.
    paths[0].unlink()
    urls[:] = [b, a + '&token=latest']
    assert library.run(selected)[-1]['summary']['success'] == 1
    assert paths[0].read_bytes() == JPEG + urls[1].encode()


def test_legacy_missing_tail_survives_reindex_of_first_download(library, monkeypatch):
    folder = library.media / 'extrafanart'
    indexed = [to_file_uri(str(folder / f'fanart{i}.jpg')) for i in (1, 2)]
    _, uri = library.add(sample_images=indexed)
    urls = ['https://fixture/a']
    monkeypatch.setattr(fill, 'search_jav_single_source', lambda *a, **kw: {'source': 'fc2', 'sample_images': urls})
    selected = {'samples': 'fc2'}
    assert library.run(selected)[-2]['partial']
    assert library.repo.get_by_path(uri).sample_images == indexed[:1]
    assert library.run(selected)[-1]['summary']['failed'] == 1
    urls.append('https://fixture/b')
    assert library.run(selected)[-1]['summary']['success'] == 1
    assert library.downloads == urls and library.repo.get_by_path(uri).sample_images == indexed


def test_samples_only_existing_file_and_failed_download_syncs_but_fails(library, monkeypatch):
    _, uri = library.add()
    folder = library.media / 'extrafanart'
    folder.mkdir()
    first = folder / 'fanart1.jpg'
    first.write_bytes(JPEG)
    card = {'source': 'fc2', 'sample_images': ['https://fixture/a', 'https://fixture/b']}
    monkeypatch.setattr(fill.enricher, 'search_jav', lambda *args, **kwargs: card)
    monkeypatch.setattr(fill.enricher, 'VideoRepository', lambda: library.repo)
    monkeypatch.setattr(fill.enricher, 'download_image', lambda *args, **kwargs: False)
    result, diag = fill.enricher.fetch_samples_only_detailed(uri, 'ABC-123')
    assert not result.success and diag['error_code'] == 'sample_download_failed'
    assert diag['downloaded'] == 0 and diag['skipped_existing'] == diag['download_failed'] == 1
    assert library.repo.get_by_path(uri).sample_images == [to_file_uri(str(first))]


def test_case_alias_is_not_deleted_after_gallery_replacement(library, monkeypatch):
    _, uri = library.add()
    folder = library.media / 'extrafanart'
    folder.mkdir()
    alias = folder / 'Fanart1.JPG'
    target = folder / 'fanart1.jpg'
    alias.write_bytes(JPEG + b'old')
    if not target.exists():
        target.hardlink_to(alias)  # simulate case-insensitive identity on Linux
    monkeypatch.setattr(fill.VideoScanner, '_iter_extrafanart_images', staticmethod(lambda folder: [alias]))
    monkeypatch.setattr(replace, 'delete_file', lambda path: pytest.fail(f'unexpected alias delete {path}'))
    assert detail(library, uri, {'samples': 'fc2'})[-1]['summary']['success'] == 1
    assert alias.read_bytes() == JPEG
    assert library.repo.get_by_path(uri).sample_images == [to_file_uri(str(alias))]


@pytest.mark.parametrize('migration', [False, True])
@pytest.mark.parametrize('rollback', [False, True])
def test_detail_preserves_legacy_sidecar_on_publish_and_rollback(library, monkeypatch, migration, rollback):
    video, uri = library.add()
    canonical = video.with_suffix('.nfo')
    alias = video.with_suffix('.nfo (2).xml' if migration else '.nfo.xml')
    original = b'<movie><title>Local</title><user_tag>Keep</user_tag><genre>Old</genre></movie>'
    alias.write_bytes(original)
    write = replace.write_bytes

    def publish(path, data):
        if migration and path == canonical and not canonical.exists():
            alias.rename(canonical)
        write(path, data)

    def fail(*args):
        assert canonical.exists() and alias.exists() != migration
        raise OSError('database error')

    monkeypatch.setattr(replace, 'write_bytes', publish)
    if rollback:
        monkeypatch.setattr(VideoRepository, 'replace_detail_element', fail)
    summary = detail(library, uri, {'tags': 'dmm'})[-1]['summary']
    if rollback:
        assert summary['failed'] == 1 and not canonical.exists() and alias.read_bytes() == original
    else:
        assert summary['success'] == 1
        root = ET.parse(canonical).getroot()
        assert root.findtext('title') == 'Local' and root.findtext('user_tag') == 'Keep'
        assert root.findtext('genre') == 'dmm-tag'
        assert not alias.exists() if migration else alias.read_bytes() == original


def test_backfill_reads_legacy_metadata_before_seeding_sidecar(library):
    video, uri = library.add()
    alias = video.with_suffix('.nfo.xml')
    alias.write_bytes(b'<movie><title>Local</title><genre>Old</genre></movie>')
    assert library.run({'tags': 'dmm', 'plot': 'fc2'})[-1]['summary']['success'] == 2
    assert library.repo.get_by_path(uri).tags == ['Old']
    root = ET.parse(video.with_suffix('.nfo')).getroot()
    assert root.findtext('title') == 'Local' and root.findtext('genre') == 'Old'
    assert root.findtext('plot') == 'Other plot'
    assert library.calls == [('ABC-123', 'fc2')]

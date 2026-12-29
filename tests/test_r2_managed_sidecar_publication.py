"""Field backfill and detail rescrape with a real temporary media library."""
from io import BytesIO
from pathlib import Path
from threading import Event
from xml.etree import ElementTree as ET

import pytest
from PIL import Image

from core import element_backfill as fill, element_rescrape as detail
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri, uri_to_local_fs_path


@pytest.fixture
def library(tmp_path, monkeypatch):
    media, output = tmp_path / 'source', tmp_path / 'out'
    media.mkdir()
    output.mkdir()
    db = tmp_path / 'index.db'
    init_db(db)
    repo = VideoRepository(db)
    config = {'gallery': {'directories': [str(media)]}, 'scraper': {'external_manager': 'jellyfin'}}
    # All inputs are local fixtures, including the cover and its derived crop.
    payload = BytesIO()
    Image.new('RGB', (160, 100), 'navy').save(payload, 'JPEG')
    def download(url, dest, **kwargs):
        Path(dest).write_bytes(payload.getvalue())
        return True
    monkeypatch.setattr(fill.enricher, 'download_image', download)
    monkeypatch.setattr(fill.thumbnail_cache, 'invalidate', lambda *_: None)
    monkeypatch.setattr(fill, '_lookup', lambda number, source: {'cover': 'fixture', 'tags': ['source tag']})
    def add(stem='ABC-123', **fields):
        path = media / (stem + '.mp4')
        path.touch()
        uri = to_file_uri(str(path))
        repo.upsert(Video(path=uri, number='ABC-123', title='Existing', **fields))
        return path, uri
    def run(element, selected=None):
        return list(fill.backfill_events(db, config, {element:'fixture'}, Event(), file_path=selected))[-1]['summary']
    return media, output, repo, config, add, run, payload.getvalue()


def test_shared_tag_sidecar_synchronizes_source_tags_to_both_cached_parts(library):
    media, output, repo, config, add, run, _ = library
    config['gallery']['directories'] = [{'path': str(media), 'readonly': True, 'output_path': str(output)}]
    shared = output / 'already-bound'
    shared.mkdir()
    nfo = shared / 'Common.NFO'
    nfo.write_text('<movie><title>Local</title></movie>')
    parts = [add('ABC-123-CD' + str(i), output_dir=to_file_uri(str(shared)),
                 tags=['local'], nfo_mtime=1) for i in (1, 2)]
    summary = run('tags')
    assert summary['success'] == 1 and summary['failed'] == 0
    assert ET.parse(nfo).findtext('genre') == 'source tag'
    assert summary['tag_results']['fetched'] == 1
    for _, uri in parts:
        assert repo.get_by_path(uri).nfo_mtime == nfo.stat().st_mtime
        assert repo.get_by_path(uri).tags == ['source tag']


@pytest.mark.parametrize('failure', ['download', 'index'])
def test_failed_first_readonly_asset_leaves_slot_free_for_retry(library, monkeypatch, failure):
    media, output, repo, config, add, run, payload = library
    config['gallery']['directories'] = [{'path': str(media), 'readonly': True, 'output_path': str(output)}]
    video, uri = add()
    with monkeypatch.context() as patch:
        if failure == 'download':
            patch.setattr(fill.enricher, 'download_image', lambda *a, **kw: False)
        else:
            def busy(*args):
                raise RuntimeError('index busy')
            patch.setattr(VideoRepository, 'replace_detail_element', busy)
        assert run('cover')['failed'] == 1
    row = repo.get_by_path(uri)
    assert not row.output_dir and not row.cover_path
    assert list(output.iterdir()) == [] and list(media.iterdir()) == [video]
    assert run('cover')['success'] == 1
    row = repo.get_by_path(uri)
    cover = Path(uri_to_local_fs_path(row.cover_path, {}))
    assert cover.parent == Path(uri_to_local_fs_path(row.output_dir, {}))
    assert cover.read_bytes() == payload


@pytest.mark.parametrize('canonical_exists', [False, True])
def test_external_rescrape_replaces_fanart_and_cropped_poster(library, canonical_exists):
    _, _, repo, _, add, run, payload = library
    video, uri = add()
    fanart = video.with_name(video.stem + '-fanart.jpg')
    poster = video.with_name(video.stem + '-poster.jpg')
    for path in [fanart, poster]:
        path.write_bytes(b'previous')
    canonical = video.with_suffix('.jpg') if canonical_exists else fanart
    canonical.write_bytes(b'old canonical')
    assert run('cover', uri)['success'] == 1
    assert canonical.read_bytes() == fanart.read_bytes() == payload
    assert repo.get_by_path(uri).cover_path == to_file_uri(str(canonical))
    with Image.open(poster) as image:
        assert image.height == 100 and 0 < image.width < 100


@pytest.mark.parametrize('failure', ['crop', 'poster_write', 'index'])
def test_failed_external_rescrape_restores_entire_cover_set(library, monkeypatch, failure):
    _, _, repo, _, add, run, _ = library
    video, uri = add(crop_mode='manual', auto_focal='0.2,0.4')
    paths = (video.with_suffix('.jpg'), video.with_name('ABC-123-fanart.jpg'), video.with_name('ABC-123-poster.jpg'))
    for path in paths:
        path.write_bytes(path.name.encode())
    if failure == 'crop':
        monkeypatch.setattr(fill.enricher, 'crop_to_poster', lambda *a, **kw: False)
    elif failure == 'poster_write':
        write = detail.write_bytes
        def fail_once(target, value):
            if target == paths[-1] and value != target.name.encode():
                raise OSError('poster unavailable')
            write(target, value)
        monkeypatch.setattr(detail, 'write_bytes', fail_once)
    else:
        def busy(*a):
            raise RuntimeError('index busy')
        monkeypatch.setattr(VideoRepository, 'replace_detail_element', busy)
    assert run('cover', uri)['failed'] == 1
    assert [path.read_bytes() for path in paths] == [path.name.encode() for path in paths]
    row = repo.get_by_path(uri)
    assert not row.cover_path and (row.crop_mode, row.auto_focal) == ('manual', '0.2,0.4')

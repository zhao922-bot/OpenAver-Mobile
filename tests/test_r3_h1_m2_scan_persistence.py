"""SQLite and loopback-free HTTP regressions for gallery scan persistence."""

import json
import os
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import gallery_scanner, path_utils, readonly_paths, readonly_producer
from core.database import Video, VideoRepository, init_db
from web.routers import collection as collection_router
from web.routers import gallery_media as gallery_media_router
from web.routers import scanner as scanner_router
from web.routers import showcase as showcase_router


_MIB = 1024 * 1024


def _video(root, name, size=4):
    path = root / name
    with path.open('wb') as stream:
        stream.truncate(size)
    return path


def _uri(path, mappings=None):
    return path_utils.to_file_uri(str(path), mappings)


def _scan_http(client):
    response = client.get('/api/gallery/generate')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/event-stream')
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
    assert not [event for event in events if event['type'] == 'error' or event.get('level') == 'error']
    done, = [event for event in events if event['type'] == 'done']
    return done


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv('OPENAVER_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setattr(gallery_scanner, 'requires_face_detection', lambda *_: False)
    monkeypatch.setattr(scanner_router, 'requires_face_detection', lambda *_: False)
    monkeypatch.setattr(readonly_producer, 'requires_face_detection', lambda *_: False)

    def no_network(*args, **kwargs):
        pytest.fail('Synthetic readonly scans must use local NFOs or skip ingestion')

    monkeypatch.setattr(readonly_producer, 'search_jav', no_network)
    monkeypatch.setattr(readonly_producer, 'search_jav_single_source', no_network)
    root = tmp_path / 'library'
    root.mkdir()
    db_path = tmp_path / 'openaver.db'
    init_db(db_path)
    return root, VideoRepository(db_path)


@pytest.fixture
def web_library(library, tmp_path, monkeypatch):
    root, repo = library
    config = {
        'gallery': {'directories': [str(root)], 'output_dir': str(tmp_path / 'output')},
        'scraper': {'video_extensions': ['.mp4', '.mkv', '.strm']},
    }
    for module in (scanner_router, showcase_router, collection_router, gallery_media_router):
        monkeypatch.setattr(module, 'load_config', lambda: config)
        monkeypatch.setattr(module, 'get_db_path', lambda: repo.db_path)
    monkeypatch.setattr(readonly_paths, 'get_db_path', lambda: repo.db_path)
    monkeypatch.setattr(scanner_router, '_emit_notif', lambda *args, **kwargs: None)
    monkeypatch.setattr(scanner_router, '_schedule_ai_incremental', lambda: None)
    monkeypatch.setattr(scanner_router, 'reconcile_wishlist', lambda: [])
    invalidated = []
    monkeypatch.setattr(scanner_router.thumbnail_cache, 'invalidate', invalidated.append)
    app = FastAPI()
    app.include_router(scanner_router.router)
    app.include_router(showcase_router.router)
    app.include_router(collection_router.user_rating_router)
    app.include_router(collection_router.user_tags_router)
    app.include_router(gallery_media_router.router)
    with TestClient(app) as client:
        yield client, config, invalidated


def test_cli_keeps_filtered_rows_and_prunes_a_missing_file(library):
    root, repo = library
    scanner = gallery_scanner.VideoScanner()
    _video(root, 'ABC-101.mp4', _MIB)
    _video(root, 'ABC-102.strm', 0)
    small = _video(root, 'ABC-103.mp4')
    disabled = _video(root, 'ABC-104.mkv', _MIB)
    shrunk = _video(root, 'ABC-105.mp4', _MIB)
    stale = _video(root, 'ABC-106.mkv')
    assert scanner.scan_to_sqlite(str(root), repo.db_path)['total'] == 6
    personal_data = {}
    for path in (small, disabled, shrunk):
        uri = _uri(path)
        assert repo.set_user_rating(uri, 1)
        assert repo.update_user_tags(uri, [path.stem])
        personal_data[uri] = repo.get_by_path(uri).id, [path.stem], 1

    stale.unlink()
    _video(root, shrunk.name, 1)
    filtered = scanner.scan_to_sqlite(
        str(root), repo.db_path, min_size_mb=1, video_extensions={'.mp4', '.strm'},
    )
    assert (filtered['total'], filtered['deleted']) == (2, 1)
    assert repo.get_by_path(_uri(stale)) is None
    assert repo.get_by_path(_uri(shrunk)).size_bytes == 1
    restored = scanner.scan_to_sqlite(str(root), repo.db_path)
    assert (restored['total'], restored['inserted']) == (5, 0)
    for uri, expected in personal_data.items():
        row = repo.get_by_path(uri)
        assert (row.id, row.user_tags, row.user_rating) == expected


def test_web_scan_keeps_rows_hidden_from_android_and_generated_gallery(library, web_library):
    root, repo = library
    client, config, invalidated = web_library
    keep = _video(root, 'ABC-201.mp4', _MIB)
    small = _video(root, 'ABC-202.mp4')
    disabled = _video(root, 'ABC-203.mkv', _MIB)
    stale = _video(root, 'ABC-204.mp4')
    initial = _scan_http(client)
    assert initial['video_count'] == 4
    assert repo.set_user_rating(_uri(small), 1)
    assert repo.update_user_tags(_uri(disabled), ['Keep tag'])
    original_ids = {path: repo.get_by_path(_uri(path)).id for path in (small, disabled)}

    browse = client.get('/api/showcase/videos')
    assert browse.json()['total'] == 4
    etag = browse.headers['etag']
    config['gallery']['min_size_mb'] = 1
    config['scraper']['video_extensions'] = ['.mp4']
    changed = client.get('/api/showcase/videos', headers={'If-None-Match': etag})
    assert changed.status_code == 200
    assert changed.json()['total'] == 1

    stale.unlink()
    done = _scan_http(client)
    assert (done['video_count'], done['stats']['deleted']) == (1, 1)
    assert invalidated == [_uri(stale)]
    assert client.get('/api/gallery/stats').json()['data']['total'] == 1
    html = Path(done['output_path']).read_text(encoding='utf-8')
    assert keep.stem in html
    assert small.stem not in html
    assert disabled.stem not in html
    assert repo.get_by_path(_uri(small)).user_rating == 1
    assert repo.get_by_path(_uri(disabled)).user_tags == ['Keep tag']

    config['gallery']['min_size_mb'] = 2
    empty = _scan_http(client)
    assert (empty['video_count'], empty['stats']['deleted']) == (0, 0)
    assert len(repo.get_all()) == 3
    config['gallery']['min_size_mb'] = 0
    config['scraper']['video_extensions'].append('.mkv')
    restored = _scan_http(client)
    assert (restored['video_count'], restored['stats']['inserted']) == (3, 0)
    assert client.get('/api/showcase/videos').json()['total'] == 3
    assert {path: repo.get_by_path(_uri(path)).id for path in original_ids} == original_ids


def test_web_cleanup_uses_mapped_local_paths_and_respects_partial_and_offline_roots(
    library, web_library, monkeypatch,
):
    root, repo = library
    client, config, invalidated = web_library
    monkeypatch.chdir(root.parent)
    monkeypatch.setattr(path_utils, 'CURRENT_ENV', 'wsl')
    # A drive-relative POSIX spelling reaches the local fixture on Windows,
    # while the DB URI is the same mapped UNC spelling as on WSL.
    local_root = root.as_posix().removeprefix(root.drive)
    mappings = {local_root: '//mapped.invalid/media'}
    offline_root = local_root + '-offline'
    nested_offline = local_root + '/offline-mount'
    config['gallery'].update(
        directories=[local_root, offline_root, nested_offline], path_mappings=mappings,
    )
    _video(root, 'ABC-301.mp4', _MIB)
    small = _video(root, 'ABC-302.mp4')
    stale = _video(root, 'ABC-303.mp4')
    blocked = root / 'blocked'
    blocked.mkdir()
    offline_uri = _uri(Path(offline_root) / 'ABC-304.mp4', mappings)
    child_uri = _uri(Path(nested_offline) / 'ABC-305.mp4', mappings)
    for uri in (offline_uri, child_uri):
        repo.upsert(Video(path=uri, user_tags=['Offline']))
    assert _scan_http(client)['stats']['inserted'] == 3

    small_uri = _uri(Path(local_root) / small.name, mappings)
    stale_uri = _uri(Path(local_root) / stale.name, mappings)
    assert small_uri.startswith('file://///mapped.invalid/media/')
    assert repo.update_user_tags(small_uri, ['Mapped'])
    stale.unlink()
    config['gallery']['min_size_mb'] = 1
    real_scandir = os.scandir

    def partial_scan(path):
        if Path(path).absolute() == blocked:
            raise PermissionError('synthetic inaccessible directory')
        return real_scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'scandir', partial_scan)
        assert _scan_http(client)['stats']['deleted'] == 0
    assert invalidated == []
    assert repo.get_by_path(stale_uri) is not None
    assert _scan_http(client)['stats']['deleted'] == 1
    assert invalidated == [stale_uri]
    assert repo.get_by_path(small_uri).user_tags == ['Mapped']
    for uri in (offline_uri, child_uri):
        assert repo.get_by_path(uri).user_tags == ['Offline']

    online_child = root / 'offline-mount'
    online_child.mkdir()
    assert _scan_http(client)['stats']['deleted'] == 0
    assert repo.get_by_path(child_uri) is not None
    _video(online_child, 'ABC-306.mp4')
    assert _scan_http(client)['stats']['deleted'] == 1
    assert repo.get_by_path(child_uri) is None


def test_readonly_scan_preserves_filtered_managed_rows(library, web_library, monkeypatch):
    root, repo = library
    client, config, invalidated = web_library
    keep = _video(root, 'ABC-401.mp4', _MIB)
    small = _video(root, 'ABC-402.mp4')
    disabled = _video(root, 'ABC-403.mkv')
    stale = root / 'ABC-404.mp4'
    for path in (keep, small, disabled, stale):
        repo.upsert(Video(path=_uri(path), number=path.stem, title=path.stem,
                          scrape_attempted_at=1, user_tags=['Read-only'], size_bytes=_MIB))
        assert repo.set_user_rating(_uri(path), 1)
    config['gallery'].update(directories=[{'path': str(root), 'readonly': True}], min_size_mb=1)
    config['scraper']['video_extensions'] = ['.mp4']

    def no_new_ingest(*args, **kwargs):
        pytest.fail('The already attempted fixture rows should be skipped')

    monkeypatch.setattr(readonly_producer, 'resolve_ingest_plan', no_new_ingest)
    done = _scan_http(client)
    assert done['readonly_stats']['skipped'] == 1
    assert done['readonly_stats']['pruned'] == 1
    assert done['video_count'] == 1
    assert invalidated == [_uri(stale)]
    assert repo.get_by_path(_uri(stale)) is None
    assert repo.get_by_path(_uri(small)).size_bytes == small.stat().st_size
    for path in (small, disabled):
        row = repo.get_by_path(_uri(path))
        assert (row.user_rating, row.user_tags) == (1, ['Read-only'])


@pytest.mark.parametrize('other_eligible_part', [False, True])
def test_multipart_view_keeps_identity_and_limits_playback(library, web_library, other_eligible_part):
    root, repo = library
    client, config, _ = web_library
    part1 = _video(root, 'ABC-601-cd1.mp4')
    part1.with_suffix('.jpg').write_bytes(b'fixture thumbnail source')
    eligible = [_video(root, 'ABC-601-cd2.mp4', 2 * _MIB)]
    disabled = _video(root, 'ABC-601-cd3.mkv', 3 * _MIB)
    if other_eligible_part:
        eligible.append(_video(root, 'ABC-601-cd4.mp4', _MIB))
    assert _scan_http(client)['video_count'] == 1
    identity = _uri(part1)
    assert repo.update_user_tags(identity, ['Canonical tags'])
    config['thumbnail_cache_enabled'] = True
    config['gallery']['min_size_mb'] = 1
    config['scraper']['video_extensions'] = ['.mp4']

    card, = client.get('/api/showcase/videos').json()['videos']
    playlist = [_uri(path) for path in eligible]
    assert card['path'] == identity
    assert card['cover_url'] == '/api/gallery/thumb?path=' + quote(identity, safe='')
    assert card['user_tags'] == ['Canonical tags']
    assert card['part_paths'] == playlist
    assert card['part_tokens'] == (['cd2', 'cd4'] if other_eligible_part else ['cd2'])
    assert card['size'] == sum(path.stat().st_size for path in eligible)

    result = client.post('/api/user-rating', json={'file_path': playlist[0], 'picked': True}).json()
    assert result['success'] and result['changed'] == 1
    assert repo.get_by_path(identity).user_rating == 1
    assert repo.get_by_path(playlist[0]).user_rating == 0
    picked, = client.get('/api/showcase/videos', params={'favorites_only': True}).json()['videos']
    assert picked['path'] == identity and picked['user_rating'] == 1
    for endpoint in ('/api/showcase/video', '/api/showcase/video/lookup'):
        for path in (identity, playlist[0]):
            assert client.get(endpoint, params={'path': path}).json()['video'] == picked

    player = client.get('/api/gallery/player', params={'path': identity, 'scan_filters': True})
    assert player.status_code == 200
    for path in playlist:
        assert quote(path, safe='') in player.text
    for path in (identity, _uri(disabled)):
        assert quote(path, safe='') not in player.text
    if other_eligible_part:
        selected = client.get('/api/gallery/player', params={'path': playlist[-1], 'scan_filters': True})
        assert 'data-start-index="1"' in selected.text

    config['gallery']['min_size_mb'] = 4
    assert client.get('/api/showcase/videos').json()['total'] == 0
    assert client.get('/api/showcase/video', params={'path': identity}).status_code == 404
    assert client.get('/api/gallery/player', params={'path': identity, 'scan_filters': True}).status_code == 404


@pytest.mark.parametrize('entry', ['sqlite', 'writable', 'readonly'])
def test_complete_scan_with_only_small_files_prunes_stale_full_size_row(library, web_library, monkeypatch, entry):
    root, repo = library
    client, config, invalidated = web_library
    config['gallery']['min_size_mb'] = 1
    if entry == 'readonly':
        config['gallery']['directories'] = [{'path': str(root), 'readonly': True}]

    def scan():
        if entry == 'sqlite':
            stats = gallery_scanner.VideoScanner().scan_to_sqlite(str(root), repo.db_path, min_size_mb=1)
            return stats['total'], stats['deleted']
        done = _scan_http(client)
        return done['video_count'], done['stats']['deleted'] + done['readonly_stats']['pruned']

    missing = _uri(root / 'ABC-610.mp4')
    repo.upsert(Video(path=missing, title='Missing full-size title', size_bytes=_MIB, scrape_attempted_at=1))
    assert scan() == (1, 0)
    assert repo.get_by_path(missing) is not None
    small = _video(root, 'ABC-611.mp4')
    key = _uri(small)
    repo.upsert(Video(path=key, title='Small title', size_bytes=_MIB, scrape_attempted_at=1))
    assert repo.set_user_rating(key, 1)
    assert repo.update_user_tags(key, ['Retain'])
    blocked = root / 'blocked'
    blocked.mkdir()
    real_scandir = os.scandir

    def partial_scan(path):
        if Path(path) == blocked:
            raise PermissionError('synthetic partial scan')
        return real_scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, 'scandir', partial_scan)
        assert scan()[1] == 0
    assert repo.get_by_path(missing) is not None
    assert invalidated == []

    assert scan() == (0, 1)
    assert repo.get_by_path(missing) is None
    assert invalidated == ([] if entry == 'sqlite' else [missing])
    row = repo.get_by_path(key)
    assert (row.size_bytes, row.user_rating, row.user_tags) == (small.stat().st_size, 1, ['Retain'])
    assert client.get('/api/showcase/videos').json()['total'] == 0


def _write_local_nfo(video):
    source_nfo = video.with_suffix('.nfo')
    source_nfo.write_text(
        f'<movie><num>{video.stem}</num><title>Source title</title><user_tag>Original</user_tag></movie>',
        encoding='utf-8',
    )
    os.utime(source_nfo, (1700000000, 1700000000))
    return source_nfo


def test_readonly_child_keeps_its_managed_nfo_and_tags_when_scanned_with_writable_parent(library, web_library):
    root, repo = library
    client, config, invalidated = web_library
    child = root / 'readonly'
    child.mkdir()
    config['gallery']['directories'] = [str(root), {'path': _uri(child), 'readonly': True}]
    _video(root, 'ABC-620.mp4', _MIB)
    movie = _video(child, 'ABC-621.mp4', _MIB)
    source_nfo = _write_local_nfo(movie)
    source_bytes = source_nfo.read_bytes()
    key = _uri(movie)

    done = _scan_http(client)
    assert (done['stats']['inserted'], done['readonly_stats']['created']) == (1, 1)
    assert done['readonly_stats']['failed'] == 0
    row = repo.get_by_path(key)
    managed_dir = Path(path_utils.uri_to_fs_path(row.output_dir))
    managed_nfo, = managed_dir.glob('*.nfo')
    assert managed_nfo.stat().st_mtime != source_nfo.stat().st_mtime
    for action in ('add', 'remove'):
        result = client.post('/api/user-tags', json={'file_path': key, action: ['Original']}).json()
        assert result['success'] and result['nfo_updated']
    assert repo.get_by_path(key).user_tags == []
    assert source_nfo.read_bytes() == source_bytes
    assert 'Original' not in managed_nfo.read_text(encoding='utf-8')

    missing = _uri(child / 'ABC-622.mp4')
    repo.upsert(Video(path=missing, size_bytes=_MIB, scrape_attempted_at=1, user_tags=['Keep until confirmed']))
    done = _scan_http(client)
    assert (done['stats']['deleted'], done['readonly_stats']['pruned']) == (0, 1)
    assert done['readonly_stats']['skipped'] == 1
    assert invalidated == [missing]
    assert repo.get_by_path(missing) is None
    assert repo.get_by_path(key).user_tags == []
    assert source_nfo.read_bytes() == source_bytes


@pytest.mark.parametrize('same_root', [False, True])
def test_writable_child_or_alias_takes_precedence_over_readonly_source(library, web_library, same_root):
    root, repo = library
    client, config, invalidated = web_library
    child = root if same_root else root / 'writable'
    if not same_root:
        child.mkdir()
        _write_local_nfo(_video(root, 'ABC-631.mp4', _MIB))
    config['gallery']['directories'] = [{'path': _uri(root) + '/./', 'readonly': True}, str(child)]
    movie = _video(child, 'ABC-632.mp4', _MIB)
    _write_local_nfo(movie)
    missing = _uri(child / 'ABC-633.mp4')
    repo.upsert(Video(path=missing, size_bytes=_MIB, scrape_attempted_at=1))

    done = _scan_http(client)
    assert (done['stats']['inserted'], done['stats']['deleted']) == (1, 1)
    assert done['readonly_stats']['created'] == (0 if same_root else 1)
    assert done['readonly_stats']['skipped'] == 0
    assert done['readonly_stats']['pruned'] == 0
    assert invalidated == [missing]
    assert not repo.get_by_path(_uri(movie)).output_dir
    assert repo.get_by_path(_uri(movie)).user_tags == ['Original']


@pytest.mark.parametrize('readonly_parent', [False, True])
def test_scan_ownership_matches_linked_source_roots(library, monkeypatch, readonly_parent):
    root, _ = library
    child = root / 'child'
    child.mkdir()
    linked = root.parent / 'linked'
    parent_path, child_path = (linked, child) if readonly_parent else (root, linked)
    link_target = root if readonly_parent else child
    realpath = os.path.realpath

    def resolve_link(path, *args, **kwargs):
        return realpath(link_target if Path(path) == linked else path, *args, **kwargs)

    monkeypatch.setattr(os.path, 'realpath', resolve_link)
    gallery = {'directories': [
        {'path': str(parent_path), 'readonly': readonly_parent},
        {'path': _uri(child_path), 'readonly': not readonly_parent},
    ]}
    owns_path = gallery_scanner.scan_source_path_filter(
        str(parent_path), gallery, {}, readonly=readonly_parent,
    )
    assert owns_path(_uri(parent_path / 'ABC-634.mp4'))
    assert not owns_path(_uri(parent_path / child.name / 'ABC-635.mp4'))


@pytest.mark.parametrize('entry', ['sqlite', 'web'])
@pytest.mark.parametrize('late_edit', [False, True])
def test_unchanged_nfo_cannot_restore_db_only_tags(library, web_library, monkeypatch, entry, late_edit):
    root, repo = library
    client, _, _ = web_library
    scanner = gallery_scanner.VideoScanner()
    video = _video(root, 'ABC-501.mp4')
    key = _uri(video)
    nfo = video.with_suffix('.nfo')
    nfo.write_text('<movie><title>Local title</title><user_tag>Old NFO tag</user_tag></movie>', encoding='utf-8')
    sidecar_time = nfo.stat().st_mtime

    def run_scan():
        if entry == 'web':
            return _scan_http(client)['stats']
        return scanner.scan_to_sqlite(str(root), repo.db_path)

    assert run_scan()['inserted'] == 1
    assert repo.get_by_path(key).user_tags == ['Old NFO tag']
    assert repo.update_user_tags(key, ['Snapshot tag'] if late_edit else [])
    cover = video.with_suffix('.jpg')
    cover.write_bytes(b'new cover')
    if late_edit:
        original_scan = gallery_scanner.VideoScanner.scan_file

        def scan_with_late_manual_edit(self, path, base_path):
            info = original_scan(self, path, base_path)
            if info.path == key:
                assert repo.update_user_tags(key, ['Newer tag'])
            return info

        with monkeypatch.context() as patch:
            patch.setattr(gallery_scanner.VideoScanner, 'scan_file', scan_with_late_manual_edit)
            assert run_scan()['updated'] == 1
    else:
        assert run_scan()['updated'] == 1
    row = repo.get_by_path(key)
    assert row.cover_path == _uri(cover)
    assert row.nfo_mtime == sidecar_time
    assert row.user_tags == (['Newer tag'] if late_edit else [])

    nfo.write_text('<movie><title>External update</title><user_tag>New NFO tag</user_tag></movie>', encoding='utf-8')
    os.utime(nfo, (sidecar_time + 5, sidecar_time + 5))
    assert run_scan()['updated'] == 1
    assert repo.get_by_path(key).user_tags == ['New NFO tag']


def test_scan_counts_works_separately_from_cache_and_incomplete_rows(library, web_library):
    root, _ = library
    client, _, _ = web_library
    first = _video(root, "ABC-551-CD1.mp4")
    second = _video(root, "ABC-551-CD2.mp4")
    _video(root, "ABC-552.mp4")
    (root / "poster.jpg").write_bytes(b"ambiguous")
    initial = _scan_http(client)
    assert initial["video_count"] == initial["work_stats"]["inserted"] == 2
    assert initial["stats"]["inserted"] == initial["file_stats"]["scanned"] == 3
    assert initial["file_stats"]["ambiguous_folders"] == 1
    stable = _scan_http(client)
    assert stable["work_stats"] == {"inserted": 0, "updated": 0, "deleted": 0}
    assert stable["file_stats"]["cached"] == 3 and stable["session_update"]["count"] == 0
    first.touch()
    assert _scan_http(client)["work_stats"]["updated"] == 0
    (root / "ABC-551.nfo").write_text("<movie><num>ABC-551</num><title>New</title></movie>")
    assert _scan_http(client)["work_stats"]["updated"] == 1
    first.unlink()
    second.unlink()
    assert _scan_http(client)["work_stats"]["deleted"] == 1


def test_explicit_reparse_bypasses_cache_without_claiming_updates(library, web_library):
    root, repo = library
    client, _, _ = web_library
    p = _video(root, "ABC-818.mp4")
    _scan_http(client)
    assert repo.set_user_rating(_uri(p), 2)
    assert _scan_http(client)["file_stats"]["cached"] == 1
    response = client.get("/api/gallery/generate?force=true")
    done, = (json.loads(line[6:]) for line in response.text.splitlines()
             if line.startswith("data: ") and json.loads(line[6:])["type"] == "done")
    assert done["file_stats"]["parsed"] == 1 and done["file_stats"]["cached"] == 0
    assert done["work_stats"]["updated"] == 0
    assert repo.get_by_path(_uri(p)).user_rating == 2

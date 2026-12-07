import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from web.routers import gallery_media


@pytest.fixture
def client(tmp_path, monkeypatch):
    config = {'gallery': {'directories': [str(tmp_path)]}, 'scraper': {'external_manager': 'jellyfin'}}
    monkeypatch.setattr(gallery_media, '_read_config', lambda: config)
    monkeypatch.setattr('core.source_reachability.is_path_on_unreachable_source', lambda *_: False)
    app = FastAPI()
    app.include_router(gallery_media.router)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize('kind,ext,mime', [('image', 'jpg', 'image/jpeg'), ('video', 'mp4', 'video/mp4')])
@pytest.mark.parametrize('as_uri', [False, True], ids=['native', 'file-uri'])
def test_media_path_head_and_conditional_ranges(client, tmp_path, kind, ext, mime, as_uri):
    media = tmp_path / f'100%20 + sample.{ext}'
    media.write_bytes(b'0123456789')
    params = {'path': to_file_uri(str(media)) if as_uri else str(media)}
    url = f'/api/gallery/{kind}'
    full = client.get(url, params=params)
    assert full.status_code == 200 and full.content == media.read_bytes()
    head = client.head(url, params=params)
    assert head.status_code == 200 and head.content == b''
    for key in ('accept-ranges', 'content-length', 'etag', 'last-modified'):
        assert head.headers[key] == full.headers[key]
    assert head.headers['content-length'] == '10'
    assert head.headers['content-type'] == mime
    assert head.headers['accept-ranges'] == 'bytes'
    if kind == 'image':
        assert head.headers['cache-control'] == 'public, max-age=86400'
    else:
        assert head.headers['content-disposition'] == 'inline'

    for spec, returned, body in [('2-4', '2-4', b'234'), ('7-', '7-9', b'789'), ('-2', '8-9', b'89')]:
        partial = client.get(url, params=params, headers={'range': f'bytes={spec}'})
        assert partial.status_code == 206 and partial.content == body
        assert partial.headers['content-range'] == f'bytes {returned}/10'
    ranged_head = client.head(url, params=params, headers={'range': 'bytes=0-1'})
    assert ranged_head.status_code == 206 and ranged_head.content == b''
    assert ranged_head.headers['content-range'] == 'bytes 0-1/10'
    multi = client.get(url, params=params, headers={'range': 'bytes=0-1,7-9'})
    assert multi.status_code == 206
    assert 'multipart/byteranges' in multi.headers['content-type']
    assert b'bytes 0-1/10' in multi.content and b'bytes 7-9/10' in multi.content
    stale = client.get(url, params=params, headers={'range': 'bytes=2-4', 'if-range': '"old"'})
    assert stale.status_code == 200 and stale.content == full.content
    unsatisfied = client.get(url, params=params, headers={'range': 'bytes=10-'})
    assert unsatisfied.status_code == 416
    malformed = client.get(url, params=params, headers={'range': 'bytes=unknown'})
    assert malformed.status_code == 400


@pytest.mark.parametrize('kind,ext', [('video', 'mp4'), ('image', 'jpg')])
def test_media_directory_named_like_regular_file_returns_404(client, tmp_path, kind, ext):
    directory = tmp_path / f'folder.{ext}'
    directory.mkdir()
    for method in (client.get, client.head):
        assert method(f'/api/gallery/{kind}', params={'path': str(directory)}).status_code == 404


@pytest.mark.parametrize('cache_enabled', [True, False], ids=['generated-webp', 'original-fallback'])
def test_kodi_jpeg_cover_is_supported_on_thumbnail_cache_miss(client, tmp_path, monkeypatch, cache_enabled):
    db = tmp_path / 'library.db'
    init_db(db)
    video_uri = to_file_uri(str(tmp_path / 'movie.mp4'))
    cover = tmp_path / 'poster.TBN'
    with Image.new('RGB', (16, 16), 'red') as poster:
        poster.save(cover, format='JPEG')
    VideoRepository(db).upsert(Video(path=video_uri, cover_path=to_file_uri(str(cover))))
    monkeypatch.setattr(gallery_media, 'get_db_path', lambda: db)
    monkeypatch.setattr(gallery_media.thumbnail_cache, 'get_db_path', lambda: db)
    monkeypatch.setattr(gallery_media, '_read_config', lambda: {
        'gallery': {'directories': [str(tmp_path)]},
        'scraper': {'external_manager': 'kodi'},
        'thumbnail_cache_enabled': cache_enabled,
    })
    full = client.get('/api/gallery/image', params={'path': str(cover)})
    assert full.status_code == 200 and full.headers['content-type'] == 'image/jpeg'

    thumb = client.get('/api/gallery/thumb', params={'path': video_uri})

    assert thumb.status_code == 200
    if cache_enabled:
        assert thumb.headers['content-type'] == 'image/webp'
        assert thumb.content == gallery_media.thumbnail_cache.thumb_file_for(video_uri).read_bytes()
    else:
        assert thumb.headers['content-type'] == 'image/jpeg'
        assert thumb.content == full.content

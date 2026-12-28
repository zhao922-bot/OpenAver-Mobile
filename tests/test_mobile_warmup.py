import json
from urllib.parse import quote

from starlette.requests import Request
from core.database import Video, connection
from core.database.video import VideoRepository
from core.path_utils import to_file_uri
from web.routers import showcase


def test_missing_thumb_page_is_local_paged_scoped_and_never_returns_metadata(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    connection.init_db(db)
    repo = VideoRepository(db)
    root = tmp_path / "gallery"
    root.mkdir()
    paths = [to_file_uri(str(p)) for p in (
        root / "A.mp4", root / "B.mp4", root / "C.mp4", tmp_path / "private.mp4")]
    cover = to_file_uri(str(root / "title.jpg"))
    for i, path in enumerate(paths):
        repo.upsert(Video(path=path, title="private", number=str(i), size_bytes=100,
                          cover_path="" if i == 2 else cover))
    cfg = {"gallery": {"directories": [str(root)], "min_size_mb": 0}, "thumbnail_cache_enabled": True}
    monkeypatch.setattr(showcase, "load_config", lambda: cfg)
    monkeypatch.setattr(showcase, "get_db_path", lambda: db)
    def cache_path(path):
        return tmp_path / (str(paths.index(path)) + ".webp")
    monkeypatch.setattr(showcase.thumbnail_cache, "thumb_file_for", cache_path)
    cache_path(paths[0]).write_bytes(b"cached")
    def fetch(page=1, etag=None):
        req = Request({"type":"http", "method":"GET", "headers":[] if not etag else [(b"if-none-match", etag.encode())]})
        res = showcase.get_videos(request=req, page=page, per_page=2, sort="num", order="asc", paged=True,
                                  tag=None, q=None, favorites_only=False, missing_thumbnails=True)
        assert res.status_code == 200
        assert "private" not in res.body.decode()
        return json.loads(res.body)
    assert fetch()["thumbnails"] == ["/api/gallery/thumb?path=" + quote(paths[1], safe='')]
    assert fetch(2)["thumbnails"] == []
    assert fetch()["preview"] == [
        "/api/gallery/thumb?path=" + quote(path, safe='') for path in paths[:2]
    ]
    assert fetch(2)["preview"] == []
    cache_path(paths[1]).write_bytes(b"cached")
    assert fetch()["thumbnails"] == []
    cache_path(paths[0]).unlink()
    cfg["thumbnail_cache_enabled"] = False
    assert fetch()["thumbnails"] == []
    assert not fetch().get("preview")


def test_preview_keeps_two_phone_screens_in_order_and_stays_bounded(tmp_path, monkeypatch):
    db = tmp_path / 'ahead.db'
    connection.init_db(db)
    repo = VideoRepository(db)
    root = tmp_path / 'phone'
    root.mkdir()
    cover = to_file_uri(str(root / 'poster.jpg'))
    paths = [to_file_uri(str(root / f'item{i:03d}.mp4')) for i in range(40)]
    for i, path in enumerate(paths):
        repo.upsert(Video(path=path, number=f'FX-{i:03d}', size_bytes=1024, cover_path=cover))
    monkeypatch.setattr(showcase, 'load_config', lambda: {
        'gallery': {'directories': [str(root)], 'min_size_mb': 0},
        'thumbnail_cache_enabled': True})
    monkeypatch.setattr(showcase, 'get_db_path', lambda: db)
    monkeypatch.setattr(showcase.thumbnail_cache, 'thumb_file_for', lambda path: db)
    req = Request({'type':'http', 'method':'GET', 'headers':[]})
    result = json.loads(showcase.get_videos(request=req, page=1, per_page=128,
        sort='num', order='asc', paged=True, tag=None, q=None, favorites_only=False,
        missing_thumbnails=True).body)
    assert not result['thumbnails']
    assert result['preview'] == ['/api/gallery/thumb?path='+quote(p, safe='') for p in paths[:24]]

"""Only local gallery files may enter the frame decoder."""
import io
from PIL import Image
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.path_utils import to_file_uri
from web.routers import gallery_media


@pytest.fixture
def frames(tmp_path, monkeypatch):
    root = tmp_path / 'gallery'
    root.mkdir()
    movie = root / 'Part 2.mp4'
    movie.write_bytes(b'local video')
    cfg = {'gallery':{'directories':[str(root)]}}
    monkeypatch.setattr(gallery_media, '_read_config', lambda:cfg)
    calls = []
    out = io.BytesIO()
    Image.new('RGB',(10, 8), color='navy').save(out,format='JPEG')
    def capture(path, position, percent):
        calls.append((path,position,percent))
        return out.getvalue()
    monkeypatch.setattr(gallery_media, '_read_frame', capture, raising=False)
    app = FastAPI()
    app.include_router(gallery_media.router)
    with TestClient(app) as c:
        def send(path=None, **extra):
            return c.post('/api/gallery/video-frame',json={'path':path or to_file_uri(str(movie)), **extra})
        yield send, calls, movie, out.getvalue()


def test_frames_use_percent_or_current_position_and_are_not_cached(frames):
    send, calls, movie, jpeg = frames
    for params in [{}, {'percent': 78}, {'position_ms': 0}, {'position_ms': 4560}]:
        response = send(**params)
        assert response.status_code == 200
        assert response.content == jpeg
        assert response.headers['content-type'] == 'image/jpeg'
        assert 'no-store' in response.headers['cache-control']
    assert calls == [(str(movie),-1,50),(str(movie),-1,78),(str(movie),0,50),(str(movie),4560,50)]
    assert list(movie.parent.iterdir()) == [movie]


def test_reject_network_nonvideo_and_invalid_frame_outside_library_before_decoder(frames):
    send, calls, movie, _ = frames
    outside = movie.parent.parent / 'other.mp4'
    outside.write_bytes(b'test')
    text = movie.with_suffix('.nfo')
    text.write_bytes(b'test')
    for path in (str(text),str(outside),'https://example.invalid/video.mp4','content://invalid/v.mp4'):
        assert send(path).status_code == 403
    for invalid in [{'percent':0},{'percent':101},{'position_ms':-12},{'position_ms':10**20}]:
        assert send(**invalid).status_code in (400,422)
    assert calls == []


def test_frame_decoder_failure_is_redacted_and_next_request_recovers(frames,monkeypatch):
    send, calls, movie, jpeg = frames
    def crash(*args):
        raise RuntimeError('private ' + str(movie))
    with monkeypatch.context() as m:
        m.setattr(gallery_media,'_read_frame',crash,raising=False)
        response=send()
        assert response.status_code == 422
        assert 'private' not in response.text and 'Part 2' not in response.text
    assert send().content == jpeg

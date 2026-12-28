"""The perf log must describe the served result without leaking a media path."""
import json

import pytest
from PIL import Image
from starlette.requests import Request

from core.database import Video, connection
from core.database.video import VideoRepository
from core.path_utils import to_file_uri
from web.routers import gallery_media as route


def request(token=b"17", etag=None):
    headers = [(b"authorization", b"Bearer private-secret")]
    if token:
        headers.append((b"x-oa-perf", token))
    if etag:
        headers.append((b"if-none-match", etag.encode()))
    return Request({"type": "http", "headers": headers, "method": "GET"})


@pytest.fixture
def library(tmp_path, monkeypatch):
    video = tmp_path / "private-title.mp4"
    video.write_bytes(b"test")
    cover = video.with_suffix(".jpg")
    Image.new("RGB", (128, 72), "blue").save(cover)
    db = tmp_path / "local.db"
    connection.init_db(db)
    path = to_file_uri(str(video))
    VideoRepository(db).upsert(Video(path=path, number="private", cover_path=to_file_uri(str(cover))))
    cfg = {"gallery": {"directories": [str(tmp_path)], "path_mappings": {}},
           "organizer": {"output_dir": str(tmp_path)}, "thumbnail_cache_enabled": True}
    monkeypatch.setattr(route, "get_db_path", lambda: db)
    monkeypatch.setattr(route, "_read_config", lambda: cfg)
    monkeypatch.setattr(route.thumbnail_cache, "thumb_file_for", lambda _: tmp_path / "cover.webp")
    return path, cfg


def emitted(capsys):
    messages = [json.loads(line.split("OA_PERF ", 1)[1]) for line in
                capsys.readouterr().out.splitlines() if "OA_PERF " in line]
    assert "private" not in str(messages)
    return messages


def test_diagnostic_distinguishes_first_generation_hit_and_not_modified(library, capsys):
    path, _ = library
    first = route.get_thumb(request(), path)
    second = route.get_thumb(request(), path)
    third = route.get_thumb(request(etag=first.headers["etag"]), path)
    assert first.body == second.body and third.status_code == 304
    logs = emitted(capsys)
    assert [(r["event"], r["id"], r["source"], r["status"]) for r in logs] == [
        ("thumb", 17, "generated", 200), ("thumb", 17, "hit", 200),
        ("thumb", 17, "hit", 304)]
    assert all(r["us"] >= 0 for r in logs)


def test_fallback_and_errors_do_not_count_as_hits(library, capsys):
    path, cfg = library
    cfg["thumbnail_cache_enabled"] = False
    assert route.get_thumb(request(), path).media_type == "image/jpeg"
    assert route.get_thumb(request(), "missing-private").status_code == 404
    assert [r["source"] for r in emitted(capsys)] == ["fallback", "error"]


@pytest.mark.parametrize("token", [None, b"private-secret", b"17\nlog", b"123456789123456789"])
def test_no_diagnostics_for_normal_or_malformed_requests(library, capsys, token):
    path, _ = library
    assert route.get_thumb(request(token), path).status_code == 200
    assert not emitted(capsys)


def test_generation_reports_queue_and_codec_time(library, capsys):
    path, _ = library
    route.get_thumb(request(), path)
    first, = emitted(capsys)
    assert 0 <= first["slot_us"] <= first["us"]
    assert 0 <= first["encode_us"] <= first["us"]
    assert 0 <= first["decode_us"] <= first["us"]
    assert first["slot_us"] + first["decode_us"] + first["encode_us"] <= first["us"]


def test_warming_never_fetches_full_cover_after_disabling_cache(library):
    path, cfg = library
    cfg["thumbnail_cache_enabled"] = False
    warm = Request({"type": "http", "headers": [(b"x-oa-preload", b"1")], "method": "GET"})
    assert route.get_thumb(warm, path).status_code == 404
    assert not route.thumbnail_cache.thumb_file_for(path).exists()


def test_mobile_range_stream_changes_chunk_size_only_for_validated_local_video(library, monkeypatch):
    path, _ = library
    monkeypatch.setenv('OPENAVER_MOBILE', '1')
    valid = route.get_video(request(), path)
    assert valid.status_code == 200
    assert valid.chunk_size == 512 * 1024
    assert route.get_video(request(), path + '.txt').status_code == 403

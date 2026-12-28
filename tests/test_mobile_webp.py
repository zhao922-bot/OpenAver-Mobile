"""Cover cache tests for Android Pillow distributions without libwebp."""
import sys
from types import SimpleNamespace

from core import thumbnail_cache as cache


def test_mobile_native_encoding_uses_the_same_lock_and_atomic_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    monkeypatch.setattr(cache.features, "check", lambda feature: False)
    calls = []
    expected = b"RIFF\x08\0\0\0WEBPtest"

    def encode(path, width, quality):
        calls.append((path, width, quality))
        return expected

    def bridge(name):
        assert name == "dev.openaver.mobile.ThumbnailEncoder"
        return SimpleNamespace(encode=encode)

    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=bridge))
    dest = tmp_path / "nested" / "cover.webp"
    assert cache.generate("image.jpg", dest)
    assert cache.generate("image.jpg", dest)
    assert calls == [("image.jpg", 400, 80)]
    assert dest.read_bytes() == expected
    assert list(dest.parent.iterdir()) == [dest]


def test_invalid_native_output_leaves_no_partial_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    monkeypatch.setattr(cache.features, "check", lambda feature: False)
    bridge = SimpleNamespace(encode=lambda *args: b"not a webp")
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda name: bridge))
    dest = tmp_path / "bad.webp"
    assert not cache.generate("broken.jpg", dest)
    assert not list(tmp_path.iterdir())

    def fail(*args):
        raise OSError("decoder unavailable")

    bridge.encode = fail
    assert not cache.generate("broken.jpg", dest)
    assert not list(tmp_path.iterdir())


def test_supported_pillow_keeps_its_normal_path(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    monkeypatch.setattr(cache.features, "check", lambda feature: True)
    source = tmp_path / "source.jpg"
    dest = tmp_path / "scaled.webp"
    cache.Image.new("RGB", (800, 600), "purple").save(source)
    assert cache.generate(str(source), dest)
    with cache.Image.open(dest) as image:
        assert image.format == "WEBP"
        assert image.size == (400, 300)


def test_refresh_keeps_fresh_or_offline_thumbnails_and_expires_newer_covers(tmp_path, monkeypatch):
    import os
    from core.path_utils import to_file_uri

    monkeypatch.setattr(cache, "_thumb_dir", lambda: tmp_path / "thumb")
    source = tmp_path / "cover.jpg"
    source.write_bytes(b"source")
    row = SimpleNamespace(path="file:///sample.mp4", cover_path=to_file_uri(str(source)))
    thumb = cache.thumb_file_for(row.path)
    thumb.parent.mkdir(parents=True)
    thumb.write_bytes(b"cached")
    stamp = thumb.stat().st_mtime_ns
    os.utime(source, ns=(stamp - 5_000_000_000,) * 2)
    cache.refresh_cached_covers([row], {})
    assert thumb.is_file()
    source.unlink()
    cache.refresh_cached_covers([row], {})
    assert thumb.is_file()
    source.write_bytes(b"changed")
    os.utime(source, ns=(stamp + 5_000_000_000,) * 2)
    cache.refresh_cached_covers([row], {})
    assert not thumb.exists()

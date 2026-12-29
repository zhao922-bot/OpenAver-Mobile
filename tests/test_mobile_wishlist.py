"""Text-only mobile bookmarks must not fetch or store a second cover."""
from unittest.mock import Mock

import pytest

from web.routers import wishlist


@pytest.mark.parametrize("keep", [False, True])
def test_wishlist_is_always_text_only_on_mobile(monkeypatch, keep):
    monkeypatch.setenv("OPENAVER_MOBILE", "0" if keep else "1")
    monkeypatch.setattr(wishlist, "init_db", lambda: None)
    videos = Mock()
    videos.get_by_numbers.return_value = {}
    monkeypatch.setattr(wishlist, "VideoRepository", lambda: videos)
    repo = Mock()
    repo.add.return_value = True
    monkeypatch.setattr(wishlist, "WishlistRepository", lambda: repo)
    save = Mock(return_value=True)
    monkeypatch.setattr(wishlist.wishlist_cover_cache, "download_and_save", save)
    item = wishlist.WishlistAddRequest(
        number="QA-990", title="Bookmark", actors=["Guest"],
        cover="https://example.test/cover.jpg", preview_cover_url="https://example.test/p.jpg",
    )
    result = wishlist.add_wishlist(item)
    assert result["success"]
    assert repo.add.call_args.kwargs["actresses"] == ["Guest"]
    if keep:
        save.assert_called_once_with("QA-990", item.preview_cover_url, item.cover)
        assert repo.add.call_args.kwargs["cover_path"]
    else:
        save.assert_not_called()
        assert repo.add.call_args.kwargs["cover_path"] == ""
    assert result["cover_available"] is keep


def test_mobile_cleanup_removes_only_hashed_thumbnail_files(tmp_path, monkeypatch):
    cache = wishlist.wishlist_cover_cache
    monkeypatch.setattr(cache, "get_db_path", lambda: tmp_path / "openaver.db")
    stored = cache.cover_file_for("QA-501")
    stored.parent.mkdir(parents=True)
    stored.write_bytes(b"old")
    other = stored.with_name("poster.webp")
    other.write_bytes(b"unrelated")
    elsewhere = tmp_path / "thumb" / stored.name
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b"library")
    monkeypatch.setenv("OPENAVER_MOBILE", "0")
    cache.remove_mobile_cache()
    assert stored.exists()
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    cache.remove_mobile_cache()
    cache.remove_mobile_cache()
    assert not stored.exists()
    assert other.read_bytes() == b"unrelated"
    assert elsewhere.read_bytes() == b"library"

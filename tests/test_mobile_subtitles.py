"""Sidecar subtitles use only synthetic videos and temporary gallery sources."""

import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.path_utils import to_file_uri
from web.routers import gallery_media

LIST = "/api/gallery/subtitles"
TRACK = "/api/gallery/subtitle"
CUE = "1\n00:00:01,000 --> 00:00:02,000\nHello\n"


@pytest.fixture
def gallery(tmp_path, monkeypatch):
    library = tmp_path / "library"
    library.mkdir()
    config = {"gallery": {"directories": [str(library)]}}
    monkeypatch.setattr(gallery_media, "_read_config", lambda: config)
    app = FastAPI()
    app.include_router(gallery_media.router)
    with TestClient(app) as client:
        yield client, library, config


@pytest.mark.parametrize("as_uri", [False, True], ids=["native", "file-uri"])
def test_exact_stem_sorts_first_and_never_borrows_a_sibling(gallery, as_uri):
    client, root, _ = gallery
    stem = "X [A]+ %20"
    video = root / (stem + ".mp4")
    video.touch()
    (root / (stem + ".2.mkv")).touch()
    (root / (stem + ".fr.webm")).touch()
    for tail in [".zh-Hant.srt", ".en.SRT", ".srt", ".2.srt", ".2.cht.srt",
                 ".fr.srt", ".fr.en.srt", "2.srt", "-CD2.srt", ".ass", ".srt.bak"]:
        (root / (stem + tail)).write_text(CUE)
    (root / (stem + ".ja.srt")).mkdir()
    path = to_file_uri(str(video)) if as_uri else str(video)
    response = client.get(LIST, params={"path": path})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    tracks = response.json()["subtitles"]
    assert [(t["name"], t["label"], t["default"]) for t in tracks] == [
        (".srt", ".srt", True), (".en.SRT", ".en", False), (".zh-Hant.srt", ".zh-Hant", False),
    ]
    for track in tracks:
        assert "Hello" in client.get(track["url"]).text
    assert client.get(TRACK, params={"path": path, "name": ".2.srt"}).status_code == 404
    part2 = client.get(LIST, params={"path": str(root / (stem + ".2.mkv"))})
    assert [t["name"] for t in part2.json()["subtitles"]] == [".srt", ".cht.srt"]


def test_sidecars_appear_without_rescanning_and_are_rechecked_on_read(gallery):
    client, root, config = gallery
    video = root / "Movie.part1.mp4"
    video.touch()
    params = {"path": str(video)}
    assert client.get(LIST, params=params).json()["subtitles"] == []
    sidecar = root / "MOVIE.part1.cht.srt"
    sidecar.write_text(CUE)
    tracks = client.get(LIST, params=params).json()["subtitles"]
    assert [t["name"] for t in tracks if t["default"]] == [".cht.srt"]
    sidecar.unlink()
    assert client.get(tracks[0]["url"]).status_code == 404
    sidecar.write_text(CUE)
    config["gallery"]["directories"].clear()
    assert client.get(tracks[0]["url"]).status_code == 403


def test_video_scope_and_track_name_are_enforced_on_both_requests(gallery):
    client, root, config = gallery
    outside = root.parent / "library-other"
    outside.mkdir()
    config["gallery"]["directories"] = [{"path": str(root), "output_path": str(outside)}]
    (root / "X.mp4").touch()
    (root / "X.srt").write_text(CUE)
    (root / "secret.srt").write_text(CUE)
    (outside / "X.mp4").touch()
    (outside / "X.srt").write_text(CUE)
    for path, status in [
        (outside / "X.mp4", 403), (root / ".." / "library-other" / "X.mp4", 403),
        (outside / "missing.mp4", 403),
        (root / "X.srt", 403), (root / "X.strm", 403), (root / "missing.mkv", 404),
    ]:
        params = {"path": str(path), "name": ".srt"}
        for endpoint in (LIST, TRACK):
            response = client.get(endpoint, params=params)
            assert response.status_code == status
            assert "Hello" not in response.text
    for name in ["secret.srt", "../library-other/X.srt", str(root / "secret.srt"),
                 ".2.en.srt", ".srt%00", ".srt/../../secret.srt"]:
        params = {"path": str(root / "X.mp4"), "name": name}
        assert client.get(TRACK, params=params).status_code == 404


@pytest.mark.parametrize("link", ["hardlink", "symlink"])
def test_linked_sidecars_are_not_read(gallery, link):
    client, root, _ = gallery
    (root / "X.mp4").touch()
    source = root.parent / "other.srt"
    source.write_text(CUE)
    target = root / "X.srt"
    if link == "hardlink":
        os.link(source, target)
    else:
        try:
            target.symlink_to(source)
        except OSError:
            pytest.skip("creating symlinks requires Windows developer mode")
    params = {"path": str(root / "X.mp4"), "name": ".srt"}
    assert client.get(LIST, params=params).json()["subtitles"] == []
    assert client.get(TRACK, params=params).status_code == 404


def test_size_limit_applies_to_listing_and_to_a_file_that_grows(gallery):
    client, root, _ = gallery
    (root / "X.mp4").touch()
    target = root / "X.srt"
    target.write_text(CUE)
    params = {"path": str(root / "X.mp4"), "name": ".srt"}
    assert len(client.get(LIST, params=params).json()["subtitles"]) == 1
    with target.open("ab") as handle:
        handle.truncate(2 * 1024 * 1024 + 1)
    assert client.get(LIST, params=params).json()["subtitles"] == []
    assert client.get(TRACK, params=params).status_code == 404


@pytest.mark.parametrize(("encoding", "tail", "line"), [
    ("utf-8", ".srt", "字幕テスト 한글"),
    ("utf-8-sig", ".en.srt", "Snow & rain"),
    ("utf-16", ".srt", "第一段"),
    ("utf-16-be", ".srt", "\uFEFF繁體"),
    ("gbk", ".chs.srt", "这是简体中文字幕，早上好！"),
    ("big5", ".cht.srt", "這是繁體中文字幕，早安！"),
    ("shift_jis", ".ja.srt", "こんばんは、今日はいい天気ですね。"),
    ("gbk", ".srt", "这是简体中文字幕，早上好！"),
    ("big5", ".srt", "這是繁體中文字幕，早安！"),
    ("shift_jis", ".srt", "こんばんは、今日はいい天気ですね。"),
])
def test_text_track_decoding_and_markup_cleanup(gallery, encoding, tail, line):
    client, root, _ = gallery
    (root / "X.mp4").touch()
    raw = "1\r\n00:00:01,000 --> 00:00:02,000\r\n{\\an8}<i>" + line + "</i>\r\n"
    (root / ("X" + tail)).write_bytes(raw.encode(encoding))
    response = client.get(TRACK, params={"path": str(root / "X.mp4"), "name": tail})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/vtt")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.text == "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n" + line.lstrip("\ufeff").replace("&", "&amp;") + "\n"


def test_invalid_subtitles_cannot_be_passed_to_the_player_as_a_playlist(gallery):
    client, root, _ = gallery
    (root / "X.mkv").touch()
    source = root / "X.srt"
    source.write_text("#EXTM3U\nhttps://invalid.example/video\n", encoding="utf-8")
    params = {"path": str(root / "X.mkv"), "name": ".srt"}
    assert client.get(TRACK, params=params).status_code == 404
    source.write_text("bad header\n\n" + CUE + "\n2\n0:0:3.5 --> 0:0:4.9\nNext\n", encoding="utf-8")
    assert client.get(TRACK, params=params).text == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n\n00:00:03.500 --> 00:00:04.900\nNext\n"
    )


@pytest.mark.parametrize(("encoding", "line"), [
    ("gbk", "你好"), ("big5", "繁中"), ("shift_jis", "日本語"),
    ("utf-16-le", "字幕"), ("utf-16-be", "字幕"),
])
def test_short_untagged_subtitles(gallery, encoding, line):
    client, root, _ = gallery
    (root / "X.mkv").touch()
    (root / "X.srt").write_bytes(CUE.replace("Hello", line).encode(encoding))
    params = {"path": str(root / "X.mkv"), "name": ".srt"}
    assert client.get(TRACK, params=params).text.endswith("\n" + line + "\n")


def test_legacy_windows_double_carriage_returns_do_not_erase_cues(gallery):
    client, root, _ = gallery
    (root / "X.mkv").touch()
    (root / "X.srt").write_bytes(CUE.replace("\n", "\r\r\n").encode())
    params = {"path": str(root / "X.mkv"), "name": ".srt"}
    assert client.get(TRACK, params=params).text.endswith("\nHello\n")


def test_resolved_video_must_still_be_in_gallery(gallery):
    client, root, _ = gallery
    outside = root.parent / "other"
    outside.mkdir()
    (outside / "X.mkv").touch()
    (outside / "X.srt").write_text(CUE)
    try:
        (root / "alias").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks requires Windows developer mode")
    params = {"path": str(root / "alias" / "X.mkv"), "name": ".srt"}
    assert client.get(LIST, params=params).status_code == 403
    assert client.get(TRACK, params=params).status_code == 403

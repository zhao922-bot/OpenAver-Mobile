"""No real gallery or storage provider is needed for subtitle move tests."""

import os
from pathlib import Path

import pytest

from core import android_storage, organizer, rename_shared
from core.database import Video
from core.path_utils import to_file_uri
from core.rename_normalizer import build_rename_plan, execute_rename_plan


def _files(folder, *names):
    for name in names:
        (folder / name).write_bytes(name.encode("utf-8"))


def _plan(folder, names=("X.mp4",)):
    videos = [Video(path=to_file_uri(str(folder / name)), number="ABC-123") for name in names]
    return build_rename_plan(
        videos, config={"scraper": {"video_extensions": [".mp4"]}},
        stem_overrides={video.path: f"Renamed-{i}" for i, video in enumerate(videos)},
    )


def test_organizer_moves_only_own_subtitles_and_preserves_longer_siblings(tmp_path):
    own = ["X.srt", "X.cht.srt", "X.ja.ass", "X.SSA"]
    others = ["X.2.mp4", "X.2.srt", "X.2.cht.srt", "X.en.mkv", "X.en.srt", "X.en.ja.ass"]
    _files(tmp_path, "X.mp4", *own, *others)
    result = organizer.organize_file(
        str(tmp_path / "X.mp4"), {"number": "ABC-123", "title": "Title"},
        {"create_folder": False, "filename_format": "{num}", "create_nfo": False},
    )
    assert result["success"]
    for name in others:
        assert (tmp_path / name).read_bytes() == name.encode()
    for name in own:
        assert (tmp_path / ("ABC-123" + name[1:])).read_bytes() == name.encode()


def test_preview_each_part_claims_its_own_subtitles_even_when_siblings_are_not_indexed(tmp_path):
    _files(tmp_path, "X.mp4", "X.srt", "x.cht.SRT", "X.en.mkv", "X.en.srt",
           "X.2.mp4", "X.2.srt", "X.2.ja.ass", "X.2.3.mp4", "X.2.3.en.srt",
           "X-CD3.mkv", "X-CD3.ssa", "X-CD3.zh.vtt")
    plan = _plan(tmp_path, ["X.mp4", "X.2.mp4"])
    assert plan["summary"]["conflicts"] == 0
    subtitles = {
        item["old_name"]: {op["old_name"]: op["new_name"] for op in item["operations"] if op["kind"] == "subtitle"}
        for item in plan["items"]
    }
    assert subtitles == {
        "X.mp4": {"X.srt": "Renamed-0.srt", "x.cht.SRT": "Renamed-0.cht.SRT"},
        "X.2.mp4": {"X.2.srt": "Renamed-1.srt", "X.2.ja.ass": "Renamed-1.ja.ass"},
    }


def test_broken_target_link_blocks_rename_and_source_links_are_never_moved(tmp_path):
    _files(tmp_path, "X.mp4", "X.srt", "other.srt")
    try:
        (tmp_path / "X.ja.srt").symlink_to(tmp_path / "other.srt")
        (tmp_path / "Renamed-0.srt").symlink_to(tmp_path / "missing.srt")
    except OSError:
        pytest.skip("creating symlinks requires Windows developer mode")
    item = _plan(tmp_path)["items"][0]
    assert item["status"] == "conflict"
    assert "X.ja.srt" not in {op["old_name"] for op in item["operations"]}
    assert {Path(p).name for p in organizer.find_subtitle_files(str(tmp_path / "X.mp4"))} == {"X.srt"}


def test_repaired_path_matches_actual_or_expected_stem_without_claiming_same_id_subtitles(tmp_path):
    _files(tmp_path, "ABC-123 shorter.mp4", "ABC-123 shorter.cht.srt",
           "ABC-123 original long title.srt", "ABC-123 different.ja.srt")
    item = _plan(tmp_path, ["ABC-123 original long title.mp4"])["items"][0]
    assert item["recovered_missing_source"]
    assert {op["old_name"] for op in item["operations"] if op["kind"] == "subtitle"} == {
        "ABC-123 shorter.cht.srt", "ABC-123 original long title.srt",
    }


def test_conflicting_target_blocks_preview_and_a_late_conflict_rolls_back_the_group(tmp_path):
    _files(tmp_path, "X.mp4", "X.srt", "X.cht.srt")
    ready = _plan(tmp_path)
    _files(tmp_path, "Renamed-0.srt")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert _plan(tmp_path)["summary"]["conflicts"] == 1
    result = execute_rename_plan(ready, object(), manifest_dir=tmp_path / "manifests")
    assert not result["success"] and result["rollback_ok"]
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before


@pytest.mark.parametrize("same_folder", [True, False])
def test_late_subtitle_conflict_never_overwrites_on_posix(tmp_path, monkeypatch, same_folder):
    # Model a stale exists() result and the POSIX rename semantics on every host.
    destination = tmp_path if same_folder else tmp_path / "destination"
    destination.mkdir(exist_ok=True)
    source = tmp_path / "X.cht.srt"
    target = destination / "Y.cht.srt"
    source.write_bytes(b"source")
    target.write_bytes(b"new arrival")
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda path: False if path == target else real_exists(path))
    monkeypatch.setattr(os, "rename", os.replace)
    move = rename_shared._rename_file if same_folder else rename_shared._move_file
    with pytest.raises(FileExistsError):
        move(str(source), str(target))
    assert target.read_bytes() == b"new arrival" and source.read_bytes() == b"source"


@pytest.mark.parametrize("same_folder", [True, False])
def test_subtitle_saf_conflict_keeps_both_files(tmp_path, monkeypatch, same_folder):
    destination = tmp_path if same_folder else tmp_path / "destination"
    destination.mkdir(exist_ok=True)
    source = tmp_path / "X.srt"
    target = destination / "Y.srt"
    source.write_bytes(b"source")

    def denied(*args):
        raise PermissionError("use document tree")

    def provider(src, dst):
        Path(dst).write_bytes(b"other")
        raise android_storage.AndroidStorageWriteError("target_exists")

    monkeypatch.setattr(os, "open", denied)
    monkeypatch.setattr(android_storage, "move_via_saf", provider)
    move = rename_shared._rename_file if same_folder else rename_shared._move_file
    with pytest.raises(FileExistsError):
        move(str(source), str(target))
    assert target.read_bytes() == b"other" and source.read_bytes() == b"source"

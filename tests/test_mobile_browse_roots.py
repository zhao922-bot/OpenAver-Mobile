"""Regression coverage for Android's unlistable /storage/emulated parent."""

from types import SimpleNamespace

import pytest

from core import android_storage
from web.routers import scanner


@pytest.fixture
def volumes(monkeypatch, tmp_path):
    primary = tmp_path / "emulated" / "0"
    card = tmp_path / "1234-ABCD"
    primary.mkdir(parents=True)
    (card / "Movies").mkdir(parents=True)
    pairs = [["Phone", str(primary)], ["SD card", str(card)]]
    monkeypatch.setattr(android_storage, "_bridge", lambda: SimpleNamespace(
        browseRoots=lambda: pairs,
    ))
    monkeypatch.setattr(scanner, "load_config", lambda: {})
    monkeypatch.setattr(scanner, "_browse_start_dir", lambda _: str(primary))
    return primary, card, pairs


def test_android_browser_lists_mounted_volumes_and_never_selects_virtual_root(volumes):
    primary, card, _ = volumes
    for path in (None, "", "/storage", "/storage/emulated"):
        result = scanner.browse_dir(path=path, expand="videos")
        assert result == {
            "current_path": "", "parent_path": None, "files": [],
            "entries": [
                {"name": "Phone", "path": str(primary)},
                {"name": "SD card", "path": str(card)},
            ],
        }


def test_storage_root_parent_returns_to_picker_not_restricted_system_dir(volumes):
    primary, card, _ = volumes
    for volume in (primary, card):
        result = scanner.browse_dir(path=str(volume), expand=None)
        assert result["current_path"] == str(volume)
        assert result["parent_path"] == ""
    child = scanner.browse_dir(path=str(card / "Movies"), expand=None)
    assert child["parent_path"] == str(card)


def test_removal_reloads_volumes_and_single_volume_opens_directly(volumes):
    primary, _, pairs = volumes
    pairs.pop()
    result = scanner.browse_dir(path=None, expand=None)
    assert result["current_path"] == str(primary)
    assert result["parent_path"] is None
    assert [r["name"] for r in scanner.browse_dir(path="", expand=None)["entries"]] == ["Phone"]


def test_unavailable_android_bridge_keeps_original_picker(volumes, monkeypatch):
    primary, _, _ = volumes
    monkeypatch.setattr(android_storage, "_bridge", lambda: None)
    result = scanner.browse_dir(path=None, expand=None)
    assert result["current_path"] == str(primary)

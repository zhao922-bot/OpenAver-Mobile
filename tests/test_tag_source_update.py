"""Tag source availability for metadata backfill and single-item rescrape."""
from __future__ import annotations

import pytest

from core.element_sources import element_sources


def available_tags(config, sites=None):
    shell = {"available": True, "sites": sites}
    return {item["id"] for item in element_sources(config, shell)["tags"]}


@pytest.mark.parametrize("source", ["javlibrary", "jable", "fc-javten"])
def test_tag_sources_require_the_shell_to_support_a_manual_site(source):
    assert source in available_tags({}, [source])
    assert source not in available_tags({}, [])


def test_disabled_tag_source_is_not_selectable():
    assert "javbus" not in available_tags({"sources": [{"id": "javbus", "enabled": False}]})


def test_tag_sources_use_request_snapshot_without_loading_disk_config(monkeypatch):
    from types import SimpleNamespace
    from core.custom_source import registry, state

    def unexpected_read():
        raise AssertionError("source validation should not load a second config")

    spec = SimpleNamespace(name="Demo", fetch="http", fields=[SimpleNamespace(name="tags")])
    loaded = registry.LoadedSource("demo", spec, None, "current")
    monkeypatch.setattr(registry, "load_all", lambda: [loaded])
    monkeypatch.setattr(state, "load_config", unexpected_read)

    assert "jable" in available_tags({})
    assert "custom:demo" not in available_tags({})
    entry = {"status": "passed", "enabled": True, "sha256": "current"}
    config = {"custom_sources": {"demo": entry}}
    assert "custom:demo" in available_tags(config)
    entry["enabled"] = False
    assert "custom:demo" not in available_tags(config)

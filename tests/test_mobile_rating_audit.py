"""Only synthetic local files. No library DB, storage bridge or network."""

import json
import os
from pathlib import Path
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _config(*dirs):
    return {"gallery": {"directories": list(dirs)}}


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<movie>" + content + "</movie>", encoding="utf-8")
    return path


def _scan(config):
    from core.mobile_rating_audit import audit_ratings

    events = list(audit_ratings(config))
    assert events[-1]["type"] == "done"
    rows = [row for event in events for row in event["items"]]
    return events[-1], {Path(r["path"]).name: r for r in rows}


def test_only_scale_violations_and_explicit_javlibrary_review_are_listed(tmp_path):
    library = tmp_path / "media"
    site = "<website>https://www.javlibrary.com/ja/?v=javabc123</website>"
    _write(library / "nested" / "source.NFO", site + "<rating>16.4</rating><userrating>20</userrating>")
    _write(library / "other.nfo", "<website>https://javdb.com/v/abc</website><rating>12</rating>")
    _write(library / "unknown.nfo", "<rating>10.01</rating>")
    _write(library / "edge.nfo", site + "<rating>10.0</rating>")
    _write(library / "named.nfo", '<rating source="JavLibrary">8.4</rating>')
    _write(library / "user.nfo", site + "<userrating>19</userrating>")
    _write(library / "ordinary.nfo", "<rating>8</rating><userrating>16</userrating>")
    _write(library / "dupe.nfo", site + "<rating>13</rating><rating>11</rating>")
    _write(library / "user-tag.nfo", site + '<rating name="user">18</rating>')
    _write(library / "custom-scale.nfo", site + '<rating max="100">91</rating>')
    _write(library / "custom.nfo", '<ratings><rating name="user" max="10"><value>13</value></rating></ratings>')
    _write(library / "ignored.xml", site + "<rating>19</rating>")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in library.rglob("*") if p.is_file()}
    done, rows = _scan(_config(str(library)))
    assert (done["over_limit"], done["uncertain"]) == (3, 2)
    assert set(rows) == {"source.NFO", "other.nfo", "unknown.nfo", "edge.nfo", "named.nfo"}
    assert rows["source.NFO"] == {
        "path": "media/nested/source.NFO", "rating": "16.4", "kind": "over_limit",
        "source": "javlibrary_site",
    }
    assert rows["other.nfo"]["source"] == "other_site"
    assert rows["unknown.nfo"]["source"] == "unknown"
    assert rows["edge.nfo"]["kind"] == rows["named.nfo"]["kind"] == "uncertain"
    assert rows["named.nfo"]["source"] == "javlibrary"
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in library.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("website", [
    "https://javlibrary.com.invalid/ja/?v=javabc",
    "https://javlibrary.com@example.invalid/ja/?v=javabc",
    "https://example.invalid/?site=javlibrary.com",
    "https://www.javlibrary.com/ja/vl_searchbyid.php?keyword=abc",
    "https://www.javlibrary.com/ja/?v=",
    "http://[invalid",
    "javlibrary",
    "",
])
def test_never_guess_from_filename_text_or_ambiguous_links(tmp_path, website):
    _write(tmp_path / "javlibrary.nfo",
           f"<website>{website}</website><plot>JavLibrary</plot><rating>9</rating>")
    _write(tmp_path / "mixed.nfo",
           '<website>https://javlibrary.com/ja/?v=jav123</website><rating source="imdb">9</rating>')
    _write(tmp_path / "duplicate.nfo",
           '<website>https://javlibrary.com/ja/?v=jav123</website><website>https://javdb.com/v/x</website><rating>9</rating>')
    assert _scan(_config(str(tmp_path)))[1] == {}


def test_malformed_inputs_xml_entities_and_size_limit_are_skipped(tmp_path):
    from core import mobile_rating_audit as audit

    (tmp_path / "bad.nfo").write_bytes(b"<movie><rating>20")
    (tmp_path / "large.nfo").write_bytes(b"<movie><rating>18</rating>" + b" " * audit.MAX_NFO_BYTES + b"</movie>")
    xml = '<!DOCTYPE movie [<!ENTITY rating "18">]><movie><rating>&rating;</rating></movie>'
    for encoding in ("utf-8", "utf-16"):
        (tmp_path / f"{encoding}.nfo").write_bytes(xml.encode(encoding))
    for index, value in enumerate(("inf", "nan", "1e1000", "16 / 20", "-1", "")):
        _write(tmp_path / f"{index}.nfo", f"<rating>{value}</rating>")
    _write(tmp_path / "ok.nfo", "<rating>11.9</rating>")
    done, rows = _scan(_config(str(tmp_path)))
    assert done["skipped"] >= 4
    assert set(rows) == {"ok.nfo"}


def test_only_local_configured_roots_including_readonly_output_and_saf_aliases(tmp_path):
    source, output = tmp_path / "local", tmp_path / "nfo output"
    _write(source / "nested" / "a.nfo", "<rating>16.5</rating>")
    _write(output / "b.nfo.xml", "<rating>17.0</rating>")
    _write(output / "c.nfo (2).xml", "<rating>13.0</rating>")
    _write(tmp_path / "outside.nfo", "<rating>19</rating>")
    config = _config({"path": str(source), "readonly": True, "output_path": output.as_uri()},
                     str(source / "nested"), str(source), str(source / ".."),
                     ".", "file:///", "https://example.invalid", "smb://invalid/share")
    config["scraper"] = {"external_manager": "jellyfin"}
    done, rows = _scan(config)
    assert done["over_limit"] == 3
    assert done["skipped"] >= 5
    assert set(rows) == {"a.nfo", "b.nfo.xml", "c.nfo (2).xml"}
    assert str(tmp_path) not in json.dumps(rows)


def test_ignore_symlinks_and_linked_roots(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    outside = _write(tmp_path / "outside" / "private.nfo", "<rating>19</rating>")
    try:
        (source / "escape.nfo").symlink_to(outside)
        (source / "linked").symlink_to(outside.parent, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks requires OS privileges")
    assert _scan(_config(str(source), str(source / "linked")))[1] == {}


def test_explicit_site_scores_override_a_mixed_page_and_unknown_personal_labels(tmp_path):
    page = "<website>https://javlibrary.com/ja/?v=jav123</website>"
    _write(tmp_path / "label.nfo", page + '<rating source="JavDB">14</rating>')
    _write(tmp_path / "normal.nfo", page + '<rating name="DMM">9</rating>')
    _write(tmp_path / "ambiguous.nfo", page + '<rating name="JavDB" source="JavLibrary">16</rating>')
    _write(tmp_path / "personal.nfo", page + '<rating name="personal">15</rating>')
    _, rows = _scan(_config(str(tmp_path)))
    assert set(rows) == {"label.nfo"}
    assert rows["label.nfo"]["source"] == "other"


def test_check_open_handle_and_parent_directory_before_read(tmp_path, monkeypatch):
    from core import mobile_rating_audit as audit

    root = tmp_path / "root"
    file = _write(root / "movie.nfo", "<rating>7.4</rating>")
    outside = _write(tmp_path / "elsewhere" / "movie.nfo", "<rating>19</rating>")
    try:
        (root / "hard.nfo").hardlink_to(outside)
    except OSError:
        pytest.skip("Hard links unsupported")
    assert _scan(_config(str(root)))[1] == {}
    (root / "hard.nfo").unlink()
    original_open = os.open

    def replace(path, *args, **kwargs):
        return original_open(outside if path == file else path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", replace)
        assert _scan(_config(str(root)))[1] == {}
    # The directory itself can be replaced after enumeration, before lstat.
    try:
        (tmp_path / "replaced").symlink_to(outside.parent, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks requires OS privileges")
    with pytest.raises((ValueError, OSError)):
        audit._inspect(tmp_path / "replaced" / outside.name)


def test_app_managed_readonly_outputs_dont_create_database_or_output_dirs(tmp_path, monkeypatch):
    from core import mobile_rating_audit as audit
    from core.readonly_paths import _derive_source_name

    root = tmp_path / "media"
    root.mkdir()
    target = tmp_path / "private"
    monkeypatch.setattr(audit, "get_data_root", lambda: target)
    config = _config({"path": str(root), "readonly": True})
    assert _scan(config)[1] == {}
    assert not target.exists()
    _write(target / "lib" / _derive_source_name(str(root)) / "generated.nfo", "<rating>11.7</rating>")
    _write(target / "lib" / "not-in-config" / "unknown.nfo", "<rating>12</rating>")
    assert set(_scan(config)[1]) == {"generated.nfo"}
    assert not (target / "openaver.db").exists()


def test_bounded_progress_and_cancel(tmp_path):
    from core.mobile_rating_audit import audit_ratings

    for n in range(140):
        _write(tmp_path / f"{n}.nfo", "<rating>14</rating>")
    stop = Event()
    events = audit_ratings(_config(str(tmp_path)), should_cancel=stop.is_set)
    progress = next(e for e in events if e["items"])
    assert progress["type"] == "progress"
    assert 0 < progress["checked"] < 140
    stop.set()
    assert list(events) == []
    assert list(audit_ratings(_config(str(tmp_path)), should_cancel=stop.is_set)) == []


def test_loopback_post_only_never_accepts_a_user_supplied_scan_path(tmp_path, monkeypatch):
    from web.routers import scanner

    source = tmp_path / "source"
    _write(source / "entry.nfo", "<rating>13</rating><plot>SECRET</plot>")
    _write(tmp_path / "outside.nfo", "<rating>18</rating>")
    monkeypatch.setattr(scanner, "load_config", lambda: _config(str(source)))
    app = FastAPI()
    app.include_router(scanner.router)
    route = "/api/gallery/rating-audit"
    with TestClient(app, client=("192.0.2.1", 80)) as client:
        assert client.post(route).status_code == 403
    with TestClient(app, client=("127.0.0.1", 80)) as client:
        assert client.get(route).status_code == 405
        response = client.post(route, params={"path": str(tmp_path)}, json={"path": str(tmp_path)})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "entry.nfo" in response.text and "outside.nfo" not in response.text and "SECRET" not in response.text
    events = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
    assert events[-1]["type"] == "done" and events[-1]["over_limit"] == 1

"""The title preview and multipart translations use only synthetic local media."""

import json
import xml.etree.ElementTree as ET
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from core.plot_writeback import read_nfo_plots
from web.routers import scanner, translate


TITLE = "小さな港町の冒険 第3話"
GOOD = "小港镇的冒险 第3集"
JP = "兄妹は海辺の町を訪れます。"
ZH = "兄妹俩来到海边的小镇。"
SECOND = "二人は灯台に登りました。"
SECOND_ZH = "两人登上了灯塔。"


def drain(events):
    return [json.loads(row[6:]) for row in events if row.startswith("data: ")]


@pytest.fixture()
def library(tmp_path, monkeypatch):
    db = tmp_path / "library.db"
    init_db(db)
    repo = VideoRepository(db)
    calls = []
    config = {"general": {"locale": "zh-CN"}, "gallery": {"directories": [str(tmp_path)]},
              "translate": {"enabled": True}}
    monkeypatch.setattr(scanner, "load_config", lambda: config)
    monkeypatch.setattr(scanner, "get_db_path", lambda: db)

    class Model:
        async def translate_or_raise(self, title, context):
            calls.append(("title", title))
            assert title == TITLE
            return GOOD

        async def translate_plot_or_raise(self, text, context):
            calls.append(("plot", text))
            return {JP: ZH, SECOND: SECOND_ZH}[text]

    monkeypatch.setattr(translate, "get_translate_service", Model)

    def add(stem, title=TITLE, number="SYN-123", original=""):
        media = tmp_path / (stem + ".mp4")
        media.write_bytes(b"fixture")
        uri = to_file_uri(str(media))
        repo.upsert(Video(path=uri, number=number, title=title, original_title=original))
        return uri

    return add, repo, calls, config


def sidecar(folder, name, plot=JP, number="SYN-123"):
    path = folder / (name + ".nfo")
    path.write_text(
        f"<movie><num>{number}</num><title>{TITLE}</title><plot>{plot}</plot>"
        f"<originalplot>{plot}</originalplot><tag>Keep</tag></movie>", encoding="utf-8",
    )
    return path


def test_preview_counts_logical_titles_without_reading_sidecars_or_calling_ai(library, tmp_path, monkeypatch):
    add, repo, calls, _ = library
    add("SYN-123-CD1")
    add("SYN-123-CD2")
    add("SYN-124", "这是已有中文标题", "SYN-124", TITLE)
    add("SYN-125", "  ", "SYN-125")
    add("SYN-126", "A new title", "SYN-126")
    monkeypatch.setattr(translate, "get_translate_service", lambda: pytest.fail("preview called AI"))
    monkeypatch.setattr(scanner, "check_missing", lambda: pytest.fail("should not scan sidecars"))
    data = scanner.title_translation_preview()["data"]
    assert data["untranslated_titles"] == 2
    assert data["matched_titles"] == 1 and data["empty_titles"] == 1
    assert data["multipart_titles"] == 1
    assert len(data["scope_id"]) == 64
    assert TITLE not in str(data) and "SYN-123" not in str(data) and str(tmp_path) not in str(data)
    assert len(repo.get_all()) == 5 and not calls and not list(tmp_path.glob("*.nfo"))


@pytest.mark.parametrize("change", ["edit", "language", "addition", "new_part", "original"])
def test_title_preview_stops_before_inference_on_edits_or_a_changed_selection(library, tmp_path, monkeypatch, change):
    add, repo, calls, config = library
    path = add("SYN-123-CD1")
    first = scanner.title_translation_preview()["data"]
    assert scanner.title_translation_preview()["data"] == first
    if change == "language":
        config["general"]["locale"] = "en"
    elif change == "edit":
        add("SYN-123-CD1", "別の題名です")
    elif change == "addition":
        add("SYN-124", number="SYN-124")
    elif change == "new_part":
        add("SYN-123-CD2")
    else:
        add("SYN-123-CD1", original="保存してある原題です")
    monkeypatch.setattr(translate, "get_translate_service", lambda: pytest.fail("stale scope called AI"))
    events = drain(scanner._title_backfill_generator(Event(), library_scope=first["scope_id"]))
    assert events[-1]["type"] == "error" and events[-1]["code"] == "scope_changed"
    assert ("Review" if change == "language" else "重新") in events[-1]["message"]
    assert not calls and repo.get_by_path(path).title != GOOD and not list(tmp_path.glob("*.nfo"))


def test_title_preview_http_contract_and_empty_library(library, tmp_path):
    add, repo, calls, _ = library
    app = FastAPI()
    app.include_router(scanner.router)
    with TestClient(app) as client:
        url = "/api/gallery/title-translation-preview"
        assert client.get(url).json()["data"]["untranslated_titles"] == 0
        path = add("SYN-123")
        preview = client.get(url).json()["data"]
        assert preview["untranslated_titles"] == 1 and not calls
        assert client.post("/api/gallery/backfill-titles", json={"scope_id": "bad"}).status_code == 422
        assert not calls
        result = client.post("/api/gallery/backfill-titles", json={"scope_id": preview["scope_id"]})
        assert result.status_code == 200
        assert drain(result.text.splitlines())[-1]["summary"]["success"] == 1
        assert calls == [("title", TITLE)]
        assert repo.get_by_path(path).title == GOOD
        assert ET.parse(tmp_path / "SYN-123.nfo").findtext("originaltitle") == TITLE
        assert client.get(url).json()["data"]["untranslated_titles"] == 0


@pytest.mark.parametrize("layout", ["shared", "same", "different"])
def test_multipart_translation_uses_one_title_and_one_call_per_distinct_plot(library, tmp_path, layout):
    add, repo, calls, _ = library
    paths = [add("SYN-123-CD1"), add("SYN-123-CD2")]
    if layout == "shared":
        files = [sidecar(tmp_path, "SYN-123")]
    else:
        files = [sidecar(tmp_path, "SYN-123-CD1"),
                 sidecar(tmp_path, "SYN-123-CD2", SECOND if layout == "different" else JP)]
    plots = scanner.plot_translation_preview()["data"]
    assert plots["untranslated_plots"] == (2 if layout == "different" else 1)
    titles = scanner.title_translation_preview()["data"]
    assert titles["untranslated_titles"] == titles["multipart_titles"] == 1
    assert not calls
    events = drain(scanner._title_backfill_generator(Event(), library_scope=titles["scope_id"]))
    assert events[-1]["summary"]["success"] == 1
    assert next(e for e in events if e["type"] == "result-item")["updated_member_count"] == 2
    assert calls == [("title", TITLE)]
    assert set(tmp_path.glob("*.nfo")) == set(files)
    events = drain(scanner._plot_backfill_generator(Event(), library_scope=plots["scope_id"]))
    assert events[-1]["summary"]["success"] == plots["untranslated_plots"]
    assert sorted(calls[1:]) == sorted([("plot", JP)] + ([("plot", SECOND)] if layout == "different" else []))
    assert sum(e["updated_nfo_count"] for e in events if e["type"] == "result-item") == len(files)
    for path in paths:
        row = repo.get_by_path(path)
        assert row.title == GOOD and row.original_title == TITLE
    for i, file in enumerate(files):
        doc = ET.parse(file)
        assert GOOD in doc.findtext("title") and doc.findtext("originaltitle") == TITLE
        assert doc.findtext("tag") == "Keep"
        expected = (SECOND_ZH, SECOND) if i and layout == "different" else (ZH, JP)
        assert read_nfo_plots(file) == expected
    assert scanner.title_translation_preview()["data"]["untranslated_titles"] == 0
    assert scanner.plot_translation_preview()["data"]["untranslated_plots"] == 0


@pytest.mark.parametrize("reason", ["standalone", "number", "single_part", "duplicate_part"])
def test_multipart_must_not_adopt_an_ambiguous_or_foreign_sidecar(library, tmp_path, reason):
    add, _, calls, _ = library
    add("SYN-123-CD1")
    if reason != "single_part":
        add("SYN-123-CD2")
    if reason == "standalone":
        (tmp_path / "SYN-123.mkv").write_bytes(b"another edition")
    if reason == "duplicate_part":
        add("SYN-123-pt1")
    nfo = sidecar(tmp_path, "SYN-123", number="SYN-999" if reason == "number" else "SYN-123")
    before = nfo.read_bytes()
    assert scanner.plot_translation_preview()["data"]["untranslated_plots"] == 0
    assert not calls
    drain(scanner._title_backfill_generator(Event()))
    assert nfo.read_bytes() == before

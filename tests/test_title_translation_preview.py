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


def _set_element(file, field, text):
    doc = ET.parse(file)
    elem = doc.find(field)
    if elem is None:
        elem = ET.SubElement(doc.getroot(), field)
    elem.text = text
    doc.write(file, encoding="utf-8")


@pytest.mark.parametrize("shared", [True, False])
def test_title_batch_never_replaces_a_protected_member(library, tmp_path, shared):
    add, repo, calls, _ = library
    first = add("SYN-123-CD1", title="手动确认的小镇故事", original=TITLE)
    second = add("SYN-123-CD2")
    protected = sidecar(tmp_path, "SYN-123" if shared else "SYN-123-CD1")
    _set_element(protected, "title", "手动确认的小镇故事")
    _set_element(protected, "originaltitle", TITLE)
    before = protected.read_bytes()
    if not shared:
        sidecar(tmp_path, "SYN-123-CD2")
    events = drain(scanner._title_backfill_generator(Event()))
    assert protected.read_bytes() == before
    assert repo.get_by_path(first).title == "手动确认的小镇故事"
    if shared:
        assert not calls and events[-1]["summary"]["failed"] == 1
        assert repo.get_by_path(second).title == TITLE
    else:
        result = next(e for e in events if e["type"] == "result-item")
        assert result["updated_member_count"] == 1 and result["member_paths"] == [second]
        assert repo.get_by_path(second).title == GOOD


@pytest.mark.parametrize("field", ["title", "originaltitle", "num", "new_file", "tag"])
def test_title_batch_checks_disk_again_and_preserves_unrelated_changes(
    library, tmp_path, monkeypatch, field,
):
    add, repo, _, _ = library
    path = add("SYN-123")
    target = tmp_path / "SYN-123.nfo"
    if field != "new_file":
        sidecar(tmp_path, "SYN-123")

    class Late:
        async def translate_or_raise(self, title, context):
            if field == "new_file":
                sidecar(tmp_path, "SYN-123")
            _set_element(target, "title" if field == "new_file" else field,
                         "SYN-777" if field == "num" else "外部编辑")
            return GOOD

    monkeypatch.setattr(translate, "get_translate_service", Late)
    summary = drain(scanner._title_backfill_generator(Event()))[-1]["summary"]
    assert ("SYN-777" if field == "num" else "外部编辑") in target.read_text(encoding="utf-8")
    assert summary["success"] == int(field == "tag")
    assert repo.get_by_path(path).title == (GOOD if field == "tag" else TITLE)


@pytest.mark.parametrize("problem", ["parse", "write", "database", "create"])
def test_group_write_preflights_and_rolls_back(library, tmp_path, monkeypatch, problem):
    from core import title_writeback

    add, repo, calls, _ = library
    media = [add(f"SYN-123-CD{i}") for i in (1, 2)]
    if problem != "create":
        first = sidecar(tmp_path, "SYN-123-CD1")
    else:
        first = tmp_path / "SYN-123-CD1.nfo"
    second = sidecar(tmp_path, "SYN-123-CD2")
    if problem == "parse":
        second.write_bytes(b"malformed")
    elif problem in ("write", "create"):
        real_write = title_writeback.rewrite_nfo_titles

        def fail_second(path, **kwargs):
            if path == second:
                raise OSError("write refused")
            return real_write(path, **kwargs)

        monkeypatch.setattr(title_writeback, "rewrite_nfo_titles", fail_second)
    else:
        from contextlib import closing
        with closing(repo._get_connection()) as db:
            db.execute("CREATE TRIGGER fail_second BEFORE UPDATE OF title ON videos "
                       "WHEN OLD.path LIKE '%CD2.mp4' BEGIN SELECT RAISE(ABORT, 'db'); END")
            db.commit()
    before = {p: p.read_bytes() for p in tmp_path.glob("*.nfo")}
    summary = drain(scanner._title_backfill_generator(Event()))[-1]["summary"]
    assert summary["failed"] == 1
    if problem == "parse":
        assert not calls
    assert {p: p.read_bytes() for p in tmp_path.glob("*.nfo")} == before
    assert all(repo.get_by_path(p).title == TITLE for p in media)


@pytest.mark.parametrize("field", ["num", "uniqueid", "id"])
def test_exact_stem_cannot_override_a_contradictory_catalogue_id(library, tmp_path, field):
    add, repo, calls, _ = library
    path = add("SYN-123")
    nfo = sidecar(tmp_path, "SYN-123")
    doc = ET.parse(nfo)
    elem = doc.find("num")
    elem.tag, elem.text = field, "SYN-777"
    if field == "uniqueid":
        elem.set("type", "num")
    doc.write(nfo, encoding="utf-8")
    before = nfo.read_bytes()
    assert scanner.plot_translation_preview()["data"]["untranslated_plots"] == 0
    summary = drain(scanner._title_backfill_generator(Event()))[-1]["summary"]
    assert summary["failed"] == 1 and not calls
    assert before == nfo.read_bytes() and repo.get_by_path(path).title == TITLE



@pytest.mark.parametrize("failure", ["late_number", "late_edit", "write", "database"])
def test_plot_targets_commit_together_and_recheck_identity(library, tmp_path, monkeypatch, failure):
    from contextlib import closing

    add, repo, _, _ = library
    paths = [add(f"SYN-123-CD{i}") for i in (1, 2)]
    first, second = [sidecar(tmp_path, f"SYN-123-CD{i}") for i in (1, 2)]
    before = first.read_bytes()
    other = second.read_bytes()
    if failure == "database":
        with closing(repo._get_connection()) as db:
            db.execute("CREATE TRIGGER fail_mtime BEFORE UPDATE OF nfo_mtime ON videos "
                       "WHEN OLD.path LIKE '%CD2.mp4' BEGIN SELECT RAISE(ABORT, 'db'); END")
            db.commit()
    if failure == "write":
        from core import plot_writeback
        real = plot_writeback.rewrite_nfo_plot
        def fail(path, **kwargs):
            if str(path) == str(second):
                raise OSError("read only")
            return real(path, **kwargs)
        monkeypatch.setattr(plot_writeback, "rewrite_nfo_plot", fail)

    class Model:
        async def translate_plot_or_raise(self, source, context):
            if failure == "late_number":
                _set_element(second, "num", "SYN-777")
            if failure == "late_edit":
                _set_element(second, "plot", "手工订正")
            return ZH

    monkeypatch.setattr(translate, "get_translate_service", Model)
    plan = scanner.plot_translation_preview()["data"]
    result = drain(scanner._plot_backfill_generator(Event(), library_scope=plan["scope_id"]))
    assert result[-1]["summary"]["success"] == 0 and first.read_bytes() == before
    if failure.startswith("late_"):
        assert "SYN-777" in second.read_text(encoding="utf-8") or "手工订正" in second.read_text(encoding="utf-8")
    else:
        assert second.read_bytes() == other
    assert all(not repo.get_by_path(p).nfo_mtime for p in paths)



def test_existing_declines_are_flagged_for_review_but_never_overwritten(library, tmp_path):
    add, repo, calls, _ = library
    refusal = "谢谢你的信任。关于这份材料，我无法处理这项翻译请求。如果你有其他问题，可以继续告诉我。"
    add("SYN-123", title=refusal, original=TITLE)
    file = sidecar(tmp_path, "SYN-123")
    _set_element(file, "plot", refusal)
    _set_element(file, "title", refusal)
    _set_element(file, "originaltitle", TITLE)
    before = file.read_bytes()
    for kind in ("title", "plot"):
        data = getattr(scanner, f"{kind}_translation_preview")()["data"]
        assert data["review_numbers"] == ["SYN-123"] and data["review_count"] == 1
        assert refusal not in str(data) and str(tmp_path) not in str(data)
        assert data[f"untranslated_{kind}s"] == 0
        drain(getattr(scanner, f"_{kind}_backfill_generator")(Event(), library_scope=data["scope_id"]))
    assert file.read_bytes() == before and not calls


def test_conflicting_explicit_catalogue_fields_protect_scan_and_write(library, tmp_path):
    from core.gallery_scanner import VideoScanner

    add, repo, calls, _ = library
    uri = add("SYN-123")
    nfo = sidecar(tmp_path, "SYN-123")
    doc = ET.parse(nfo)
    ET.SubElement(doc.getroot(), "uniqueid", type="num").text = "OTHER-999"
    doc.write(nfo, encoding="utf-8")
    before = nfo.read_bytes()
    assert VideoScanner().parse_nfo(str(nfo)) is None
    assert scanner.plot_translation_preview()["data"]["untranslated_plots"] == 0
    summary = drain(scanner._title_backfill_generator(Event()))[-1]["summary"]
    assert summary["failed"] == 1 and not calls
    assert nfo.read_bytes() == before and repo.get_by_path(uri).title == TITLE


def test_unique_catalogue_id_beats_unrelated_site_id_when_scanning(tmp_path):
    from core.gallery_scanner import VideoScanner

    path = tmp_path / "clip.nfo"
    path.write_text("<movie><uniqueid type='num'>SYN-123</uniqueid>"
                    "<id>provider_lookup_key</id></movie>", encoding="utf-8")
    assert VideoScanner().parse_nfo(str(path)).num == "SYN-123"

@pytest.mark.parametrize("title", ["TST-105", "TST105-CD1.mp4", "[TST-105] [CD 1]", "ＴＳＴ－１０５", "FC2-PPV-1234567"])
def test_identifier_only_title_not_sent_even_if_forced(library, title, monkeypatch):
    add, _, calls, config = library
    monkeypatch.setattr(translate, "load_config", lambda: config)
    number = "FC2-PPV-1234567" if title.startswith("FC2") else "TST-105"
    add("TST-105", title, number)
    data = scanner.title_translation_preview()["data"]
    assert data["untranslated_titles"] == data["matched_titles"] == 0
    assert data["number_only_titles"] == 1
    assert data["number_only_numbers"] == [number]
    app = FastAPI()
    app.include_router(translate.router)
    with TestClient(app) as client:
        response = client.post("/api/translate", json={"text": title, "force": True, "number": number})
        assert response.json()["reason"] == "missing_title"
    assert not calls


def test_old_model_messages_and_wrong_prefix_are_review_only(library):
    add, _, calls, _ = library
    add("TST-101", "请提供您需要翻译的日文原文。", "TST-101", TITLE)
    add("TST-102", "XYZ-999 来自山上的信", "TST-102", TITLE)
    add("TST-103", "Apollo 13", "TST-103")
    data = scanner.title_translation_preview()["data"]
    assert data["review_numbers"] == ["TST-101", "TST-102"]
    assert data["untranslated_titles"] == 1
    assert not calls


def test_mobile_title_preview_separates_unsafe_targets_and_rechecks_scope(library, tmp_path):
    add, repo, calls, _ = library
    a = add("SYN-123")
    b = add("SYN-777", number="SYN-777")
    conflict = sidecar(tmp_path, "SYN-123", number="XYZ-999")
    before = conflict.read_bytes()
    plan = scanner.title_translation_preview(check_files=True)["data"]
    assert plan["untranslated_titles"] == 1
    assert plan["blocked_titles"] == 1 and plan["blocked_numbers"] == ["SYN-123"]
    assert not calls and conflict.read_bytes() == before
    conflict.unlink()
    events = drain(scanner._title_backfill_generator(
        Event(), library_scope=plan["scope_id"], check_files=True,
    ))
    assert events[-1]["code"] == "scope_changed"
    assert not calls and repo.get_by_path(a).title == repo.get_by_path(b).title == TITLE


def test_checked_title_preview_prioritizes_mismatched_nfo_over_identifier_only(library, tmp_path):
    add, _, calls, _ = library
    add("TST-105", "TST-105", "TST-105")
    add("TST-106", "TST-106", "TST-106")
    conflict = sidecar(tmp_path, "TST-106", number="XYZ-999")
    before = conflict.read_bytes()
    # The quick preview never needs to open media or NFO files.
    quick = scanner.title_translation_preview()["data"]
    assert quick["number_only_titles"] == 2 and quick["blocked_titles"] == 0
    checked = scanner.title_translation_preview(check_files=True)["data"]
    assert checked["number_only_numbers"] == ["TST-105"]
    assert checked["blocked_numbers"] == ["TST-106"]
    assert checked["blocked_titles"] == checked["number_only_titles"] == 1
    assert not checked["untranslated_titles"] and not calls
    assert conflict.read_bytes() == before

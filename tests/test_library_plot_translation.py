"""Whole-library plot translation should not depend on a scraper's saved batches."""

import json
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core import nfo_locator
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from core.plot_backfill import PlotBackfillCandidate, PlotTranslationBatch
from core.plot_writeback import read_nfo_plots
from core.title_language import is_untranslated_japanese_plot
from web.routers import scanner


JP = "ある朝、彼女は海辺の町に着きました。\n\nそこで小さな店を開きます。"
ZH = "一天早上，她来到海滨小镇。\n\n她在那里开了一家小店。"


@pytest.mark.parametrize("text", [
    "An English plot where じゅん visits a quiet town on summer vacation.",
    "故事发生在夏天，女主角是あかね。",
    "あかり讲述了小镇的故事。",
    "这是日本演员あおい的演出。",
    "這是日本演員あおい的演出。",
    "여름에 만난 あおい와의 추억을 다룬 영화입니다.",
    "海边的小镇・回忆录",
])
def test_one_name_or_punctuation_does_not_make_a_japanese_synopsis(text):
    assert not is_untranslated_japanese_plot(text, "zh-CN")


@pytest.mark.parametrize("text", [
    "音楽の日。", "目的地への旅。", "ミュージックビデオ", "ﾐｭｰｼﾞｯｸﾋﾞﾃﾞｵ",
    "彼女は家に帰りました。", "これは海辺の町の映画です。",
    "【公開記念】撮影時の裏話を初公開！ 2022年最新作品。",
])
def test_real_japanese_is_eligible_even_for_short_and_half_width_text(text):
    assert is_untranslated_japanese_plot(text, "zh-CN")


@pytest.fixture()
def library(tmp_path, monkeypatch):
    db = tmp_path / "gallery.db"
    init_db(db)
    repo = VideoRepository(db)
    config = {"general": {"locale": "zh-CN"}, "translate": {"enabled": True}}
    monkeypatch.setattr(scanner, "get_db_path", lambda: db)
    monkeypatch.setattr(scanner, "load_config", lambda: config)
    monkeypatch.setattr(scanner, "search_jav", lambda *a, **kw: pytest.fail("not a scrape"))
    monkeypatch.setattr(scanner, "get_javbus_lang", lambda: pytest.fail("not a scrape"))
    calls = []

    class Model:
        async def translate_plot_or_raise(self, text, context):
            calls.append((text, context["number"]))
            return self.reply(text, context["number"])

        def reply(self, text, number):
            return ZH

    model = Model()
    monkeypatch.setattr("web.routers.translate.get_translate_service", lambda: model)

    def add(name, plot=JP, original=None, number=None, *, saved=False, actors=()):
        video = tmp_path / f"{name}.mp4"
        video.write_bytes(b"video")
        uri = to_file_uri(str(video))
        row = Video(path=uri, number=number if number is not None else name,
                    title=name, actresses=list(actors), nfo_mtime=0)
        repo.upsert(row)
        path = video.with_suffix(".nfo")
        root = ET.fromstring("<movie><title>Title</title><tag>Existing</tag></movie>")
        if plot is not None:
            ET.SubElement(root, "plot").text = plot
        if original is not None:
            ET.SubElement(root, "originalplot").text = original
        path.write_bytes(ET.tostring(root, encoding="utf-8"))
        if saved:
            targets = ((str(path), (uri,)),)
            candidate = PlotBackfillCandidate(uri, row.number, name, (uri,), targets)
            PlotTranslationBatch(db).add(candidate, targets, plot)
        return path

    return add, config, model, calls


def preview():
    response = scanner.plot_translation_preview()
    assert response["success"], response
    return response["data"]


def run(plan, cancel=None):
    events = scanner._plot_backfill_generator(
        cancel or threading.Event(), library_scope=plan["scope_id"],
    )
    return [json.loads(line[6:]) for line in events if line.startswith("data: ")]


def test_library_includes_prior_backfills_imports_and_no_number_without_reading_batches(library, monkeypatch):
    add, _, _, calls = library
    files = [add("SYN-101", JP, JP, saved=True), add("SYN-102", JP, JP, saved=True),
             add("SYN-103"), add("unnumbered", number=""), add("SYN-104", None, JP)]
    old_glob = Path.glob

    def guard_glob(path, *args, **kwargs):
        assert path.name != "plot_translation_batches", "library scan should not enumerate old batches"
        return old_glob(path, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", guard_glob)
    plan = preview()
    assert "pending_plot_translations" not in plan
    assert plan["untranslated_plots"] == 5
    assert JP[:5] not in str(plan) and str(files[0]) not in str(plan)
    assert not calls
    events = run(plan)
    assert events[-1]["summary"]["success"] == 5
    assert sorted(calls) == [(JP, num) for num in ("", "SYN-101", "SYN-102", "SYN-103", "SYN-104")]
    for path in files:
        assert read_nfo_plots(path) == (ZH, JP)
        assert ET.parse(path).findtext("tag") == "Existing"
    done = preview()
    assert done["untranslated_plots"] == 0
    assert "pending_plot_translations" not in done
    assert run(done)[-1]["summary"]["success"] == 0
    assert len(calls) == 5


def test_only_untranslated_japanese_and_no_fabricated_sidecars(library):
    add, config, _, calls = library
    keep = [add("SYN-201", ZH, JP), add("SYN-202", ZH), add("SYN-203", "An English synopsis."),
            add("SYN-204", "これは手動で直した文章です。", JP),
            add("SYN-205", "小镇上的花子ちゃん开了一家店。", actors=("花子ちゃん",)),
            add("SYN-206", None, None), add("SYN-207", "一个夏天，两人相遇。", "原本的介绍。"),
            add("SYN-208", "한국어로 된 영화 소개입니다."), add("SYN-209", "")]
    broken = add("SYN-210")
    broken.write_bytes(b"<movie><plot>")
    missing = add("SYN-211")
    missing.unlink()
    before = {p: p.read_bytes() for p in [*keep, broken]}
    valid = add("SYN-212", JP, JP.replace("\n\n", ""))
    config["general"]["locale"] = "ja"
    assert preview()["untranslated_plots"] == 0
    config["general"]["locale"] = "zh-CN"
    plan = preview()
    assert plan["untranslated_plots"] == 1
    assert plan["empty_plots"] == 2 and plan["unavailable_nfos"] == 2
    assert plan["protected_plots"] == 3 and plan["other_plots"] == 4
    assert run(plan)[-1]["summary"]["success"] == 1
    assert len(calls) == 1 and calls[0][1] == "SYN-212"
    assert read_nfo_plots(valid) == (ZH, JP.replace("\n\n", ""))
    assert all(p.read_bytes() == old for p, old in before.items())
    assert not missing.exists()


def test_multifile_work_reuses_translation_only_for_matching_text(library):
    add, _, _, calls = library
    other = "町の人たちは初めて海へ出かけました。"
    a = add("SYN-301-CD1", number="SYN-301")
    b = add("SYN-301-CD2", JP, JP, number="SYN-301")
    c = add("SYN-301-CD3", other, None, number="SYN-301")
    plan = preview()
    assert plan["untranslated_plots"] == 2
    events = run(plan)
    assert events[-1]["summary"]["success"] == 2
    assert sorted(e["updated_nfo_count"] for e in events if e["type"] == "result-item") == [1, 2]
    assert {row[0] for row in calls} == {JP, other} and len(calls) == 2
    part = next(e for e in events if e.get("updated_nfo_count") == 1)
    assert part["file_path"].endswith("SYN-301-CD3.mp4")
    assert read_nfo_plots(a) == read_nfo_plots(b) == (ZH, JP)
    assert read_nfo_plots(c) == (ZH, other)


def test_failed_or_edited_plots_never_lose_original_and_retry_is_incremental(library):
    add, _, model, calls = library
    ok = add("SYN-401")
    bad = add("SYN-402")
    edited = add("SYN-403")
    original_reply = model.reply

    def reply(text, number):
        if number == "SYN-402":
            return "很抱歉，我无法翻译这段内容。"
        if number == "SYN-403":
            edited.write_text("<movie><plot>手动改过的内容</plot></movie>", encoding="utf-8")
        return ZH

    model.reply = reply
    summary = run(preview())[-1]["summary"]
    assert (summary["success"], summary["failed"], summary["skipped"]) == (1, 1, 1)
    assert summary["failed_items"][0]["number"] == "SYN-402"
    assert read_nfo_plots(ok) == (ZH, JP)
    assert read_nfo_plots(bad) == (JP, "")
    assert read_nfo_plots(edited) == ("手动改过的内容", "")
    model.reply = original_reply
    calls.clear()
    assert run(preview())[-1]["summary"]["success"] == 1
    assert calls == [(JP, "SYN-402")]


def test_preview_binds_sources_and_language_before_any_model_call(library):
    add, config, _, calls = library
    nfo = add("SYN-501")
    plan = preview()
    config["general"]["locale"] = "en"
    assert run(plan)[-1]["code"] == "scope_changed"
    config["general"]["locale"] = "zh-CN"
    nfo.write_text("<movie><plot>新しい物語をお届けします。</plot></movie>", encoding="utf-8")
    assert run(plan)[-1]["code"] == "scope_changed"
    assert not calls
    cancelled = threading.Event()
    cancelled.set()
    assert run(preview(), cancelled)[-1]["cancelled"]
    assert not calls


def test_previews_index_a_flat_library_once_and_refresh_its_contents(library, monkeypatch):
    add, _, _, calls = library
    for i in range(10):
        add(f"FLAT-{800+i}")
    files = []
    original = nfo_locator._list_nfos

    def track(folder):
        files.append(folder)
        return original(folder)

    monkeypatch.setattr(nfo_locator, "_list_nfos", track)
    first = preview()
    assert first["untranslated_plots"] == 10
    assert len(files) == 1
    add("FLAT-811")
    assert run(first)[-1]["code"] == "scope_changed"
    assert len(files) == 2 and not calls
    assert preview()["untranslated_plots"] == 11
    assert len(files) == 3


def test_plot_directory_index_keeps_ambiguity_and_exact_name_rules(tmp_path, monkeypatch):
    media = tmp_path / "Alpha.mp4"
    media.touch()
    exact = tmp_path / "Alpha.nfo"
    alternate = tmp_path / "alpha.nfo"
    seen = []
    entries = [alternate, tmp_path / "aLpHa.nfo"]

    def listing(folder):
        seen.append(folder)
        return entries.copy()

    monkeypatch.setattr(nfo_locator, "_list_nfos", listing)
    index = {}
    for _ in range(2):
        assert nfo_locator.writable_nfo(
            media, tmp_path, {".mp4"}, directory_index=index,
        ) == (None, "nfo_ambiguous")
    assert len(seen) == 1
    entries.append(exact)
    assert nfo_locator.writable_nfo(media, tmp_path, {".mp4"}, directory_index={}) == (exact, None)
    assert len(seen) == 2


def test_short_existing_synopses_are_advisory_and_never_translated(library):
    add, _, _, calls = library
    source = "二人は町に着きました。丘の上で古い写真を見つけました。" * 7
    short = "他们在小镇相遇。"
    originals = [
        add("SYN-661-CD1", short, source, number="SYN-661"),
        add("SYN-661-CD2", short, source, number="SYN-661"),
        add("SYN-662", "我不翻译这类稿件。请换一段原文。", source),
        add("SYN-663", short, "短い原文。"),
        add("SYN-664", short, "This is an English synopsis. " * 10),
        add("SYN-665", short),
    ]
    before = [path.read_bytes() for path in originals]
    plan = preview()
    assert plan["short_plot_numbers"] == ["SYN-661"]
    assert plan["review_numbers"] == ["SYN-662"]
    assert plan["untranslated_plots"] == 0
    assert source not in json.dumps(plan, ensure_ascii=False)
    assert not calls and before == [p.read_bytes() for p in originals]

def test_bad_number_in_unbracketed_plot_never_published(library):
    add, _, model, _ = library
    p = add("SYN-123")
    before = p.read_bytes()
    model.reply = lambda *_: "XYZ-999 冬日清晨，在北海的安静小镇里与朋友重逢。"
    result = run(preview())[-1]["summary"]
    assert result["failed"] == 1
    assert result["failed_items"][0]["number"] == "SYN-123"
    assert p.read_bytes() == before
    assert preview()["untranslated_plots"] == 1

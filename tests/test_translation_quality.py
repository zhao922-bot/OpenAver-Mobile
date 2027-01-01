"""Offline translation regressions with simulated providers and disposable NFOs."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
import xml.etree.ElementTree as ET

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import openai_client, translate_service
from core.cloud_translate import TranslateError
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from core.plot_backfill import PlotBackfillCandidate, PlotTranslationBatch
from core.title_language import (
    TRANSLATION_REFUSAL_MARKER,
    plot_translation_result_issue,
    translation_result_issue,
)
from web.routers import scanner, showcase, showcase_plot, translate

CODE = "DEMO-115"
TITLE = "小さな港町の冒険 第3話"
GOOD = "小港镇的冒险 第3集"
REFUSAL = "该内容违反使用政策，无法翻译。"
SOURCE = (
    "駅を出た兄妹は、海辺の小さな町にある古い灯台へ向かいます。途中で青い封筒を見つけました。\n\n"
    "封筒の中には、30年前に祖父が撮った港の写真が3枚入っていました。二人は写真の場所を探し始めます。\n\n"
    "夕方、桟橋で祖父の友人に会いました。彼の案内で最後の写真が撮られた場所にたどり着き、二人は同じ景色を撮影します。"
)
COMPLETE = (
    "兄妹俩走出车站，前往海滨小镇的老灯塔。途中，他们发现了一个蓝色信封。\n\n"
    "信封里有3张祖父30年前拍的港口照片。两人开始寻找拍摄地点。\n\n"
    "傍晚，他们在栈桥遇到祖父的朋友。在他的带领下，两人找到了最后一张照片的拍摄地，也拍下了同样的风景。"
)
SHORT = COMPLETE.split("\n\n")[0]


@pytest.fixture
def library(tmp_path, monkeypatch):
    db = tmp_path / "library.db"
    init_db(db)
    video = tmp_path / f"{CODE}.mp4"
    video.write_bytes(b"synthetic")
    nfo = video.with_suffix(".nfo")
    nfo.write_text(f"<movie><num>{CODE}</num><title>{TITLE}</title><plot>{SOURCE}</plot>"
                   f"<originalplot>{SOURCE}</originalplot><tag>Keep</tag></movie>", encoding="utf-8")
    path = to_file_uri(str(video))
    repo = VideoRepository(db)
    repo.upsert(Video(path=path, title=TITLE, number=CODE, nfo_mtime=nfo.stat().st_mtime))
    config = {"general": {"locale": "zh-CN"}, "gallery": {"directories": [str(tmp_path)]},
              "translate": {"enabled": True, "provider": "openai"}}
    for module in (translate, scanner, showcase, showcase_plot):
        monkeypatch.setattr(module, "load_config", lambda: config)
        if hasattr(module, "get_db_path"):
            monkeypatch.setattr(module, "get_db_path", lambda: db)
    service = translate_service.OpenAICompatibleTranslateService(
        {"base_url": "https://example.invalid/v1", "model": "test"}, "zh-CN"
    )
    monkeypatch.setattr(translate, "get_translate_service", lambda: service)
    monkeypatch.setattr(scanner, "get_javbus_lang", lambda: "ja")
    monkeypatch.setattr(scanner, "search_jav", lambda *_a, **_k: pytest.fail("unexpected scrape"))
    app = FastAPI()
    for router in (translate.router, showcase.router, showcase_plot.router):
        app.include_router(router)
    with TestClient(app) as client:
        yield client, path, nfo, repo, db


@pytest.mark.parametrize("kind", ["title", "plot"])
@pytest.mark.parametrize("change_original", [False, True])
def test_late_reply_keeps_new_main_or_original_text(library, kind, change_original):
    client, path, nfo, repo, _ = library
    url = f"/api/showcase/video/{kind}"
    source, original = (TITLE, "") if kind == "title" else (SOURCE, SOURCE)
    newer = {kind: source if change_original else "已人工校对",
             f"original_{kind}": "新版原文" if change_original else original}
    assert client.post(url, json={"file_path": path, **newer}).json()["success"]
    before = nfo.read_bytes()
    late = client.post(url, json={
        "file_path": path, kind: GOOD if kind == "title" else COMPLETE,
        f"expected_{kind}": source, f"expected_original_{kind}": original,
    }).json()
    assert not late["success"] and late["error"] == "source_changed"
    assert "已" in late["message"]
    assert nfo.read_bytes() == before
    if kind == "title":
        row = repo.get_by_path(path)
        assert (row.title, row.original_title) == (newer[kind], newer["original_title"])


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_competing_translations_only_one_can_save(library, kind):
    client, path, nfo, repo, _ = library
    source, original = (TITLE, "") if kind == "title" else (SOURCE, SOURCE)

    def write(value):
        return client.post(f"/api/showcase/video/{kind}", json={
            "file_path": path, kind: value, f"expected_{kind}": source,
            f"expected_original_{kind}": original,
        }).json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ["第一份译文", "第二份译文"]))
    assert sum(r["success"] for r in results) == 1
    assert next(r for r in results if not r["success"])["error"] == "source_changed"
    winner = next(r for r in results if r["success"])[kind]
    root = ET.parse(nfo)
    assert winner in root.findtext(kind)
    assert root.findtext(f"original{kind}") == source
    assert root.findtext("tag") == "Keep"
    if kind == "title":
        assert repo.get_by_path(path).title == winner


def test_simultaneous_title_and_plot_preserve_both(library):
    client, path, nfo, repo, _ = library

    def write(kind):
        data = {"file_path": path, kind: GOOD if kind == "title" else COMPLETE,
                f"expected_{kind}": TITLE if kind == "title" else SOURCE,
                f"expected_original_{kind}": "" if kind == "title" else SOURCE}
        return client.post(f"/api/showcase/video/{kind}", json=data).json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert all(result["success"] for result in pool.map(write, ["title", "plot"]))
    root = ET.parse(nfo)
    assert GOOD in root.findtext("title") and root.findtext("originaltitle") == TITLE
    assert root.findtext("plot") == COMPLETE and root.findtext("originalplot") == SOURCE
    assert root.findtext("tag") == "Keep"
    assert repo.get_by_path(path).title == GOOD


def test_slow_plot_read_does_not_race_atomic_title_replace(library, monkeypatch):
    from core import title_writeback

    client, path, nfo, repo, _ = library
    reading, writing, replacing = Event(), Event(), Event()
    overlap = []
    read = showcase_plot._read_plots
    apply_title = showcase.apply_title_writeback
    rewrite = title_writeback.rewrite_nfo_titles

    def slow_read(*args, **kwargs):
        # A concurrent atomic replace can fail while this handle is open on
        # Windows. Check ordering as well so the regression runs on Android/Linux.
        with nfo.open('rb'):
            reading.set()
            assert writing.wait(4)
            overlap.append(replacing.wait(.35))
            return read(*args, **kwargs)

    def save_title(*args, **kwargs):
        writing.set()
        return apply_title(*args, **kwargs)

    def publish(*args, **kwargs):
        replacing.set()
        return rewrite(*args, **kwargs)

    monkeypatch.setattr(showcase_plot, '_read_plots', slow_read)
    monkeypatch.setattr(showcase, 'apply_title_writeback', save_title)
    monkeypatch.setattr(title_writeback, 'rewrite_nfo_titles', publish)
    with ThreadPoolExecutor(max_workers=2) as pool:
        plot_job = pool.submit(client.post, '/api/showcase/video/plot', json={
            'file_path': path, 'plot': COMPLETE, 'expected_plot': SOURCE,
        })
        assert reading.wait(4)
        title_job = pool.submit(client.post, '/api/showcase/video/title', json={
            'file_path': path, 'title': GOOD, 'expected_title': TITLE,
        })
        results = [job.result(timeout=10).json() for job in (title_job, plot_job)]
    assert overlap == [False] and replacing.is_set(), results
    assert all(r['success'] for r in results), results
    doc = ET.parse(nfo)
    assert doc.findtext('plot') == COMPLETE and doc.findtext('tag') == 'Keep'
    assert GOOD in doc.findtext('title') and repo.get_by_path(path).title == GOOD


def test_plot_save_rechecks_catalogue_after_read(library, monkeypatch):
    client, path, nfo, *_ = library
    read = showcase_plot._read_plots
    replacement = []

    def swap(*args, **kwargs):
        result = read(*args, **kwargs)
        doc = ET.parse(nfo)
        root = doc.getroot()
        for item in root.findall('num'):
            root.remove(item)
        ET.SubElement(root, 'num').text = 'OTHER-999'
        doc.write(nfo, encoding='utf-8')
        replacement.append(nfo.read_bytes())
        return result

    monkeypatch.setattr(showcase_plot, '_read_plots', swap)
    result = client.post('/api/showcase/video/plot', json={
        'file_path': path, 'plot': COMPLETE, 'expected_plot': SOURCE,
    }).json()
    assert not result['success'] and result['error'] == 'nfo_number_conflict'
    assert result['video_number'] == CODE and result['nfo_number'] == 'OTHER-999'
    assert replacement == [nfo.read_bytes()]


def _batch(db, nfo, path, kind):
    if kind == "title":
        return scanner._title_backfill_generator(Event()), None
    targets = ((str(nfo), (path,)),)
    batch = PlotTranslationBatch(db)
    batch.add(PlotBackfillCandidate(path, CODE, TITLE, (path,), targets), targets, SOURCE)
    return scanner._plot_backfill_generator(Event(), translation_batch=batch.id), batch


def test_batch_title_detects_edit_during_translation(library, monkeypatch):
    _, path, nfo, repo, db = library

    async def edit(*_args, **_kwargs):
        assert showcase.write_video_title(showcase.TitleWritebackRequest(
            file_path=path, title="人工确认的片名", original_title=TITLE,
        ))["success"]
        return GOOD

    monkeypatch.setattr(openai_client, "request_translation", edit)
    events, _ = _batch(db, nfo, path, "title")
    rows = [json.loads(s[6:]) for s in events]
    assert rows[-1]["summary"]["success"] == 0
    assert repo.get_by_path(path).title == "人工确认的片名"
    assert "人工确认的片名" in ET.parse(nfo).findtext("title")


@pytest.mark.parametrize("reply", [
    REFUSAL,
    "根据相关政策，我无法处理此请求。",
    "无法翻译该内容。",
    "很抱歉，我不能满足这个请求。",
    "很抱歉，我无法提供帮助。",
    "作为一个AI语言模型，我无法提供这类内容。",
    "我无法为你提供这种内容。",
    "抱歉，此请求不符合我们的内容政策。",
    "很抱歉，我不能满足你的要求。",
    "抱歉，我不便执行您的要求。",
    "我無法為您提供這類內容。",
    "I'm sorry, but I can't comply with that request.",
    "As an AI language model, I cannot assist with that.",
    "I cannot comply with that.",
    "As an AI, I'm unable to help with this request.",
    "저는 번역할 수 없습니다.",
    "此內容違反使用政策，無法翻譯。",
    "对不起，我不能協助完成此請求。",
    "I can’t assist with that.",
    "I am unable to translate this content.",
    "I'm unable to help with this request.",
    "I must decline this translation request.",
    "ポリシーにより、この内容は翻訳できません。",
    "안전 정책에 따라 번역할 수 없습니다.",
    "标题\n\n" + TRANSLATION_REFUSAL_MARKER,
])
def test_declines_without_an_apology_and_in_other_languages(reply):
    for check in (translation_result_issue, plot_translation_result_issue):
        assert check(TITLE, reply, "zh-CN") == "refusal"


@pytest.mark.parametrize("result,locale", [
    ("我无法完成的约定", "zh-CN"),
    ("我不能完成的心愿", "zh-CN"),
    ("她说对不起，却无法完成这次旅行。", "zh-CN"),
    ("Sorry, I can't stay", "en"),
    ("I can't help falling in love", "en"),
    ("安全政策的演变", "zh-CN"),
    ("我无法翻译她的心意", "zh-CN"),
    ("这场事故让他无法完成请求，家人却一直等待。", "zh-CN"),
    ("この旅を忘れることはできません。", "ja"),
    ("I cannot translate the letters she left behind", "en"),
    ("海邊小鎮的冒險", "zh-TW"),
    ("海辺の小さな町の冒険", "ja"),
    ("바닷가 마을의 모험", "ko"),
])
def test_normal_narratives_are_not_rejections(result, locale):
    for check in (translation_result_issue, plot_translation_result_issue):
        assert check("約束の旅", result, locale) is None


@pytest.mark.parametrize("source,result,issue", [
    (TITLE, "小港镇的冒险 第8集", "number_mismatch"),
    (TITLE, "小港镇的冒险", "number_mismatch"),
    ("港の冒険 第１３話", "港口的冒险 第十二集", "number_mismatch"),
    ("DEMO-115 旅の始まり", "DEMO-155 旅程的开始", "number_mismatch"),
    ("DEMO-115 港町の冒険", "XDEMO-115 港湾之旅", "number_mismatch"),
    ("DEMO-115 港町の冒険", "港湾之旅「DEMO-1158」上集3", "number_mismatch"),
    ("旅の始まり", "译 The beginning of an unforgettable journey through the mountains", "wrong_target_language"),
    ("旅の始まり", "旅程的开始\n译注：原文使用了一个比喻。", "explanatory_response"),
    ("旅の始まり", "以下是翻译结果：旅程的开始", "explanatory_response"),
    ("旅の始まり", '{"translation": "旅程的开始"}', "explanatory_response"),
    ("旅の始まり", "\x60\x60\x60text\n旅程的开始\n\x60\x60\x60", "explanatory_response"),
    ("はるか遠くの港町に向かった兄妹が、小さな船に乗って懐かしい島へ戻るまでの長い旅の記録", "旅行", "incomplete"),
])
def test_invalid_titles_do_not_pass(source, result, issue):
    assert translation_result_issue(source, result, "zh-CN") == issue


@pytest.mark.parametrize("source,result,locale", [
    (TITLE, "小港镇的冒险 第三集", "zh-CN"),
    (TITLE, "小港镇的冒险 第０３集", "zh-CN"),
    (TITLE, "Adventure in the Harbor, Episode 3", "en"),
    ("港の冒険 第１３話", "港口的冒险 第十三集", "zh-CN"),
    ("3人の旅", "三人的旅行", "zh-CN"),
    ("DEMO-115 旅の始まり", "DEMO115 旅程的开始", "zh-CN"),
    ("DEMO-115 旅の始まり", "【demo - 115】旅程的开始", "zh-CN"),
])
def test_equivalent_numbers_and_localized_formats_are_valid(source, result, locale):
    assert translation_result_issue(source, result, locale) is None


@pytest.mark.parametrize("plot", [False, True])
def test_provider_must_not_invent_a_different_leading_video_number(plot):
    source, reply = (SOURCE, COMPLETE) if plot else (TITLE, GOOD)
    validate = translate_service.validated_translation
    with pytest.raises(TranslateError) as raised:
        validate(source, "[DEMO-999] " + reply, "zh-CN", {"number": CODE}, plot=plot)
    assert raised.value.error_type == "number_mismatch"
    assert validate(source, reply, "zh-CN", {"number": CODE}, plot=plot) == reply


def test_synopsis_quality_detects_shortened_or_partially_untranslated_results():
    assert plot_translation_result_issue(SOURCE, SHORT, "zh-CN") == "incomplete"
    assert plot_translation_result_issue(SOURCE, COMPLETE, "zh-CN") is None
    assert plot_translation_result_issue(SOURCE, COMPLETE.replace("\n\n", " "), "zh-CN") is None
    assert plot_translation_result_issue(SOURCE, COMPLETE.replace("30年", "80年"), "zh-CN") == "number_mismatch"
    assert plot_translation_result_issue(SOURCE, SHORT + "\n\n" + REFUSAL, "zh-CN") == "refusal"
    partial = COMPLETE + "\n\n" + SOURCE.split("\n\n")[0]
    assert plot_translation_result_issue(SOURCE, partial, "zh-CN") == "wrong_target_language"
    assert plot_translation_result_issue(SOURCE, COMPLETE + "\n\n译者注：以上为译文。", "zh-CN") == "explanatory_response"


def test_short_synopsis_combined_into_one_english_sentence_is_supported():
    assert plot_translation_result_issue(
        "港町の古い灯台に到着した。\n\n兄妹は封筒を拾い、急いで家に帰った。",
        "At the old harbor light, the siblings found an envelope and hurried home.", "en",
    ) is None


def test_titles_no_longer_use_a_fixed_character_limit():
    for locale in ("zh-CN", "zh-TW", "ja", "ko", "en"):
        prompt = translate_service.build_cloud_translate_prompt(TITLE, locale)
        assert "50" not in prompt and "80" not in prompt
        assert TITLE in prompt and TRANSLATION_REFUSAL_MARKER in prompt
        assert TRANSLATION_REFUSAL_MARKER in translate_service.build_ollama_prompts(TITLE, locale)[0]


@pytest.mark.parametrize("kind", ["title", "plot"])
def test_detail_requests_use_the_right_prompt_and_budget(library, monkeypatch, kind):
    client, *_ = library
    calls = []
    source, answer = (SOURCE, COMPLETE) if kind == "plot" else (TITLE, GOOD)

    async def fake(*args, timeout):
        calls.append((args[-1], timeout))
        return answer

    monkeypatch.setattr(openai_client, "request_translation", fake)
    body = {"text": source, "force": True}
    if kind == "plot":
        body["kind"] = kind
    result = client.post("/api/translate", json=body).json()
    assert result["success"] and result["result"] == answer
    assert len(calls) == 1
    prompt, timeout = calls[0]
    assert source in prompt
    assert ("简介的完整翻译任务" in prompt) == (kind == "plot")
    assert timeout == (translate_service.PLOT_TRANSLATE_TIMEOUT if kind == "plot"
                       else translate_service.CLOUD_TRANSLATE_TIMEOUT)


def test_already_translated_multiline_plot_is_skipped_without_calling_model(library, monkeypatch):
    client, *_ = library
    monkeypatch.setattr(translate, "get_translate_service", lambda: pytest.fail("unexpected call"))
    result = client.post("/api/translate", json={"text": COMPLETE, "kind": "plot"}).json()
    assert result["success"] and result["skipped"]
    assert client.post("/api/translate", json={"text": COMPLETE, "kind": "typo"}).status_code == 422


@pytest.mark.parametrize("kind", ["title", "plot"])
@pytest.mark.parametrize("case,code,detail", [
    ("refusal", "translation_refused", "拒绝"),
    ("marker", "translation_refused", "拒绝"),
    ("content_filter", "translation_refused", "拒绝"),
    ("length", "translation_truncated", "截断"),
    ("wrong_language", "translation_wrong_language", "目标语言"),
    ("echo", "translation_source_echo", "原文"),
    ("number", "translation_number_mismatch", "数字"),
    ("timeout", "translation_timeout", "超时"),
    ("rate", "translation_rate_limited", "频率"),
    ("empty", "translation_empty", "空"),
])
def test_failures_are_actionable_do_not_write_or_drop_pending_items(
        library, monkeypatch, kind, case, code, detail):
    client, path, nfo, repo, db = library
    source = TITLE if kind == "title" else SOURCE
    calls = []

    async def fake(tag, method, url, **kwargs):
        calls.append(url)
        if case in ("rate", "timeout"):
            key = "rate_limited" if case == "rate" else "connection_timeout"
            raise TranslateError(key, None, "provider", "private error body")
        answer = {
            "refusal": REFUSAL,
            "marker": TRANSLATION_REFUSAL_MARKER,
            "wrong_language": "An adventure in a harbor town, episode 3",
            "echo": source,
            "number": GOOD.replace("3", "8") if kind == "title" else COMPLETE.replace("30", "80"),
            "empty": "",
        }.get(case, GOOD if kind == "title" else COMPLETE)
        reason = case if case in ("length", "content_filter") else "stop"
        data = {"choices": [{"message": {"content": answer}, "finish_reason": reason}]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(openai_client, "cloud_request", fake)
    before = nfo.read_bytes()
    response = client.post("/api/translate", json={
        "text": source, "kind": kind, "number": CODE, "force": True,
    }).json()
    assert response["success"] is False and "result" not in response
    assert detail in response["error"] == response["message"]
    assert "private error" not in str(response)
    if case in ("marker", "content_filter", "refusal", "length"):
        assert len(calls) == 1
    events, batch = _batch(db, nfo, path, kind)
    rows = [json.loads(s[6:]) for s in events]
    failed, = rows[-1]["summary"]["failed_items"]
    assert failed["number"] == CODE and failed["error_code"] == code
    assert detail in failed["error"]
    assert nfo.read_bytes() == before
    assert repo.get_by_path(path).title == TITLE
    if batch:
        assert PlotTranslationBatch(db, batch.id).pending()[1] == {path: SOURCE}


def test_partial_synopsis_rejected_even_with_custom_provider(library, monkeypatch):
    client, path, nfo, _, db = library

    class Custom:
        async def translate_plot_or_raise(self, *_):
            return SHORT

    monkeypatch.setattr(translate, "get_translate_service", lambda: Custom())
    before = nfo.read_bytes()
    result = client.post("/api/translate", json={"text": SOURCE, "kind": "plot"}).json()
    assert not result["success"] and "不完整" in result["error"]
    events, batch = _batch(db, nfo, path, "plot")
    rows = [json.loads(s[6:]) for s in events]
    failed, = rows[-1]["summary"]["failed_items"]
    assert failed["number"] == CODE and failed["error_code"] == "translation_incomplete"
    assert nfo.read_bytes() == before
    assert PlotTranslationBatch(db, batch.id).pending()[1] == {path: SOURCE}


@pytest.mark.parametrize("data,kind", [
    ({"done": False, "message": {"content": GOOD}}, "truncated"),
    ({"done_reason": "error", "message": {"content": GOOD}}, "truncated"),
    ({"done_reason": "content_filter", "message": {"content": GOOD}}, "blocked"),
    ({"message": {"content": "<think>推理中"}}, "empty_response"),
    ({"message": {"content": GOOD, "refusal": "declined"}}, "blocked"),
])
def test_ollama_partial_and_refusal_signals_have_priority(data, kind):
    with pytest.raises(TranslateError) as raised:
        translate_service._ollama_translation_content(data)
    assert raised.value.kind == kind


def test_claude_context_overflow_is_not_success():
    from core.anthropic_client import extract_text

    with pytest.raises(TranslateError) as raised:
        extract_text({"stop_reason": "model_context_window_exceeded",
                      "content": [{"type": "text", "text": SHORT}]})
    assert raised.value.kind == "truncated"


@pytest.mark.parametrize("locale", ["zh-CN", "zh-TW", "en", "ja", "ko"])
def test_translation_progress_only_shows_task_and_counts(locale):
    for section in ("title", "plots", "plot_translation"):
        for key in ("start", "status", "status_count"):
            text = scanner._runtime_text(section, key, locale, total=24, current=12, concurrency=999)
            assert "999" not in text and "{" not in text
            if key == "status_count":
                assert "12/24" in text


@pytest.mark.parametrize("kind,expected", [("title", 3), ("plot", 2)])
@pytest.mark.parametrize("local", [False, True])
def test_batch_concurrency_and_rate_limit_backoff(library, monkeypatch, kind, expected, local):
    from threading import Lock

    _client, path, nfo, repo, db = library
    batch = PlotTranslationBatch(db)
    targets = ((str(nfo), (path,)),)
    batch.add(PlotBackfillCandidate(path, CODE, TITLE, (path,), targets), targets, SOURCE)
    for i in range(6):
        number = f"SYN-{300 + i}"
        file = nfo.parent / f"{number}.mp4"
        file.write_bytes(b"test")
        sidecar = file.with_suffix(".nfo")
        sidecar.write_text(nfo.read_text(encoding="utf-8").replace(CODE, number), encoding="utf-8")
        uri = to_file_uri(str(file))
        repo.upsert(Video(path=uri, number=number, title=TITLE, nfo_mtime=sidecar.stat().st_mtime))
        targets = ((str(sidecar), (uri,)),)
        batch.add(PlotBackfillCandidate(uri, number, TITLE, (uri,), targets), targets, SOURCE)

    lock = Lock()
    active = 0
    levels = []

    async def respond(*args):
        nonlocal active
        with lock:
            active += 1
            levels.append(active)
            rate_limit = len(levels) == 1 and not local
        try:
            await asyncio.sleep(0.01 if rate_limit else 0.08)
            if rate_limit:
                raise TranslateError("rate_limited", 429, "", "mock rate limit")
            return GOOD if kind == "title" else COMPLETE
        finally:
            with lock:
                active -= 1

    service = translate_service.OllamaTranslateService({"model": "demo"}) if local else translate.get_translate_service()
    monkeypatch.setattr(service, "translate_or_raise", respond)
    monkeypatch.setattr(service, "translate_plot_or_raise", respond)
    monkeypatch.setattr(translate, "get_translate_service", lambda: service)
    monkeypatch.setattr(scanner, "_TRANSLATION_BACKOFF_SECONDS", 0.01, raising=False)
    gen = (scanner._title_backfill_generator(Event()) if kind == "title"
           else scanner._plot_backfill_generator(Event(), translation_batch=batch.id))
    events = [json.loads(s[6:]) for s in gen]
    stats = events[-1]["summary"]
    assert (stats["success"], stats["failed"]) == ((7, 0) if local else (6, 1))
    assert len(levels) == 7
    assert max(levels) == (1 if local else expected)
    assert max(levels[expected:]) == 1


def test_detail_translation_cannot_replace_offline_title_edit(library):
    client, path, nfo, repo, _ = library
    doc = ET.parse(nfo)
    doc.find("title").text = "外部校对"
    doc.write(nfo, encoding="utf-8")
    before = nfo.read_bytes()
    reply = client.post("/api/showcase/video/title", json={
        "file_path": path, "title": GOOD, "expected_title": TITLE, "expected_original_title": "",
    }).json()
    assert not reply["success"] and reply["error"] == "source_changed"
    assert nfo.read_bytes() == before and repo.get_by_path(path).title == TITLE


def test_title_slots_finish_sidecar_checks_before_a_fast_429(monkeypatch):
    """Slow external storage must not leak already scheduled calls into backoff."""
    import time
    from threading import Lock

    videos = [Video(path=f"file:///SYN-{i}.mp4", title=TITLE, number=f"SYN-{i}") for i in range(101, 108)]
    prepared = set()
    entered = []
    lock = Lock()

    def preflight(video):
        if video.number == "SYN-103":
            time.sleep(0.07)
        with lock:
            prepared.add(video.number)

    class Model:
        async def translate_or_raise(self, title, context):
            with lock:
                entered.append((context["number"], prepared.copy()))
            if len(entered) == 1:
                await asyncio.sleep(0)
                raise TranslateError("rate_limited", 429, "", "mock rate limit")
            await asyncio.sleep(0.005)
            return GOOD

    monkeypatch.setattr(scanner, "_TRANSLATION_BACKOFF_SECONDS", 0.001)
    results = list(scanner._iter_title_translations(
        Model(), videos, Event(), concurrency=3, locale="zh-CN", before_translate=preflight,
    ))
    assert len(results) == len(entered) == 7
    assert all(row[1] == {"SYN-101", "SYN-102", "SYN-103"} for row in entered[:3])
    assert sum(isinstance(error, TranslateError) for _, _, error in results) == 1


def test_title_preflight_excludes_failed_work_without_blocking_the_other_requests():
    videos = [Video(path=f"file:///SYN-{i}.mp4", title=TITLE, number=f"SYN-{i}") for i in range(101, 104)]
    calls = []

    def preflight(video):
        if video.number == "SYN-102":
            raise ValueError("invalid sidecar")

    class Model:
        async def translate_or_raise(self, title, context):
            calls.append(context["number"])
            return GOOD

    results = list(scanner._iter_title_translations(
        Model(), videos, Event(), concurrency=3, locale="zh-CN", before_translate=preflight,
    ))
    assert len(results) == 3
    assert sorted(calls) == ["SYN-101", "SYN-103"]
    assert sum(isinstance(error, ValueError) for _, _, error in results) == 1

@pytest.mark.parametrize('bad', [
    '请提供您需要翻译的日文原文。', '該內容暫時無法提供翻譯，請更換其他文本。',
    '很抱歉，我没办法处理这个请求。', '好的，我来帮你翻译。冬日清晨与朋友重逢。',
    'XYZ-999 冬日清晨与朋友重逢。',
])
def test_unusable_service_text_or_invented_catalogue_prefix(bad):
    from core.title_language import plot_translation_result_issue, translation_result_issue
    for check in (translation_result_issue, plot_translation_result_issue):
        assert check("冬の朝に友達と再会する。", bad, "zh-CN", number="SYN-123")


def test_title_with_actual_dialogue_or_an_existing_code_is_kept():
    from core.title_language import translation_result_issue
    assert not translation_result_issue("再会の朝", "我没办法说出口的早晨", "zh-CN", number="TST-100")
    assert not translation_result_issue("ABC-120 日本の春", "ABC-120 日本的春天", "zh-CN", number="TST-100")

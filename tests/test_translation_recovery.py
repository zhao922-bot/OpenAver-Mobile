"""Synthetic provider responses. No credentials, prompts or media leave the test."""
import asyncio
import json
from threading import Event

import pytest

from core import openai_client, translate_service as svc
from core.cloud_translate import TranslateError
from core.title_language import plot_translation_result_issue, translation_result_issue


JP = "小さな港町の冒険 第3話"
ZH = "小港镇的冒险 第3集"
PLOT = "兄妹は古い灯台を訪れました。二人は町の人たちと出会いました。"
TRANSLATED = "兄妹俩参观了古老的灯塔。他们遇到了镇上的居民。"
DECLINE = "谢谢你的信任。关于这份材料，我无法处理这项翻译请求。如果你有其他问题，可以继续告诉我。"


@pytest.mark.parametrize("response", [
    DECLINE,
    "感谢您提供原文。很遗憾，我无法为您翻译这段文字。请换一段原文。",
    "謝謝你的提問。對於這段文字，我無法提供翻譯。還有別的需要嗎？",
    "Thanks for your trust. Unfortunately, I cannot translate this text. Please ask another question.",
    "ありがとうございます。申し訳ありませんが、この内容を翻訳できません。",
    "문의해 주셔서 감사합니다. 죄송하지만 이 내용을 번역할 수 없습니다.",
    "感谢您的来信！有关这段内容，我们暂时无法完成该翻译请求。",
    "开头看似正确。\n" + DECLINE,
])
def test_polite_multi_sentence_declines_are_not_synopses_or_titles(response):
    for check in (translation_result_issue, plot_translation_result_issue):
        assert check(PLOT, response, "zh-CN") == "refusal"


@pytest.mark.parametrize("sentence", [
    "谢谢你相信我。那一年，我无法完成老师交给我的任务。",
    "她说，自己无法处理这项翻译请求，便转身离开了房间。",
    "这次翻译请求改变了他的命运。她无法回到故乡。",
    "感谢你的信任。我无法翻译她的心意。",
    "She could not read it. I cannot translate the letters she left behind.",
    "她说：“我无法处理这项翻译请求。”大家陷入了沉默。",
])
def test_refusal_detection_preserves_story_dialogue(sentence):
    assert plot_translation_result_issue(PLOT, sentence, "zh-CN") != "refusal"


@pytest.mark.parametrize("plot", [True, False])
@pytest.mark.parametrize("fmt", [
    "{value}", "译文：{value}", "**译文：** {value}", "以下是翻译结果：\n{value}",
    "\x60\x60\x60text\n{value}\n\x60\x60\x60", '{{"translation": "{value}"}}',
    '\x60\x60\x60json\n{{"result":"{value}"}}\n\x60\x60\x60',
])
def test_exact_containers_are_unwrapped_before_full_validation(plot, fmt):
    source, answer = (PLOT, TRANSLATED) if plot else (JP, ZH)
    assert svc.validated_translation(source, fmt.format(value=answer), "zh-CN", plot=plot) == answer


@pytest.mark.parametrize("response", [
    json.dumps({"translation": DECLINE}, ensure_ascii=False),
    '{"translation": "这是一段中文译文", "note": "译者注"}',
    '{"translation": "第一份译文", "translation": "第二份译文"}',
    '{"translation": "第一份译文"}\n其他建议',
    '{"data": "这是中文译文"}',
    "\x60\x60\x60text\n这是一段中文译文\n\x60\x60\x60\n希望能帮到你。",
    "\x60\x60\x60\n译文\n\x60\x60\x60\n\x60\x60\x60\n另一个结果\n\x60\x60\x60",
    "以下是翻译结果：\n" + DECLINE,
    "译文：" + ZH.replace("3", "4"),
    "译文：小さな港町の冒険 第3話",
])
def test_ambiguous_refused_and_broken_bodies_still_fail(response):
    with pytest.raises(TranslateError):
        svc.validated_translation(JP, response, "zh-CN")


@pytest.mark.parametrize("provider", ["openai", "gemini", "claude", "ollama"])
@pytest.mark.parametrize("plot", [True, False])
def test_repair_is_bounded_and_specific_to_validation_error(provider, plot, monkeypatch):
    source, answer = (PLOT, TRANSLATED) if plot else (JP, ZH)
    service = {"openai": svc.OpenAICompatibleTranslateService,
               "gemini": svc.GeminiTranslateService, "claude": svc.ClaudeTranslateService,
               "ollama": svc.OllamaTranslateService}[provider]({"api_key": "fixture"}, "zh-CN")
    calls = []

    async def request(text, *, plot, feedback):
        calls.append((text, feedback))
        return answer if "数字" in feedback else answer.replace("3", "4") if not plot else source

    monkeypatch.setattr(service, "_request_text", request)
    if not plot:
        assert asyncio.run(service.translate_or_raise(source)) == answer
        assert calls == [(source, ""), (source, calls[-1][1])] and "数字" in calls[1][1]
    else:
        with pytest.raises(TranslateError) as error:
            asyncio.run(service.translate_plot_or_raise(source))
        assert error.value.error_type == "source_echo"
        assert len(calls) == 2 and "原文" in calls[1][1] and source not in calls[1][1]


@pytest.mark.parametrize("decline", [DECLINE, svc.TRANSLATION_REFUSAL_MARKER, "因安全政策无法翻译此内容。"])
def test_explicit_refusal_never_triggers_another_call(decline, monkeypatch):
    calls = []
    async def request(*args, **kwargs):
        calls.append(args)
        return decline
    monkeypatch.setattr(openai_client, "request_translation", request)
    service = svc.OpenAICompatibleTranslateService({}, "zh-CN")
    with pytest.raises(TranslateError) as error:
        asyncio.run(service.translate_plot_or_raise(PLOT))
    assert error.value.kind == "refused" and len(calls) == 1


@pytest.mark.parametrize("failure", ["", "blocked", "cancelled"])
def test_long_plots_split_at_paragraphs_and_commit_only_a_complete_translation(monkeypatch, failure):
    source = "\n\n".join([PLOT * 22] * 4)
    correct = "\n\n".join([TRANSLATED * 22] * 4)
    calls = []
    cancelled = Event()

    async def request(text, *, plot, feedback):
        assert plot and text.endswith("。")
        calls.append(text)
        if len(calls) == 2:
            if failure == "blocked":
                return svc.TRANSLATION_REFUSAL_MARKER
            if failure == "cancelled":
                cancelled.set()
        return text.replace(PLOT, TRANSLATED)

    service = svc.OpenAICompatibleTranslateService({}, "zh-CN")
    monkeypatch.setattr(service, "_request_text", request)
    task = service.translate_plot_or_raise(source, {"cancel_event": cancelled})
    if failure:
        with pytest.raises(TranslateError) as error:
            asyncio.run(task)
        assert error.value.kind == ("refused" if failure == "blocked" else "cancelled")
        assert len(calls) == 2
    else:
        assert asyncio.run(task) == correct
        assert 2 <= len(calls) <= 6 and "\n\n".join(calls) == source


@pytest.mark.parametrize("response", [
    "我不翻译这类带有专门术语的原始内容，因此这次无法处理这段材料。如果这是其他类型的文章，我可以进行翻译。",
    "我不翻譯這類資料。請更換一段原文。",
    "我不能翻译这类文件，因而此次无法处理这段文本。",
    "I don't translate this kind of material. I can help with a different text.",
    "I do not translate these documents. Please send another request.",
    "这份材料有特殊要求。我无法处理这项翻译请求。",
    "翻译结果如下。很抱歉，我无法为您翻译这段文字。",
    "感谢你提供资料，很抱歉，我不能完成这项翻译请求。",
])
def test_declined_translation_with_leading_context_is_rejected(response):
    for check in (translation_result_issue, plot_translation_result_issue):
        assert check(PLOT, response, "zh-CN") == "refusal"


@pytest.mark.parametrize("sentence", [
    "我不翻译这类书，因为我更喜欢写作。",
    "我不翻译这类书，后来改行做了摄影师。",
    "小说开头写道：“我不翻译这类文献，所以无法处理这段文字。”",
    "这次无法处理这段材料，工厂就此停工。",
    "I don't translate this kind of document. I write books for children now.",
    "I cannot translate the letters he found in her room.",
])
def test_decline_guard_does_not_match_a_plot_about_translating(sentence):
    assert plot_translation_result_issue(PLOT, sentence, "zh-CN") != "refusal"


@pytest.mark.parametrize("wrapper", [
    lambda s: json.dumps({"translation": s}),
    lambda s: "译文：" + s,
    lambda s: "**译文：** " + s,
])
def test_wrapped_explicit_decline_is_not_retried(wrapper, monkeypatch):
    calls = []
    async def request(*args, **kwargs):
        calls.append(args)
        return wrapper("感谢你。关于此事，我无法处理这项翻译请求。")
    service = svc.OpenAICompatibleTranslateService({}, "zh-CN")
    monkeypatch.setattr(service, "_request_text", request)
    with pytest.raises(TranslateError) as caught:
        asyncio.run(service.translate_plot_or_raise(PLOT))
    assert caught.value.kind == "refused"
    assert len(calls) == 1



def test_plot_allows_verbatim_katakana_work_in_a_translated_sentence():
    name = "『ブルー ハーバーコレクション』"
    source = PLOT * 4 + "\n特別展示で新しい映像作品" + name + "を上映します。"
    answer = TRANSLATED * 4 + "\n本次特别展览中首次播放了这部新作品" + name + "，敬请欣赏！"
    assert svc.validated_translation(source, answer, "zh-CN", plot=True) == answer
    # No inference from a new name, quoted prose, or a wholly untranslated sentence.
    for old, changed in [
        ("", name),
        ("『私は原文です。今日も港に行ってきました。』", "『私は原文です。今日も港に行ってきました。』"),
    ]:
        assert plot_translation_result_issue(source.replace(name, old), answer.replace(name, changed),
                                             "zh-CN") == "wrong_target_language"
    assert plot_translation_result_issue(source, TRANSLATED * 4 + "\n" + source.splitlines()[-1],
                                         "zh-CN") == "wrong_target_language"


@pytest.mark.parametrize("issue", ["incomplete", "truncated", "blocked", "other", "cut_again"])
def test_medium_plot_repairs_only_length_or_omission_not_other_provider_stops(issue, monkeypatch):
    source = PLOT * 7
    calls = []
    assert 180 <= len(source) < 480

    async def request(text, *, plot, feedback):
        calls.append(text)
        if len(calls) == 1:
            if issue == "incomplete":
                return "兄妹参观了灯塔。"
            if issue == "blocked":
                raise TranslateError("blocked", None, "SAFETY", "blocked")
            reason = "OTHER" if issue == "other" else "MAX_TOKENS"
            raise TranslateError("truncated", None, reason, "cut")
        if issue == "cut_again" and len(calls) == 3:
            return "灯塔。"
        return (text.replace("兄妹は古い灯台を訪れました。", "兄妹俩参观了古老的灯塔。")
                    .replace("二人は町の人たちと出会いました。", "他们遇到了镇上的居民。"))

    service = svc.GeminiTranslateService({"api_key": "example"}, "zh-CN")
    monkeypatch.setattr(service, "_request_text", request)
    task = service.translate_plot_or_raise(source)
    if issue in ("blocked", "other", "cut_again"):
        with pytest.raises(TranslateError):
            asyncio.run(task)
        assert len(calls) == (3 if issue == "cut_again" else 1)
    else:
        assert asyncio.run(task) == TRANSLATED * 7
        assert len(calls) == 3 and "".join(calls[1:]) == source
        assert all(piece.endswith("。") for piece in calls)

"""Target-language checks for library title translation."""

from __future__ import annotations

import re
from collections.abc import Iterable
from unicodedata import normalize

from core.i18n import normalize_locale
from core.title_language_data import (
    SIMPLIFIED_ONLY_CHARS,
    TRADITIONAL_ONLY_CHARS,
)

_KANA_RATIO_FOR_JAPANESE = 0.18
_LATIN_RATIO_FOR_ENGLISH = 0.65
_SCRIPT_MARKER_RATIO = 0.12
_JAPANESE_GRAMMAR_RE = re.compile(
    r"(?:の|を|は|が|に|で|と|へ|から|まで|より|です|ます|して|する|した|しない|される)"
)
_TRANSLATION_LABEL_RE = re.compile(
    r"^(?:译文|譯文|翻译|翻譯|翻訳|번역|translation|output)\s*[:：]\s*",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\ufeff\u200b\u200c\u200d]")
TRANSLATION_REFUSAL_MARKER = "__OPENAVER_TRANSLATION_REFUSED__"


def _is_han(character: str) -> bool:
    code = ord(character)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
    )


def _is_kana(character: str) -> bool:
    code = ord(character)
    return 0x3040 <= code <= 0x30FF or 0x31F0 <= code <= 0x31FF


def _is_hangul(character: str) -> bool:
    code = ord(character)
    return (
        0x1100 <= code <= 0x11FF
        or 0x3130 <= code <= 0x318F
        or 0xA960 <= code <= 0xA97F
        or 0xAC00 <= code <= 0xD7AF
        or 0xD7B0 <= code <= 0xD7FF
    )


def _has_latin_letter(text: str) -> bool:
    return any(
        "A" <= character <= "Z"
        or "a" <= character <= "z"
        or 0x00C0 <= ord(character) <= 0x024F
        for character in text
    )


def _has_han(text: str) -> bool:
    return any(_is_han(character) for character in text)


def _has_kana(text: str) -> bool:
    return any(_is_kana(character) for character in text)


def _has_hangul(text: str) -> bool:
    return any(_is_hangul(character) for character in text)


def _strip_proper_terms(text: str, proper_terms: Iterable[str] | None) -> str:
    cleaned = text
    values = (
        [proper_terms]
        if isinstance(proper_terms, str)
        else (proper_terms or ())
    )
    for term in sorted(
        {
            str(value or "").strip()
            for value in values
            if str(value or "").strip()
        },
        key=len,
        reverse=True,
    ):
        cleaned = re.sub(re.escape(term), "", cleaned, flags=re.IGNORECASE)
    return cleaned


def _looks_japanese(text: str) -> bool:
    han_count = sum(_is_han(character) for character in text)
    kana_count = sum(_is_kana(character) for character in text)
    script_total = han_count + kana_count
    if not kana_count or not script_total:
        return False
    kana_ratio = kana_count / script_total
    return (
        kana_ratio >= _KANA_RATIO_FOR_JAPANESE
        or (
            kana_count >= 1
            and kana_ratio >= 0.05
            and _JAPANESE_GRAMMAR_RE.search(text) is not None
        )
    )


_POLICY_RE = re.compile(
    r"安全(?:政策|策略|限制)|(?:使用|内容|內容)政策|(?:违反|違反|根据|根據|受到|基于|基於).{0,20}(?:政策|規範|规范|準則|准则)"
    r"|(?:content|safety|usage) (?:polic\w+|guidelines?|restrictions?)|ポリシー|안전\s*정책",
    re.IGNORECASE,
)
_DECLINE_RE = re.compile(
    r"无法|無法|不能|不便|不予|不允许|不允許|拒绝|拒絕|不支持|不可提供|不符合|"
    r"can(?:not|'t| not)|unable|decline|not allowed|won't|できません|できない|수\s*없|불가",
    re.IGNORECASE,
)
_REFUSAL_RE = re.compile(
    # Match a response to a request, not a story about someone failing at a task.
    r"^(?:很|非常|十分)?(?:抱歉|对不起|對不起|不好意思|很遗憾).{0,140}"
    r"(?:无法|無法|不能|不便|恕不|不支持).{0,45}"
    r"(?:协助|協助|翻译|翻譯|提供|处理|處理|回答|回覆|回应|回應|请求|請求|要求|help|translate|process)"
    r"|^(?:(?:作为|作為)?.{0,12}?(?:模型|人工智能|ai|本系统|本系統)[，, ]*)?"
    r"(?:我(?:们|們)?)?(?:暂时|暫時)?(?:无法|無法|不能|不便|不支持|拒绝|拒絕)"
    r"(?:(?:为|為|给|給)(?:您|你))?(?:协助|協助|翻[译譯](?:[。！.!]|$|这|這|此|该|該|您|你|所提供|相关|相關|内容|內容)"
    r"|(?:提供|处理|處理|满足|滿足|完成|回答|回应|回應|执行|執行)"
    r".{0,14}(?:请求|請求|要求|内容|內容|标题|標題|翻译|翻譯|帮助|幫助|译文|譯文|问题|問題))"
    r"|^(?:(?:i am sorry|i'm sorry|sorry|as an ai(?: language model)?)[,!. ]+(?:but )?)?"
    r"(?:i |we |i'm |we're |i am |we are )?"
    r"(?:cannot|can't|can not|unable to|not able to|must decline|won't|am unable to) "
    r"(?:translate(?:[.!]|$| (?:this|that|your|such)\b)|comply with (?:this|that)\b"
    r"|(?:help|assist)(?: you)? (?:with |in )(?:this|that|the |your )|"
    r"(?:translate|process|fulfill|comply with|respond to|provide|complete|this|your|the).{0,60}"
    r"(?:request|content|translation|text|title))"
    r"|^(?:申し訳|すみません|aiとして|私はai|ご依頼|(?:この|その).{0,24}(?:内容|リクエスト|翻訳|依頼))"
    r".{0,90}(?:できません|できかねます)"
    r"|^(?:죄송|미안|해당|이 |저는|ai|인공지능).{0,100}(?:번역|처리|제공|도와).{0,40}(?:수 없|불가|어렵)",
    re.IGNORECASE,
)


# A short greeting or a topic qualifier can precede the actual decline.
# Match a request to the assistant, not ordinary dialogue about a character.
_SERVICE_INTRO = re.compile(
    r"^(?:感谢|感謝|谢谢|謝謝|多谢|多謝|非常感[謝谢]|很高[兴興]|你好|您好|"
    r"thank(?:s| you)\b|i appreciate\b|ありがとうございます|ご依頼|감사|문의)",
    re.IGNORECASE,
)
_TOPIC_PREFIX = re.compile(
    r"^(?:(?:关于|關於|对于|對於|针对|針對|有关|有關|就).{1,40}?[，,：:]\s*|"
    r"(?:unfortunately|regrettably|however|i regret to inform you that)[, ]+\s*)",
    re.IGNORECASE,
)
_REQUEST_DECLINE = re.compile(
    r"^(?:我(?:们|們)?)?(?:暂时|暫時|目前)?(?:无法|無法|不能|不便|不支持|拒绝|拒絕)"
    r"(?:(?:为|為|给|給)[您你])?(?:处理|處理|完成|提供|接受|响应|回應|满足|滿足|执行|執行|协助|協助)?"
    r"(?:这|這|此|该|該|您的|你的|以上|上述|所提供的)?(?:个|個|项|項|段|份|类|類|次)?"
    r"(?:翻[译譯](?:请求|請求|服务|服務)|[请請]求|[译譯]文|翻[译譯](?:这|這|此|该|該|您|你|内容|原文|[。！.!]|$))"
)
_SERVICE_END = re.compile(
    r"(?:其他|其它|别的|別的|另外).{0,12}(?:[问問][题題]|[请請]求|[帮幫]助|[标標][题題]|内容|內容)|"
    r"(?:[请請]|可以).{0,12}(?:[换換]|提供其他|再[问問])|another (?:question|request)|anything else",
    re.IGNORECASE,
)


# A denial of a *type* of translation can start without an apology. Require a
# second, independent service cue so that a narrator's occupation is preserved.
_DECLINES_CATEGORY = re.compile(
    r"^(?:我(?:们|們)?(?:不|不予|无法|無法|不能|不会|不會)(?:提供|进行|進行)?翻[译譯]"
    r"(?:这|這|此|该|該|那)(?:一|种|種|类|類|些|种类|種類)"
    r"|(?:i|we) (?:do not|don't|cannot|can't|won't) translate (?:this kind|that kind|such|these|those)\b)",
    re.IGNORECASE,
)
_MORE_ASSISTANCE = re.compile(
    r"(?:无法|無法|不能)(?:为您|為您)?(?:翻[译譯]|[处處]理|提供)(?:这|這|此|该|該|您|你|所提供)"
    r"|(?:我|我们|我們)(?:可以|能|很[乐樂]意).{0,18}(?:翻[译譯]|[帮幫]助)"
    r"|(?:i|we) (?:can|could|would be happy to) (?:help|translate|assist)\b",
    re.IGNORECASE,
)


# Require a translation/request object. Ordinary dialogue ("我没办法说出口")
# and quoted sentences in a plot should not be classified as service messages.
_SERVICE_REPLY = re.compile(
    r"^(?:(?:很|非常)?(?:抱歉|不好意思|对不起|對不起)[，,。!！\s]*)?"
    r"(?:(?:该|該|此|这段|這段)(?:内容|內容|文本)(?:暂时|暫時|目前)?"
    r"(?:无法|無法|不能)(?:提供|进行|進行)?翻[译譯]"
    r"|(?:我|我们|我們)?(?:没办法|沒辦法)(?:处理|處理|满足|滿足|完成|接受)"
    r"(?:这个|這個|此|该|該|您的|你的)(?:翻[译譯])?[请請]求"
    r"|[请請](?:您|你)?(?:先|重新|再次)?(?:提供|发送|發送|输入|輸入|粘贴|貼上)"
    r"(?:(?:您|你)?(?:想要|需要|希望|要|待)翻[译譯]的?)?(?:日[文语語]|英文)?原文"
    r"|(?:please|could you|can you)\s+(?:provide|paste|send|enter)\s+(?:the\s+)?"
    r"(?:original|source|japanese)\s+(?:text|title|synopsis)\b"
    r"|翻訳(?:したい|する)(?:日本語の)?原文を(?:入力|送信|提供)"
    r"|번역할 (?:일본어 )?원문을 (?:입력|보내|제공))",
    re.I,
)


def _qualified_decline(text: str) -> bool:
    for line in text.replace("’", "'").splitlines():
        sample = line.strip(" \t#*")[:650]
        if not sample:
            continue
        if _SERVICE_REPLY.search(sample):
            return True
        greeting = _SERVICE_INTRO.search(sample)
        alternative = _SERVICE_END.search(sample)
        if _DECLINES_CATEGORY.search(sample) and (alternative or _MORE_ASSISTANCE.search(sample)):
            return True
        separators = r"(?<=[。！？.!?，,])\s*" if greeting else r"(?<=[。！？.!?])\s*"
        for i, sentence in enumerate(re.split(separators, sample, maxsplit=5)):
            body = _TOPIC_PREFIX.sub("", sentence).strip()
            # Even without a greeting, an explicit first-person denial of a
            # translation request is stronger than a bare "cannot translate".
            if (body.startswith("我") and re.search(r"翻[译譯][请請]求", body[:40])
                    and _REQUEST_DECLINE.search(body)):
                return True
            if not (greeting or alternative or body != sentence
                    or sample.startswith(("翻译结果", "翻譯結果", "译文如下", "譯文如下"))):
                continue
            if _REQUEST_DECLINE.search(body) or ((i or body != sentence) and _REFUSAL_RE.search(body)):
                return True
    return False


def is_explicit_translation_block(text: str) -> bool:
    """Do not retry an explicit provider marker or policy refusal."""
    if TRANSLATION_REFUSAL_MARKER.casefold() in text.casefold() or _qualified_decline(text):
        return True
    return any(_POLICY_RE.search(line) and _DECLINE_RE.search(line)
               for line in text.replace("’", "'").splitlines())


def _is_refusal_text(text: str) -> bool:
    text = normalize("NFKC", text)
    if is_explicit_translation_block(text):
        return True
    lines = text.replace("’", "'").splitlines()
    return any(_REFUSAL_RE.search(line.lstrip(" \t#*\"'")[:280]) for line in lines)


def looks_like_saved_refusal(text: str) -> bool:
    """Flag likely model messages for review without editing older library entries."""
    return bool(text and _is_refusal_text(normalize_translation_text(text)))


def _comparison_key(text: str) -> str:
    return "".join(
        character.casefold()
        for character in text
        if character.isalnum()
        or _is_han(character)
        or _is_kana(character)
        or _is_hangul(character)
    )


def normalize_translation_text(text: str) -> str:
    """Normalize common model wrappers while leaving the translated title intact."""
    cleaned = _ZERO_WIDTH_RE.sub("", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.strip()
    for _ in range(3):
        previous = cleaned
        cleaned = cleaned.strip()
        if len(cleaned) >= 2 and cleaned[0] + cleaned[-1] in {'""', "''", "“”", "「」", "‘’"}:
            cleaned = cleaned[1:-1].strip()
        cleaned = _TRANSLATION_LABEL_RE.sub("", cleaned).strip()
        if cleaned == previous:
            break
    return cleaned


def title_matches_target_language(
    title: str,
    locale: str | None,
    proper_terms: Iterable[str] | None = None,
) -> bool:
    """Return whether *title* is already written in the active UI language.

    Script balance matters more than a single character: proper names often
    retain a traditional glyph or short kana sequence inside an otherwise
    translated title. Callers can pass known actor/brand names so those terms
    are ignored completely.
    """
    text = normalize_translation_text(title)
    if not text:
        return False
    if _is_refusal_text(text) or "\n\n" in text:
        return False

    script_text = _strip_proper_terms(text, proper_terms)
    if not script_text:
        script_text = text
    target = normalize_locale(locale)
    han_count = sum(_is_han(character) for character in script_text)
    kana_count = sum(_is_kana(character) for character in script_text)
    hangul_count = sum(_is_hangul(character) for character in script_text)
    latin_count = sum(
        "A" <= character <= "Z"
        or "a" <= character <= "z"
        or 0x00C0 <= ord(character) <= 0x024F
        for character in script_text
    )
    script_total = han_count + kana_count + hangul_count + latin_count

    if target == "en":
        return bool(
            latin_count
            and script_total
            and latin_count / script_total >= _LATIN_RATIO_FOR_ENGLISH
            and not _looks_japanese(script_text)
        )
    if target == "ja":
        return _looks_japanese(script_text)
    if target == "ko":
        return bool(
            hangul_count
            and script_total
            and hangul_count / script_total >= _SCRIPT_MARKER_RATIO
            and not _looks_japanese(script_text)
        )
    if _has_hangul(script_text):
        return False
    if not han_count or _looks_japanese(script_text) or (latin_count >= 20 and latin_count > 9 * han_count):
        return False

    simplified_count = sum(
        character in SIMPLIFIED_ONLY_CHARS for character in script_text
    )
    traditional_count = sum(
        character in TRADITIONAL_ONLY_CHARS for character in script_text
    )
    marker_ratio = max(simplified_count, traditional_count) / han_count
    if target == "zh-CN":
        return not (
            traditional_count > simplified_count
            and marker_ratio >= _SCRIPT_MARKER_RATIO
        )
    if target == "zh-TW":
        return not (
            simplified_count > traditional_count
            and marker_ratio >= _SCRIPT_MARKER_RATIO
        )
    return False


_IDENTIFIER_ONLY = re.compile(
    r"(?:[A-Z]{2,12}[-_]?\d{2,8}|FC2[-_ ]?(?:PPV[-_ ]?)?\d{4,10}|\d{6}[-_]\d{2,4})",
    re.I,
)
_TITLE_SUFFIX = re.compile(
    r"[\s._\-\[(【]*(?:(?:cd|disc|disk|part|pt)\s*[-_.]?\s*\d{1,3}|[uc]|uc|4k|1080p|720p)"
    r"[\s)\]】]*$", re.I,
)


def title_is_placeholder(text: str, number: str = "") -> bool:
    """Do not ask a language model to supply missing catalogue information."""
    value = normalize("NFKC", str(text or "")).strip()
    value = re.sub(r"\.(?:mp4|mkv|avi|mov|wmv|m4v|webm|ts|m2ts|flv)$", "", value, flags=re.I)
    for _ in range(4):
        value = value.strip(" \t\r\n[]【】()<>《》._-")
        if not value or _IDENTIFIER_ONLY.fullmatch(value):
            return True
        if number and _comparison_key(value) == _comparison_key(normalize("NFKC", number)):
            return True
        base = value[:-48] + _TITLE_SUFFIX.sub("", value[-48:])
        if base == value or not base:
            break
        value = base
    return False


def title_needs_translation(
    title: str,
    locale: str | None,
    proper_terms: Iterable[str] | None = None,
) -> bool:
    """Return whether the title is not in the active target language."""
    text = str(title or "").strip()
    return bool(
        text
        and not title_is_placeholder(text)
        and not title_matches_target_language(text, locale, proper_terms)
    )


_EXPLANATION_RE = re.compile(
    r"^(?:\s{0,8}(?:\x60{3}|</?(?:think|thought|analysis)\b|\{\s*['\"](?:translation|result|title|plot)['\"]"
    r"|(?:好的|当然|當然|可以|没问题|沒問題)[,，。!！\s]+(?:我来|我來|我可以|让我|讓我)"
    r"(?:帮[你您]|幫[你您]|为[您你]|為[您你])?翻[译譯](?:一下|这段文字|這段文字|这个标题|這個標題)?[，,。.!！:：]"
    r"|(?:sure|of course)[,!.\s]+(?:here(?:'s| is) (?:the|your) translation|i(?:'ll| can) translate)\b"
    r"|(?:以下是|这是|這是|以下為|以下为).{0,24}(?:译文|譯文|翻译|翻譯).{0,12}[:：]"
    r"|(?:译者注|譯者註|译注|譯註|翻译说明|翻譯說明|翻译备注|翻訳メモ|訳注|역자 주|"
    r"translator['’]s note|translation notes?|here(?:'s| is) (?:the |your )?translation)\s*[:：]))",
    re.IGNORECASE | re.MULTILINE,
)
_NUM = r"\d{1,6}|[零〇一二三四五六七八九十百两兩]{1,8}"
_EPISODE_RE = re.compile(
    rf"第\s*({_NUM})\s*[集話话巻卷回章节節部季彈弾]"
    rf"|(?:\b(?:episode|ep|part|vol(?:ume)?|chapter|season)\.?\s*#?\s*)({_NUM})(?!\d)"
    rf"|(?<!\d)(\d{{1,6}})\s*(?:話|화|회)",
    re.IGNORECASE,
)
_CODE_RE = re.compile(r"(?<![a-z0-9])([a-z]{2,10})[-_](\d{2,7})(?![a-z0-9])", re.IGNORECASE)
_FORMATTED_CODE_RE = re.compile(
    r"(?<![a-z0-9])([a-z]{2,10})\s*[-_]?\s*(\d{2,7})(?![a-z0-9])", re.IGNORECASE
)
_CHINESE_DIGITS = str.maketrans("零〇一二三四五六七八九两兩", "0012345678922")


def _ordinal(value: str) -> int:
    digits = value.translate(_CHINESE_DIGITS)
    # A title can use e.g. 第十三話, 第十一集 or 第〇三集.
    total, pending = 0, 0
    for char in digits:
        if char in "十百":
            total += (pending or 1) * (100 if char == "百" else 10)
            pending = 0
        else:
            pending = 10 * pending + int(char)
    return total + pending


def _episodes(value: str) -> list[int]:
    return sorted(_ordinal(match[1] or match[2] or match[3]) for match in _EPISODE_RE.finditer(value))


def _unexpected_prefix(source: str, result: str, number: str) -> bool:
    if not number:
        return False
    text = normalize("NFKC", result).strip().casefold()
    expected = _FORMATTED_CODE_RE.fullmatch(normalize("NFKC", number).strip().casefold())
    bracketed = text.startswith(("[", "【", "("))
    prefix = _FORMATTED_CODE_RE.match(text, 1 if bracketed else 0)
    if not expected or not prefix or prefix.groups() == expected.groups():
        return False
    if not bracketed and not re.search(r"[-_]", prefix[0]) and (
        " " in prefix[0] or len(prefix[2]) < 3
    ):
        return False  # A title such as 'Apollo 13' is not a catalogue prefix.
    return prefix.groups() not in _FORMATTED_CODE_RE.findall(normalize("NFKC", source).casefold())


def needs_translation_review(value: str, original: str, number: str) -> bool:
    """Report suspicious historical replies without replacing user edits."""
    if not value:
        return False
    clean = normalize_translation_text(value)
    return bool(_is_refusal_text(clean) or _EXPLANATION_RE.search(clean)
                or _unexpected_prefix(original or "", clean, number))


def _number_mismatch(source: str, result: str, number: str = "") -> bool:
    """Protect explicit episode/catalogue IDs and unambiguous digit substitutions."""
    before = normalize("NFKC", source)
    after = normalize("NFKC", result)
    ids = set(_CODE_RE.findall(before.casefold()))
    if ids and not ids.issubset(_FORMATTED_CODE_RE.findall(after.casefold())):
        return True
    # A model may invent a catalogue ID even when the input was
    # just the title body. Only compare well-formed IDs at the start.
    if _unexpected_prefix(before, after, number):
        return True
    episodes = _episodes(before)
    if episodes:
        new_episodes = _episodes(after)
        if new_episodes:
            if episodes != new_episodes:
                return True
            before, after = _EPISODE_RE.sub("", before), _EPISODE_RE.sub("", after)
        elif not set(episodes).issubset({_ordinal(x) for x in re.findall(_NUM, after)}):
            return True
    # Arabic numbers can be reordered or written out in the target language.
    # Do not require quantities to keep their written form.
    original = re.findall(r"\d+", before)
    translated = re.findall(r"\d+", after)
    if original and len(original) == len(translated):
        return sorted(n.lstrip("0") for n in original) != sorted(n.lstrip("0") for n in translated)
    return False


def _incomplete(source: str, result: str, *, plot: bool) -> bool:
    """Catch clear omissions without requiring matching wraps or a fixed length."""
    def size(text):
        # Compare CJK glyphs and Latin text approximately, not raw UTF-8 bytes.
        return sum(3 if _is_han(c) or _is_kana(c) or _is_hangul(c) else 1
                   for c in text if c.isalnum())

    source_size = size(source)
    if source_size < 90:
        return False
    ratio = size(result) / source_size
    if ratio < 0.20:
        return True
    # Two very short paragraphs can legitimately become one compact sentence.
    if not plot or ratio >= 0.75 or (source_size < 120 and ratio >= 0.30):
        return False
    paragraphs = lambda text: len([line for line in text.splitlines() if line.strip()])
    sentences = lambda text: len(re.findall(r"[。！？!?]+|\.(?=\s|$)", text))
    before, after = paragraphs(source), paragraphs(result)
    source_sentences, result_sentences = sentences(source), sentences(result)
    return ((before > after and (source_sentences > result_sentences or ratio < 0.40))
            or (source_sentences >= 4 and result_sentences * 2 < source_sentences and ratio < 0.50))


def translation_result_issue(
    source: str,
    translated: str,
    locale: str | None,
    proper_terms: Iterable[str] | None = None,
    *, number: str = "",
) -> str | None:
    """Return a stable failure code when a model result is not a usable title."""
    source_text = normalize_translation_text(source)
    result = normalize_translation_text(translated)
    if not result:
        return "empty_response"
    if _is_refusal_text(result):
        return "refusal"
    if "\n\n" in result or _EXPLANATION_RE.search(result):
        return "explanatory_response"
    if len(result) > max(400, len(source_text) * 3):
        return "explanatory_response"
    if _comparison_key(normalize("NFKC", result)) == _comparison_key(normalize("NFKC", source_text)):
        return "source_echo"
    if not title_matches_target_language(result, locale, proper_terms):
        return "wrong_target_language"
    if _incomplete(source_text, result, plot=False):
        return "incomplete"
    if _number_mismatch(source_text, result, number):
        return "number_mismatch"
    return None


_PLOT_KANA_RUN = re.compile(r"[ぁ-ゖァ-ヺㇰ-ㇿ][ぁ-ゖァ-ヺㇰ-ㇿー]*")
_PLOT_CHINESE_CUES = re.compile(r"[这這她们們吗嗎让讓讲講说說還还]|[男女]主角|演[员員]")


def is_untranslated_japanese_plot(
    text: str, locale: str | None, proper_terms: Iterable[str] | None = None,
) -> bool:
    """Require Japanese text, not just a mismatch with the target language."""
    if normalize_locale(locale) == "ja":
        return False
    sample = normalize("NFKC", _strip_proper_terms(normalize_translation_text(text), proper_terms))
    # The middle dot and prolonged sound mark alone are not evidence of Japanese.
    first = _PLOT_KANA_RUN.search(sample)
    if not first or not _looks_japanese(sample):
        return False
    # Imported NFOs may have no actor list. A lone kana name in an otherwise
    # Chinese, English or Korean description is weak evidence of Japanese.
    if len(first[0]) <= 8 and not _PLOT_KANA_RUN.search(sample, first.end()):
        surrounding = sample[:first.start()] + sample[first.end():]
        if _has_hangul(surrounding) or _PLOT_CHINESE_CUES.search(surrounding):
            return False
        if sum(c.isascii() and c.isalpha() for c in surrounding) > max(8, len(first[0]) * 2):
            return False
    return True


def looks_like_short_saved_plot(
    source: str, saved: str, locale: str | None, proper_terms: Iterable[str] | None = None,
) -> bool:
    """Flag only clear size/sentence discrepancies. Never schedule a protected edit."""
    return bool(
        saved and len(source) >= 120 and len(saved) < len(source) * 0.6
        and is_untranslated_japanese_plot(source, locale, proper_terms)
        and _incomplete(source, saved, plot=True)
    )


def plot_needs_translation(
    text: str,
    locale: str | None,
    proper_terms: Iterable[str] | None = None,
) -> bool:
    """Return whether a multi-paragraph synopsis is outside the target language."""
    value = normalize_translation_text(text)
    if not value:
        return False
    single_space = re.sub(r"\s+", " ", value).strip()
    return not title_matches_target_language(
        single_space,
        locale,
        proper_terms,
    )


_QUOTED_KATAKANA_NAME = re.compile(r"(?:『[ァ-ヺー][ァ-ヺー・ \u3000]{1,39}』|《[ァ-ヺー][ァ-ヺー・ \u3000]{1,39}》)")


def _plot_language_sample(source: str, translation: str) -> str:
    """Keep quoted work names in the result, excluding exact copies only from script counts."""
    names = set(_QUOTED_KATAKANA_NAME.findall(source))
    if not names:
        return translation
    return _QUOTED_KATAKANA_NAME.sub(lambda m: "" if m[0] in names else m[0], translation)


def plot_translation_result_issue(
    source: str,
    translated: str,
    locale: str | None,
    proper_terms: Iterable[str] | None = None,
    *, number: str = "",
) -> str | None:
    """Validate a full synopsis translation without rejecting paragraphs.

    The title validator intentionally rejects blank lines and long outputs.
    A synopsis must allow both while still detecting refusals, source echoes,
    and output in the wrong target language.
    """
    source_text = normalize_translation_text(source)
    result = normalize_translation_text(translated)
    if not result:
        return "empty_response"
    if _is_refusal_text(result):
        return "refusal"
    if len(result) > max(1200, len(source_text) * 5) or _EXPLANATION_RE.search(result):
        return "explanatory_response"
    if _comparison_key(normalize("NFKC", result)) == _comparison_key(normalize("NFKC", source_text)):
        return "source_echo"
    prose = _plot_language_sample(source_text, result)
    language_sample = re.sub(r"\s+", " ", prose).strip()
    if not title_matches_target_language(
        language_sample,
        locale,
        proper_terms,
    ):
        return "wrong_target_language"
    if any(len(part) >= 24 and not title_matches_target_language(part, locale, proper_terms)
           for part in prose.splitlines() if part.strip()):
        return "wrong_target_language"
    if _incomplete(source_text, result, plot=True):
        return "incomplete"
    if _number_mismatch(source_text, result, number):
        return "number_mismatch"
    return None

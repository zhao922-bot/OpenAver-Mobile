"""
NFO 檔案工具函數。

提供底層工具函式供 gallery_scanner 和 nfo_updater 共用，
主要包含 sanitize_nfo_bytes（修正 NFO 中不合規的裸露 & 字元以通過 XML 解析）
及相關正則 pattern。
"""

import os
import re
from pathlib import Path

# CDATA 區塊 pattern（用於先拆出 CDATA 再對非 CDATA 部分 sanitize）
_CDATA_RE = re.compile(rb'<!\[CDATA\[.*?\]\]>', re.DOTALL)
# bare & pattern：只保留 XML 規範允許的 5 個 predefined entity + numeric reference
_BARE_AMP_RE = re.compile(rb'&(?!(?:amp|lt|gt|quot|apos);|#(?:\d+|x[0-9a-fA-F]+);)')


def sanitize_nfo_bytes(raw: bytes) -> bytes:
    """
    修正非法 bare '&'，讓 malformed XML 可被解析。
    在 bytes 層級操作，不破壞原始編碼。

    只對 CDATA 以外的區域做替換：
    - 保留：&amp; &lt; &gt; &quot; &apos; &#123; &#xAB;
    - 保留：CDATA 區塊內容原封不動（CDATA 內的 & 是合法的）
    - 替換：其餘 bare &（&t=、&nbsp;、&hellip; 等）→ &amp;
    """
    # 無 CDATA 的快速路徑（NFO 幾乎不會有 CDATA）
    if b'<![CDATA[' not in raw:
        return _BARE_AMP_RE.sub(b'&amp;', raw)

    # 有 CDATA：逐段處理，CDATA 區塊原封不動
    result = []
    last_end = 0
    for m in _CDATA_RE.finditer(raw):
        # CDATA 前的普通區域：sanitize
        result.append(_BARE_AMP_RE.sub(b'&amp;', raw[last_end:m.start()]))
        # CDATA 區塊：原封不動
        result.append(m.group())
        last_end = m.end()
    # 最後一段普通區域
    result.append(_BARE_AMP_RE.sub(b'&amp;', raw[last_end:]))
    return b''.join(result)


def find_sidecar_nfos(video_path) -> list[Path]:
    """找出與影片同名的 NFO sidecar，副檔名大小寫不敏感。

    Android／Linux 的檔案系統區分大小寫；由 Windows 拷入的 ``.NFO`` 不能被
    只查 ``with_suffix('.nfo')`` 的舊路徑漏掉。先回傳精確同名候選，若沒有才
    做大小寫不敏感比對。結果排序固定，讓呼叫端能區分單檔與多檔歧義。
    """
    path = Path(video_path)
    expected_stem = path.stem
    try:
        entries = list(os.scandir(path.parent))
    except OSError:
        return []

    matches: list[Path] = []
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        stem, ext = os.path.splitext(entry.name)
        if ext.lower() != ".nfo":
            continue
        if stem.casefold() == expected_stem.casefold():
            matches.append(Path(entry.path))
    return order_sidecar_nfos(expected_stem, matches)


def order_sidecar_nfos(expected_stem: str, matches: list[Path]) -> list[Path]:
    """Apply the same tie-breakers to direct and indexed case-folded matches."""
    exact = [candidate for candidate in matches if candidate.stem == expected_stem]
    return sorted(
        exact or matches,
        key=lambda candidate: (
            candidate.suffix != ".nfo",
            candidate.name.casefold(),
        ),
    )

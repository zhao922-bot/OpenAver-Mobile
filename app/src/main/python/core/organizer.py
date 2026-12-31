"""
Organizer 模組 - 檔案整理功能（重命名、資料夾、封面、NFO）
從 jav_scraper.py 簡化而來，只處理檔案操作，不含搜尋功能
"""

import os
import re
import sys
import shutil
import threading
import time
import io
import requests
import html
from pathlib import Path
from PIL import Image
from typing import Callable, Optional, Dict, Any, List, Tuple
from urllib.parse import urlparse

from core import android_storage
from core import mobile_organize_parts
from core.android_storage import AndroidStorageError, AndroidStoragePermissionError, AndroidStorageWriteError
from core.atomic_write import atomic_move, atomic_write
from core.config import STEM_IMAGE_MODES
from core.cover_attributes import effective_tags
from core.cover_layout import resolve_cover_target, same_target_verdict
from core.image_codec import decode_image_payload, looks_like_image
from core.image_host_policy import codec_for_host
from core.media_io import (
    copy_file as _copy_file_with_mobile_fallback,
    ensure_directory,
    write_bytes as _write_image_payload,
)
from core.multipart_tokens import (
    detect_multipart_token as _detect_multipart_token,
    is_multipart_keyword as _is_multipart_kw,
    release_tail as _release_tail,
    strip_part_token as _strip_part_token,
)
from core.path_utils import normalize_path, is_fs_path_under_dir
from core.scrapers.utils import has_chinese, check_subtitle, strip_subtitle_markers, normalize_number_impl
from core.focal import device_state, requires_face_detection
from core.focal.subprocess_runner import run_detection
from core.logger import get_logger
from core.platform_info import is_synology, DSM_PERMISSION_HINT
from core.proxy_policy import proxy_kwargs
from core.rename_names import _sidecar_matches
from core.video_extensions import DEFAULT_VIDEO_EXTENSIONS

logger = get_logger(__name__)


# HTTP 請求設定
REQUEST_TIMEOUT = 30
CONNECT_TIMEOUT = 5  # CD-126-5c：只縮 connect；可達 host 的 handshake ≪ 5s
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
}

# Process-level failed-host memory (CD-126-5 / 5b / 5c). Key = (scheme, hostname, port).
_HOST_FAILURE_TTL = 300
_failed_hosts: Dict[Tuple[str, str, int], float] = {}
_failed_hosts_lock = threading.Lock()
_now = time.monotonic  # injectable clock for TTL tests (no sleep)


def sanitize_filename(name: str) -> str:
    """清理檔名中的非法字元"""
    illegal_chars = ['<', '>', ':', '"', '/', '\\', '|', '?', '*']
    for char in illegal_chars:
        name = name.replace(char, ' ')
    name = re.sub(r'\s+', ' ', name).strip()
    return name


def _strip_windows_trailing(name: str) -> str:
    # Win32 directory creation silently strips trailing dots/spaces, so target
    # path string and on-disk name diverge → shutil.move WinError 3. See #31.
    if sys.platform == 'win32':
        return name.rstrip('. ')
    return name


def truncate_title(title: str, max_len: int = 50) -> str:
    """截斷標題長度"""
    if not title:
        return ''
    if len(title) <= max_len:
        return title
    return _strip_windows_trailing(title[:max_len - 3] + '...')


def truncate_to_chars(text: str, max_chars: int = 60) -> str:
    """按字符截斷，確保不超過指定長度"""
    if max_chars <= 0:
        return ''
    if max_chars <= 3:
        return text[:max_chars]
    if len(text) <= max_chars:
        return text
    return _strip_windows_trailing(text[:max_chars - 3] + '...')


def clean_source_suffix(text: str) -> str:
    """清除無意義的來源後綴"""
    patterns = [
        r'\s*-\s*Jable\s*TV.*$',
        r'\s*-\s*Jable.*$',
        r'\s*-\s*Hayav\s*AV.*$',
        r'\s*-\s*Hayav.*$',
        r'\s*-\s*MissAV.*$',
        r'\s*-\s*J片.*$',
        r'\s*-\s*免費.*$',
        r'\s*-\s*Netflav.*$',
        r'\s*-\s*AV看到飽.*$',
        r'\s*-\s*Free\s*Japan.*$',
        r'\s*-\s*Streaming.*$',
        r'\s*-\s*[A-Za-z]{1,3}\.?$',
        r'\s*-\s*$',
        r'\s+-\d+$',
    ]
    for p in patterns:
        text = re.sub(p, '', text, flags=re.IGNORECASE)
    return text.strip()


def extract_chinese_title(filename: str, number: str, actors: List[str] = None) -> Optional[str]:
    """
    從檔名提取原始中文片名

    Args:
        filename: 檔案名稱（不含路徑）
        number: 番號
        actors: 演員名單（用於移除）

    Returns:
        提取的中文片名，如果沒有則返回 None
    """
    if not filename:
        return None

    # 移除副檔名
    name = os.path.splitext(filename)[0]

    # 移除番號（各種格式）
    if number:
        name = re.sub(rf'\[?{re.escape(number)}\]?\s*', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\[?[A-Za-z]{2,7}-?\d{3,5}\]?\s*', '', name)

    # 清除來源後綴
    name = clean_source_suffix(name)

    # 清理多餘空格
    name = re.sub(r'\s+', ' ', name).strip()

    # 剝除字幕標記（bracket / 純文字 / -C 後綴）
    name = strip_subtitle_markers(name)

    # 移除開頭和結尾的演員名
    if actors:
        for actor in actors:
            name = re.sub(rf'^{re.escape(actor)}\s*-\s*', '', name)
            name = re.sub(rf'\s+{re.escape(actor)}$', '', name)

    # 移除結尾可能的 2-4 字中文名（演員名）
    name = re.sub(r'\s+[\u4e00-\u9fff]{2,4}$', '', name)

    name = name.strip()

    # 只有包含中文才返回
    if name and has_chinese(name):
        return name

    return None


def _detect_suffixes(filename: str, keywords: list) -> str:
    """
    從原始檔名偵測版本標記關鍵字。
    邊界正則避免 -cd1 匹配 -cd10。
    """
    lower = filename.lower()
    matched = []
    for kw in keywords:
        kw_lower = kw.lower().strip()
        if not kw_lower:
            continue
        if re.search(re.escape(kw_lower) + r'(?=[-_.\s]|$)', lower):
            matched.append(kw_lower)
    return ''.join(matched)


# ---------------------------------------------------------------------------
# B2：標題 junk-validation + 前綴剝除 helpers（plan-72c FIX A / FIX B）
# ---------------------------------------------------------------------------

def _extracted_has_organize_junk(
    extracted: str,
    number: str,
    metadata: dict,
    config: dict,
) -> bool:
    """
    判斷 extract_chinese_title 的結果是否殘留 organize 模板 artifact。
    回 True（= 應丟棄 extracted）IFF 以下任一命中：
      (i)  日期 token：YYYY[-.]MM[-.]DD 格式
      (ii) 刮削 maker 殘留：maker 非空且出現在提取結果中（大小寫不敏感）
      (iii) suffix token 殘留：config['suffix_keywords'] 中帶前導 '-' 的 token
            以整段帶 dash 比對（不去 dash），尾端加 boundary——
            避免誤殺生檔 standalone '4K'（B-1）。
    mode-agnostic：不讀 external_manager。
    """
    if not extracted:
        return False

    # (i) 日期 token
    if re.search(r'\d{4}[-.]\d{2}[-.]\d{2}', extracted):
        return True

    # (ii) maker 殘留（非空才比對）
    maker = (metadata.get('maker') or '').strip()
    if maker and maker.lower() in extracted.lower():
        return True

    # (iii) suffix token 殘留（保留前導 '-'，帶 boundary）
    for kw in config.get('suffix_keywords', []):
        kw_l = kw.lower().strip()
        if not kw_l:
            continue
        if re.search(re.escape(kw_l) + r'(?=[-_.\s]|$)', extracted.lower()):
            return True

    return False


def _strip_num_prefixes(s: str, number: str) -> str:
    """
    迴圈剝除字串開頭的番號前綴層，直到 fixpoint。
    支援 bracket 形式 [number] 及裸 number（後接非英數邊界）。
    使用 re.escape(number) 防特殊番號（如 FC2-PPV-123）。
    邊界 guard 保證不 over-strip 真標題、不誤命中 ABC-1234 開頭的 ABC-123。
    """
    if not s or not number:
        return s
    _re = re.compile(
        r'^(?:\[' + re.escape(number) + r'\]|' + re.escape(number) + r'(?![0-9A-Za-z]))[\s\-_]*',
        re.IGNORECASE,
    )
    while s:
        nxt = _re.sub('', s, count=1)
        if nxt == s:
            break
        s = nxt
    return s


# ---------------------------------------------------------------------------
# 多段（multi-part）token 偵測與剝除（CD-8 / plan-72b §1.4）
# ---------------------------------------------------------------------------

_VR_UNIQUE: frozenset = frozenset({
    'mkx200', 'mkx220', 'vrca220', 'rf52', 'fisheye190', 'fisheye',
    'f180', '180f', '180x180', 'eac360', '360eac', 'mono180', '180mono',
    'mono360', '360mono', '3dh', '3dv', 'lrf', 'sbsf', 'fsbs', 'hsbs',
    'tbf', 'ftab', 'htab',
})

_VR_AMBIGUOUS: frozenset = frozenset({
    '180', '360', 'sbs', 'lr', 'rl', 'tb', 'bt', 'ou',
})


def _detect_vr_cluster(filename: str) -> Optional[str]:
    """
    偵測檔名中的 VR 投影 token cluster，回傳首個~末個 confirmed run 的 raw 子字串。
    無 VR token 或不滿足共現條件時回傳 None（守零變化）。

    演算法（CD-68-1/2/3，Codex P2 修正）：
    1. 去副檔名取 stem
    2. 以 [_.-空格[]()] 為分隔符切詞，取 (token, start, end) 序列
    3. 逐 token 分類：unique / ambiguous / none
    4. 將連續的 VR token（unique 或 ambiguous，中間無 none token）聚成 maximal run。
       遇到 none token 立即斷開當前 run。
    5. 每個 run 的「confirmed」條件：含 ≥1 unique 或 ≥2 ambiguous。
       單一孤立 ambiguous 自成一 run，不 confirmed。
    6. 無任何 confirmed run → return None。
    7. 有 confirmed run → 回傳「第一個 confirmed run 的首 token start」到
       「最後一個 confirmed run 的末 token end」之間的 raw 子字串（stem[start:end]）。

    共現限定在連續 run 內（high-precision「same cluster」契約），
    取代原 whole-stem min/max（Codex P2 修正）。
    """
    stem = os.path.splitext(filename)[0]
    tokens = [(m.group(), m.start(), m.end()) for m in re.finditer(r'[^_.\-\s\[\]()]+', stem)]

    # 建立每個 token 的 VR 類別
    classified = []  # (tok, s, e, kind)  kind: 'unique' | 'ambiguous' | 'none'
    for tok, s, e in tokens:
        low = tok.lower()
        if low in _VR_UNIQUE:
            classified.append((tok, s, e, 'unique'))
        elif low in _VR_AMBIGUOUS:
            classified.append((tok, s, e, 'ambiguous'))
        else:
            classified.append((tok, s, e, 'none'))

    # 聚成 maximal 連續 VR run（none token 斷開）
    runs = []  # list of [(tok, s, e, kind), ...]
    current_run = []
    for entry in classified:
        _, _, _, kind = entry
        if kind != 'none':
            current_run.append(entry)
        else:
            if current_run:
                runs.append(current_run)
                current_run = []
    if current_run:
        runs.append(current_run)

    # 判斷每個 run 是否 confirmed
    confirmed_runs = []
    for run in runs:
        has_unique = any(kind == 'unique' for _, _, _, kind in run)
        ambiguous_count = sum(1 for _, _, _, kind in run if kind == 'ambiguous')
        if has_unique or ambiguous_count >= 2:
            confirmed_runs.append(run)

    if not confirmed_runs:
        return None

    # 只取第一個 confirmed run（避免兩個被 non-VR token 隔開的 confirmed run
    # 被 span 在一起、把中間非 VR 文字包進 cluster，Codex P3）。
    # 真實 VR 命名 cluster 為單一連續 run；多 confirmed run 屬非常規命名。
    first_run = confirmed_runs[0]
    start = first_run[0][1]    # 首 token start
    end = first_run[-1][2]     # 末 token end
    return stem[start:end]


FALLBACKS = {
    'actor':  '未知女優',
    'actors': '未知女優',
    'maker':  '未知片商',
    'title':  '未知標題',
    'date':   '未知日期',
    'year':   '未知年份',
    'month':  '未知月份',
    'day':    '未知日',
}


def format_string(template: str, data: Dict[str, Any], use_fallback: bool = False) -> str:
    """
    根據模板格式化字串

    支援變數:
    - {num}: 番號
    - {title}: 標題
    - {actor}: 第一位演員
    - {actors}: 所有演員
    - {maker}: 片商
    - {date}: 發行日期
    - {year}: 年份
    - {month}: 月份（2位）
    - {day}: 日（2位）
    - {suffix}: 版本後綴（Fix-1）

    Args:
        use_fallback: True 時空值使用 FALLBACKS（僅資料夾層級傳 True）。
                      False 時空值保持空字串（檔名格式用，避免 [未知片商] 等雜訊）。
    """
    result = template
    fb = FALLBACKS if use_fallback else {}

    # 番號（保證非空，不需 fallback）
    result = result.replace('{num}', data.get('number', ''))

    # 標題
    title = data.get('title', '') or fb.get('title', '')
    result = result.replace('{title}', title)

    # 演員
    actors = data.get('actors', [])
    if actors:
        result = result.replace('{actor}', actors[0])
        result = result.replace('{actors}', ', '.join(actors))
    else:
        result = result.replace('{actor}', fb.get('actor', ''))
        result = result.replace('{actors}', fb.get('actors', ''))

    # 片商
    maker = data.get('maker', '') or fb.get('maker', '')
    result = result.replace('{maker}', maker)

    # 日期
    date = str(data.get('date') or '')
    result = result.replace('{date}', date or fb.get('date', ''))
    result = result.replace('{year}', date[:4] if date else fb.get('year', ''))
    result = result.replace('{month}', date[5:7] if len(date) >= 7 else fb.get('month', ''))
    result = result.replace('{day}',   date[8:10] if len(date) >= 10 else fb.get('day', ''))

    # 後綴（Fix-1，空值就是空字串，不需 fallback）
    result = result.replace('{suffix}', data.get('suffix', ''))

    return sanitize_filename(result.strip())


def _poster_window_ratio(w: int, h: int) -> Optional[float]:
    """算出 crop_to_poster 分支2/3 的裁切窗比例（餵給 detect_focal / crop_image_position 用）。

    分支1（h/w >= 1.4，已直向、不裁）回 None。
    分支2（1.0 <= h/w < 1.4，方形/無碼）：置中窗寬 int(h/1.5)，比例化為 int(h/1.5)/h。
    分支3（h/w < 1.0，標準橫向/有碼）：右裁起點 int(w/1.9)，窗比例化為 (w-int(w/1.9))/h。

    只負責算「要餵給偵測/平移的比例」，不參與退化路（gate False／無臉）實際裁切算式
    ——那條路徑維持既有原碼一字不動，避免 float round-trip 造成 byte-for-byte 位移。
    """
    ratio = h / w
    if ratio >= 1.4:
        return None
    elif ratio >= 1.0:
        return int(h / 1.5) / h
    else:
        return (w - int(w / 1.9)) / h


_DETECT_TIMEOUT_S = 5.0  # CD-152b-4 / D2: unattended batch path④ hard-cap


def crop_to_poster(src_path: str, dst_path: str, number: str = '', maker: str = '') -> bool:
    """
    從橫向封面裁切直向海報（Jellyfin poster）。

    裁切模式（純比例自動判斷）：
    - h/w >= 1.4 → 已是直向，直接複製
    - h/w >= 1.0 → 方形（FC2/無碼），裁中間（寬度 = h/1.5，置中）
    - h/w <  1.0 → 標準橫向（有碼），裁右側（起點 = w/1.9 ≈ 右47%）

    無碼片（gate 命中）會 inline 跑一次 pigo 人臉偵測，把上述裁切窗平移到臉的位置
    （CD-5：只平移既有窗，不改窗寬）；有碼／偵測不到臉／未傳 number 三條退化路
    完全落回既有裁法，poster 位元級不變（spec-101 §3.2 stateless：不讀寫 DB 焦點）。
    """
    try:
        with Image.open(src_path) as img:
            w, h = img.size
            ratio = h / w

            if ratio >= 1.4:
                _copy_file_with_mobile_fallback(src_path, dst_path)
                return True

            r_window = _poster_window_ratio(w, h)

            focal = None
            if requires_face_detection(normalize_number_impl(number), maker):
                outcome = run_detection(
                    src_path, r_window, job_key=src_path, timeout_s=_DETECT_TIMEOUT_S,
                    pre_spawn_check=device_state.is_disabled, on_outcome=device_state.record_outcome,
                )
                if outcome.kind == "FOUND":
                    focal = outcome.focal

            rgb = img.convert("RGB")
            if ratio >= 1.0:
                crop_w = int(h / 1.5)
                default_x0 = (w - crop_w) // 2
            else:
                crop_w = w - int(w / 1.9)
                default_x0 = int(w / 1.9)

            if focal is not None:
                # CD-5「只平移既有窗，不改窗寬」：用與退化路完全相同的整數 crop_w，只把 x0 平移到臉，
                # 不經 crop_image_position 的 float ratio→px round-trip（會 ±1px 改窗寬/比例，Codex PR#110 P2）。
                x0 = max(min(int(w * focal[0]) - crop_w // 2, w - crop_w), 0)
            else:
                x0 = default_x0

            cropped = rgb.crop((x0, 0, x0 + crop_w, h))

            buffer = io.BytesIO()
            cropped.save(buffer, 'JPEG', quality=95, subsampling=0)
            _write_image_payload(dst_path, buffer.getvalue())
            return True
    except Exception as e:
        logger.warning(f"[!] crop_to_poster 失敗: {e}")
        return False


def generate_jellyfin_images(cover_path: str, base_stem: str, number: str = '', maker: str = '') -> dict:
    """為單部影片產生 Jellyfin poster + fanart（供批次補齊用）。

    Args:
        cover_path: 封面圖片的完整檔案系統路徑
        base_stem: 目標檔名 stem（不含副檔名，已移除 -poster/-fanart 後綴）

    同檔情境（CD-112-8 / feature/112 T2c；Codex PR review 三輪 P1 逐步收斂而成）
    ——**兩個 slot 都必須先用 `cover_layout.same_target_verdict()` preflight，
    絕不可只靠底層函式自己的同檔偵測**：

    - **共同的 preflight（`same_target_verdict`）**：字串相等 **或**
      `os.path.samefile`；回傳 `(is_same, certain)` 雙訊號（Stage 2 review P1，
      2026-08-04，推翻前身 `is_same_target` 單一布林設計）——`is_same` 決定
      要不要跳過寫入，`certain` 決定能不能把這格宣稱成功。**未知 `OSError`
      （權限被拒／網路磁碟逾時／短暫 I/O 錯誤）時 `is_same=True, certain=False`**：
      寧可少產一張衍生圖也不冒毀損原檔的險，但同時**不得謊報成功**——`result[...]`
      必須落在 `certain`，不能不分青紅皂白地落在 `is_same`（理由見該函式
      docstring：混成同一個布林時，未知錯誤會被 `readonly_producer.py` 轉成
      `generate_nfo(has_poster=True, ...)`，NFO 寫出指向不存在檔案的懸空 tag；
      `_clean_stale_singletons` 也會因此把舊檔當「已被新檔取代」而刪掉，兩者
      同時發生就是「新的沒產出、舊的被砍」的洞）。

    - **fanart（`copy2`）**：preflight 判定「不同檔」之後**另加**
      `except shutil.SameFileError`，承接「preflight 通過之後、`copy2` 執行之前
      才變成同檔」的 race。
      ⚠️ **`SameFileError` 不能取代 preflight**（Codex PR review 第三輪 P1，已實測
      重現）：`shutil.copyfile` 靠 `shutil._samefile()` 判同檔，而後者
      （`/usr/lib/python3.12/shutil.py:214`）把 `os.path.samefile` 的**任何
      `OSError` 吞掉並回傳 `False`** → `copyfile` 照常往下走、以 `'wb'` 開啟 dst
      → **截斷共用的 inode**。實測：hardlink 別名 + `samefile` 拋 `PermissionError`
      → 封面 **7427 bytes → 0 bytes**，而回傳值仍是 `fanart: True`。
      也就是說 `SameFileError` 只保護「`samefile()` 成功辨識出同檔」那一種情況，
      未知錯誤下它完全不會被觸發。

    - **poster（`crop_to_poster`）**：只有 preflight，**沒有** race backstop——
      `crop_to_poster` 不是單純複製，是**讀了就地裁切存檔**，不會拋「動作前失敗」
      的訊號；src/dst 同檔時它會直接把裁切結果寫回同一個檔案（實測
      800×538 → 379×538、md5 改變），沒有事後補救的可能，直接違反 prd.md
      技術決策 #6 承重牆「衍生產物不回寫原檔」。
      可達路徑：外部庫某片只有 `<stem>-poster.jpg` → `find_cover_image` L1 miss、
      L1.5 命中 `-poster`（`core/gallery_scanner.py:499`）→ DB `cover_path` 指向該檔；
      或外部庫工具（MDCX/Javinizer 等）把 `<stem>-poster.jpg` 建成 `<stem>.jpg` 的
      hardlink／symlink，DB `cover_path` 仍指向 `<stem>.jpg`，字串因此不相等。

    **兩側的差別只在 race backstop，不在 preflight**：`copy2` 有「動作前失敗」的
    訊號可以補接，`crop_to_poster` 沒有。**不要把任一側的 preflight 拿掉**——
    本函式在 review 過程中曾經把 fanart 的 preflight 拔掉、只留 `SameFileError`，
    當場被上面那條 0-byte 毀損打回。
    """
    result = {'fanart': False, 'poster': False}

    fanart_path = base_stem + '-fanart.jpg'
    poster_path = base_stem + '-poster.jpg'

    # fanart = 原圖複製。preflight（same_target_verdict）不可省——shutil 內部的
    # _samefile() 會把 os.path.samefile 的未知 OSError 吞成 False 並照常寫入，
    # 對同 inode 別名會截斷原檔（見上方 docstring「同檔情境」段落的實測）。
    # SameFileError 只是 preflight 之後才變成同檔的 race backstop，不是替代品；
    # 它繼承 OSError/Exception，必須排在 except Exception 之前才不會被吃掉。
    is_same, certain = same_target_verdict(cover_path, fanart_path)
    if is_same:
        # 只有確定同檔（certain=True）才敢宣稱成功；未知 OSError 之下 is_same
        # 仍是 True（跳過寫入），但 certain=False，result['fanart'] 老實回 False。
        result['fanart'] = certain
        if certain:
            result['fanart_path'] = fanart_path
    else:
        try:
            _copy_file_with_mobile_fallback(cover_path, fanart_path)
            result['fanart'] = True
            result['fanart_path'] = fanart_path
        except shutil.SameFileError:
            result['fanart'] = True
            result['fanart_path'] = fanart_path
        except Exception as e:
            logger.warning(f"[!] generate_jellyfin_images fanart 複製失敗: {e}")

    # poster = 裁切；src/dst 同檔（字串相等或 inode 別名）代表這張本來就是 poster，
    # 不該再裁一次（絕不可就地寫）
    is_same, certain = same_target_verdict(cover_path, poster_path)
    if is_same:
        result['poster'] = certain
        if certain:
            result['poster_path'] = poster_path
    elif crop_to_poster(cover_path, poster_path, number=number, maker=maker):
        result['poster'] = True
        result['poster_path'] = poster_path

    return result


def _host_key(url: str) -> Optional[Tuple[str, str, int]]:
    """Failure-memory key: (scheme, hostname, effective_port)。組不出就回 None。

    Stage 2 review P3-1：`urlparse(...).port` 對非數字 port（`http://h:abc/x.jpg`）
    **拋 ValueError**，而唯一的呼叫點 `download_image()` 的 `skip_primary = ...`
    那行不在任何 try 內——例外會一路穿出 `organize_file()`，而那時
    `shutil.move()`（:1219）**已經把影片檔搬到新資料夾了**，NFO 卻還沒寫。
    使用者看到「整理失敗」，但檔案在新位置、資料夾是半成品，得自己收拾。
    改動前這種髒網址只會讓封面抓不到，整理照樣完成——所以這是本 branch 引入的回歸。
    回 None 即代表「這個網址沒有可記憶的 host」，兩個消費端都已經吃 None。
    """
    try:
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        hostname = (parsed.hostname or "").lower()
        if not scheme or not hostname:
            return None
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        return None
    return (scheme, hostname, port)


def _host_recently_failed(key: Optional[Tuple[str, str, int]]) -> bool:
    if key is None:
        return False
    now = _now()
    with _failed_hosts_lock:
        expiry = _failed_hosts.get(key)
        if expiry is None:
            return False
        if now >= expiry:
            _failed_hosts.pop(key, None)
            return False
        return True


def _record_host_failure(key: Optional[Tuple[str, str, int]]) -> None:
    if key is None:
        return
    expiry = _now() + _HOST_FAILURE_TTL
    with _failed_hosts_lock:
        _failed_hosts[key] = expiry
    logger.debug("image host connect failure recorded: %s (ttl=%ss)", key, _HOST_FAILURE_TTL)


def build_download_headers(url: str, referer: str = "") -> dict:
    headers = HEADERS.copy()
    effective_referer = referer
    if not effective_referer:
        if "javbus.com" in url:
            effective_referer = "https://www.javbus.com/"
        elif "dmm.co.jp" in url:
            effective_referer = "https://www.dmm.co.jp/"
        elif "jav321.com" in url:
            effective_referer = "https://www.jav321.com/"
        elif "javdb.com" in url:
            effective_referer = "https://javdb.com/"
    if effective_referer:
        headers["Referer"] = effective_referer
    return headers


class ImageTargetChanged(RuntimeError):
    """The library record no longer belongs to this image request."""


def _attempt_download_image(
    url: str,
    save_path: str,
    referer: str = "",
    *,
    short_connect: bool = False,
    diagnostics: Optional[dict] = None,
    target_valid: Optional[Callable[[], bool]] = None,
) -> bool:
    """Try one URL. Record host only on connect-stage failures.

    `short_connect` 只在「這次嘗試有代理可退」時為 True（CD-126-6 ＋ Codex PR review P2）。

    **為什麼不無條件縮**：AC-5 要求非 metatube 來源「逐字元相同」。沒有 fallback 的
    呼叫端（自家 9 源）縮成 5 秒 connect **等於改變結果**——連線慢但 TCP 接得起來的
    使用者會從「30 秒後成功」變成「5 秒失敗」，而且**沒有代理可以救**。
    短逾時的收益只存在於「失敗了還有第二條路」的情境，成本卻落在沒有第二條路的人身上。
    """
    def mark(reason: str, **fields) -> None:
        if diagnostics is not None:
            diagnostics.update({"reason": reason, **fields})

    if diagnostics is not None:
        diagnostics.update({
            "url": url,
            "host": (urlparse(url).hostname or "") if url else "",
            "success": False,
        })
    from core.image_host_policy import SafeImageFetchError, fetch_safe_image

    headers = build_download_headers(url, referer)
    timeout = (CONNECT_TIMEOUT, REQUEST_TIMEOUT) if short_connect else REQUEST_TIMEOUT
    try:
        payload, _content_type, _final_url = fetch_safe_image(
            url,
            headers=headers,
            timeout=timeout,
            min_bytes=1001,
            req_mod=requests,
            request_kwargs=proxy_kwargs('image', url=url),
            require_magic=True,
        )
        if target_valid is not None and not target_valid():
            raise ImageTargetChanged
        _write_image_payload(save_path, payload)
        if diagnostics is not None:
            diagnostics.update({
                "reason": "success",
                "success": True,
                "http_status": 200,
                "bytes": len(payload),
            })
        return True
    except SafeImageFetchError as e:
        if e.reason == "http_error" and e.status_code is not None:
            logger.warning(
                "[!] 下載圖片失敗: HTTP %s host=%s",
                e.status_code, (urlparse(url).hostname or ""),
            )
            mark("http_error", http_status=e.status_code, bytes=e.content_length)
        elif e.reason == "payload_too_small":
            logger.warning(
                "[!] 下載圖片失敗: payload too small (%d bytes) host=%s",
                e.content_length, (urlparse(url).hostname or ""),
            )
            mark("payload_too_small", http_status=e.status_code or 200, bytes=e.content_length)
        else:
            logger.warning("[!] 下載圖片失敗（%s）host=%s", e.reason, (urlparse(url).hostname or ""))
            mark(e.reason, http_status=e.status_code, bytes=e.content_length)
    except requests.exceptions.ConnectionError as e:
        # ConnectTimeout is a ConnectionError subclass; ReadTimeout is not.
        _record_host_failure(_host_key(url))
        logger.warning(f"[!] 下載圖片失敗: {e}")
        mark("connection_error", detail=str(e))
    except requests.exceptions.Timeout as e:
        logger.warning(f"[!] 下載圖片失敗: {e}")
        mark("timeout", detail=str(e))
    except Exception as e:
        from core.android_storage import AndroidStorageError

        if isinstance(e, (AndroidStorageError, ImageTargetChanged)):
            raise
        logger.warning(f"[!] 下載圖片失敗: {e}")
        mark("write_or_request_error", detail=f"{type(e).__name__}: {e}")
    return False


def download_image(
    url: str,
    save_path: str,
    referer: str = "",
    fallback_url: str = "",
    diagnostics: Optional[dict] = None,
    target_valid: Optional[Callable[[], bool]] = None,
) -> bool:
    """下載圖片。

    metatube 的 `/v1/images/` 會重新編碼 JPEG（實測 +3% 體積、尺寸不變），所以先試原址，取不到才用代理副本。
    """
    attempts = []

    def attempt(candidate: str, *, short_connect: bool = False) -> bool:
        detail = {}
        ok = _attempt_download_image(
            candidate,
            save_path,
            referer,
            short_connect=short_connect,
            diagnostics=detail, target_valid=target_valid,
        )
        attempts.append(detail)
        return ok

    if not url:
        if diagnostics is not None:
            diagnostics.update({
                "reason": "invalid_url",
                "attempts": attempts,
                "success": False,
            })
        return False

    # CD-126-8: original-first; proxy is a re-encoded JPEG rescue copy.
    skip_primary = bool(fallback_url) and _host_recently_failed(_host_key(url))

    try:
        if not skip_primary:
            # 只有「有代理可退」的那一次原址嘗試才用短 connect（見 _attempt_download_image
            # 的 docstring）。沒有 fallback 時逐字元維持改動前的 timeout=REQUEST_TIMEOUT。
            if attempt(url, short_connect=bool(fallback_url)):
                return True
            if not fallback_url:
                return False
            # 代理那一次用正常 timeout（plan §2.3）——它通常在區網內，且已經是最後一條路。
            return attempt(fallback_url)
        return attempt(fallback_url)
    finally:
        if diagnostics is not None:
            diagnostics["attempts"] = attempts
            diagnostics["success"] = any(
                bool(item.get("success")) for item in attempts
            )
            if attempts:
                diagnostics["reason"] = attempts[-1].get("reason", "download_failed")


# NFO-CTRL-01（PR #191 CodeRabbit F1/加固；BE-GUARD-01：閘門寫在 sink，不寫在上游白名單）：
# XML 1.0 合法字元只有 \t(0x09) \n(0x0A) \r(0x0D) 與 0x20 以上（另排除 surrogate 區段
# 0xD800–0xDFFF 與 0xFFFE/0xFFFF）。含裸控制字元（\x07/\x0b/\x0c/\x1b/\x00 等）的欄位值
# 目前會讓 generate_nfo() 寫出成功（回 True）但整份 XML 解析失敗——ET.parse 與
# core.nfo_updater.parse_nfo 都讀不到任何欄位，Jellyfin/Kodi/OpenAver 自己全部看不到。
# 這是既有病（core/enricher.py:528 批次補完／進階重刮早就會把 _summary 寫進 <plot>），
# 本次一併在唯一 sink（generate_nfo）收斂，不分兩處補。
_ILLEGAL_XML_CHARS_RE = re.compile(
    '[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]'
)


def _strip_illegal_xml_chars(value):
    """剝除字串裡 XML 1.0 不合法的字元，保留 \\t/\\n/\\r（簡介換行不可被吃掉）。

    **非字串一律先收斂成字串**（`None` → `''`，其餘 → `str(value)`）。理由與
    147c-T2 的 `<rating>` 型別防護同一條（BE-GUARD-01：閘門寫在 sink）：
    `POST /api/scrape-single` 對 `metadata` **零驗證**（`web/routers/scraper.py:222`，
    與 `enrich_single` 的嚴格白名單不對稱），AI 送 `{"_summary": null}` 進來時
    `metadata.get('_summary', '')` 會回 `None`（key 存在，default 不生效），
    而 `generate_nfo()` 在 `atomic_move()` **之後**才跑 —— `html.escape(None)` 拋
    `AttributeError` 會讓畫面顯示「整理失敗」，但影片檔其實已經改名搬走了。
    CodeRabbit PR #191 的 P2 提對了這條鏈，只是把觸發前提歸給 scraper 端
    （`Video.summary` 是 `str = Field(default='')` 且 frozen，那半確實不可能）。
    """
    if value is None:
        return ''
    if not isinstance(value, str):
        value = str(value)
    return _ILLEGAL_XML_CHARS_RE.sub('', value)


def _clean_xml_str_list(value):
    """把「應該是字串清單」的參數收斂成乾淨的 list[str]，非清單一律回 `[]`。

    與 `_strip_illegal_xml_chars()` 同一條理由（BE-GUARD-01：閘門寫在 sink），
    但守的是**容器型別**而不是元素內容：`POST /api/scrape-single` 對 `metadata`
    零驗證，送 `{"user_tags": 123}` 進來時 `core/organizer.py` 是在
    **`atomic_move()` 之後**才取出 user_tags 交給 `generate_nfo()`，而
    `user_tags or []` 會原樣保留非零整數 ⇒ 迭代整數拋 `TypeError`
    ⇒ 又是「畫面說整理失敗、但影片檔已經搬走」。
    bare `str` 也會被擋掉（否則會被逐字元迭代成一堆單字元 tag）。
    """
    if not isinstance(value, (list, tuple)):
        return []
    return [_strip_illegal_xml_chars(v) for v in value]


def generate_nfo(
    number: str,
    title: str,
    original_title: str = '',
    actors: List[str] = None,
    tags: List[str] = None,
    date: str = '',
    maker: str = '',
    url: str = '',
    has_subtitle: bool = False,
    has_vr: bool = False,
    output_path: str = '',
    has_poster: bool = False,
    has_fanart: bool = False,
    director: str = '',
    duration: Optional[int] = None,
    series: str = '',
    label: str = '',
    user_tags: List[str] = None,
    summary: str = '',
    rating: Optional[float] = None,
    mpaa: str = 'JP-18+',
    external_manager: str = 'off',
    nfo_title_format: str = '[{num}]{title}',
) -> bool:
    """
    生成 NFO 檔案

    Args:
        number: 番號
        title: 標題（中文）
        original_title: 原始標題（日文）
        actors: 演員列表
        tags: 標籤列表
        date: 發行日期（YYYY-MM-DD）
        maker: 片商
        url: 來源 URL
        has_subtitle: 是否有字幕
        output_path: NFO 輸出路徑
        external_manager: 外部媒體管理器模式（"off" / "jellyfin" / "emby" / "kodi"）
            - "off"（預設）：最小輸出，無 F3 欄位
            - "jellyfin" / "emby"：附加 F3 五欄位，poster/fanart 使用 stem 長格式命名
            - "kodi"：附加 F3 五欄位；poster/fanart 與 jellyfin/emby 相同（stem 長格式），
              Kodi 在所有資料夾 layout 下均識別 {basename}-poster.jpg/{basename}-fanart.jpg
    """
    if not output_path:
        return False

    actors = actors or []
    tags = tags or []
    user_tags = user_tags or []

    # NFO-CTRL-01：sink 端統一剝除 XML 不合法控制字元（見上方模組層註解），
    # 涵蓋所有會被寫進本份 NFO 的字串欄位；非字串（如 None）原樣通過。
    number = _strip_illegal_xml_chars(number)
    title = _strip_illegal_xml_chars(title)
    original_title = _strip_illegal_xml_chars(original_title)
    date = _strip_illegal_xml_chars(date)
    maker = _strip_illegal_xml_chars(maker)
    url = _strip_illegal_xml_chars(url)
    director = _strip_illegal_xml_chars(director)
    series = _strip_illegal_xml_chars(series)
    label = _strip_illegal_xml_chars(label)
    summary = _strip_illegal_xml_chars(summary)
    actors = _clean_xml_str_list(actors)
    tags = _clean_xml_str_list(tags)
    user_tags = _clean_xml_str_list(user_tags)

    year = date[:4] if date else ''

    # 封面檔名（不含副檔名）
    # NFO-CTRL-01b：basename 衍生自 output_path，而 sanitize_filename()（:47）只移除
    # Windows 禁用符號，BEL/ESC 之類控制字元穿得過去 ⇒ 帶控制字元的 title 會讓影片被搬到
    # 帶控制字元的檔名，再由 basename 把同一個字元寫回 <poster>/<thumb>/<fanart>。
    # title 那一格淨化了也沒用，整份 XML 還是壞的，所以這裡要再過一次。
    basename = _strip_illegal_xml_chars(
        os.path.splitext(os.path.basename(output_path))[0]
    )

    # 顯示標題（belt-and-suspenders：剝除前置番號前綴後組 display_title，B2 FIX B CD-c7）
    from core.nfo_title_format import build_display_title  # 延遲：反向模組層 import 會循環
    display_title, _t = build_display_title(
        number, title, original_title, actors, maker, date, nfo_title_format,
    )

    poster_suffix = '-poster' if has_poster else ''
    fanart_suffix = '-fanart' if has_fanart else ''

    # poster/fanart tag：所有模式（off / jellyfin / emby / kodi）均使用 stem 長格式。
    # off → poster_suffix='' → {basename}.jpg；jellyfin/emby/kodi → {basename}-poster.jpg。
    poster_tag = f'{html.escape(basename)}{poster_suffix}.jpg'
    fanart_tag = f'{html.escape(basename)}{fanart_suffix}.jpg'

    set_tag = (
        f"<set><name>{html.escape(series)}</name></set>" if series else "<set></set>"
    )
    # NFO-CTRL-01c：<runtime> 是全函式唯一的裸插值（見 TestGenerateNfoNoUnescapedInterpolation
    # 的窮舉守衛）。`duration: Optional[int]` 只是宣告——`POST /api/scrape-single` 對
    # metadata 零驗證（`web/routers/scraper.py:222`），送 {"duration": "1&2"} 進來會在
    # **atomic_move() 之後**（`core/organizer.py:1423` 取值）寫出 `<runtime>1&2</runtime>`：
    # 函式回 True，但整份 NFO 解析失敗。契約逐字比照 enrich_single 的 duration 驗證
    # （`web/routers/scraper.py:515-517`：整數或 null），非整數一律當成「沒有」。
    _duration = duration if (isinstance(duration, int) and not isinstance(duration, bool)) else None
    runtime_tag = f"<runtime>{_duration}</runtime>" if _duration is not None else "<runtime></runtime>"
    director_tag = f"<director>{html.escape(director)}</director>" if director else "<director></director>"
    label_tag = f"<label>{html.escape(label)}</label>"
    # 63c-5（CD-63c-10）：metatube summary→<plot>，rating×2→<rating>（0-10 Jellyfin scale，
    # 僅有值才寫），<mpaa>JP-18+ 無條件寫（所有 JAV 共通）。rating_line 含 \n + 2-space 縮排，
    # 空時不留空行（embedded 在 <plot> 之前）。
    rating_line = f"  <rating>{rating * 2:.1f}</rating>\n" if (isinstance(rating, (int, float)) and not isinstance(rating, bool) and rating > 0) else ""

    nfo_content = f'''<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title>{html.escape(display_title)}</title>
  <originaltitle>{html.escape(original_title)}</originaltitle>
  {set_tag}
  <studio>{html.escape(maker)}</studio>
  {label_tag}
  <year>{html.escape(year)}</year>
  <premiered>{html.escape(date)}</premiered>
{rating_line}  <plot>{html.escape(summary)}</plot>
  <mpaa>{html.escape(mpaa)}</mpaa>
  {runtime_tag}
  {director_tag}
  <poster>{poster_tag}</poster>
  <thumb>{fanart_tag}</thumb>
  <fanart>{fanart_tag}</fanart>
'''

    # 演員
    for actor in actors:
        nfo_content += f'''  <actor>
    <name>{html.escape(actor)}</name>
    <role></role>
  </actor>
'''

    # 標籤
    for tag in tags:
        nfo_content += f'  <tag>{html.escape(tag)}</tag>\n'

    if has_subtitle and not any(t.strip() == '中文字幕' for t in tags):
        nfo_content += '  <tag>中文字幕</tag>\n'

    if has_vr and not any(t.strip().lower() == 'vr' for t in tags):
        nfo_content += '  <tag>VR</tag>\n'

    # 用戶自訂標籤（獨立於 scraper tags，其他平台忽略）
    for ut in user_tags:
        nfo_content += f'  <user_tag>{html.escape(ut)}</user_tag>\n'

    # Genre
    for tag in tags:
        nfo_content += f'  <genre>{html.escape(tag)}</genre>\n'

    if has_subtitle and not any(t.strip() == '中文字幕' for t in tags):
        nfo_content += '  <genre>中文字幕</genre>\n'

    if has_vr and not any(t.strip().lower() == 'vr' for t in tags):
        nfo_content += '  <genre>VR</genre>\n'

    # T3：F3 五欄位區塊（僅 external_manager != "off" 時輸出）
    # 注意：這會造成 NFO 內同時有兩個 default="true" 的 uniqueid（home + num）。
    # POC 實證 Jellyfin 容忍（兩個 ProviderId 都正確讀到），故意保留 home 行不動。
    if external_manager != 'off':
        external_block = (
            f'  <lockdata>true</lockdata>\n'
            f'  <uniqueid type="num" default="true">{html.escape(number)}</uniqueid>\n'
            f'  <sorttitle>{html.escape(display_title)}</sorttitle>\n'
            f'  <country>Japan</country>\n'
            f'  <language>ja</language>\n'
        )
    else:
        external_block = ''

    title_record_block = ''
    if nfo_title_format != '[{num}]{title}':
        title_record_block = (
            f'  <openaver_title_record>\n'
            f'    <written>{html.escape(display_title)}</written>\n'
            f'    <body>{html.escape(_t)}</body>\n'
            f'  </openaver_title_record>\n'
        )

    nfo_content += f'''  <num>{html.escape(number)}</num>
  <release>{html.escape(date)}</release>
  <cover></cover>
  <website>{html.escape(url)}</website>
{external_block}  <uniqueid type="home" default="true">{html.escape(number)}</uniqueid>
{title_record_block}</movie>'''

    try:
        with atomic_write(
            output_path,
            mode='w',
            encoding='utf-8',
            suffix='.nfo.tmp',
            mobile_fallback=True,
        ) as f:
            f.write(nfo_content)
        return True
    except Exception as e:
        logger.error(f"[!] 生成 NFO 失敗: {e}")
        return False


def find_subtitle_files(video_path: str) -> List[str]:
    """
    找出與影片同名的字幕檔（.srt/.ass/.ssa）。

    匹配規則：
    - {stem}.srt / {stem}.ass / {stem}.ssa  （完全同名）
    - {stem}.*.srt / {stem}.*.ass / {stem}.*.ssa  （帶語言後綴，如 .cht.srt）

    不匹配：
    - 不同名字幕（bbb.srt）
    - 底線分隔（aaa_chs.srt）

    Args:
        video_path: 影片完整路徑

    Returns:
        符合規則的字幕路徑列表（影片不存在時回傳空列表）
    """
    p = Path(video_path)
    if not p.is_file():
        return []

    stem = p.stem
    prefix = stem.casefold() + '.'
    video_stems = set()
    subtitles = []
    try:
        with os.scandir(p.parent) as directory:
            for entry in directory:
                if not entry.name.casefold().startswith(prefix):
                    continue
                other_stem, ext = os.path.splitext(entry.name)
                if ext.lower() in DEFAULT_VIDEO_EXTENSIONS:
                    video_stems.add(other_stem.casefold())
                elif ext.lower() in ('.srt', '.ass', '.ssa') and entry.is_file(follow_symlinks=False):
                    subtitles.append(entry.name)
    except OSError:
        # Without all sibling names a prefix match is unsafe.
        return []
    return [
        str(p.parent / name)
        for name in sorted(subtitles, key=str.casefold)
        if _sidecar_matches(stem, name, video_stems=video_stems)
    ]


def _permission_error_message() -> str:
    """`os.makedirs` 因權限被拒時的錯誤訊息；Synology 版附加 DSM 操作指引（CD-159-11）。"""
    msg = '無法建立資料夾，請確認目標路徑的寫入權限'
    if is_synology():
        msg += '（' + DSM_PERMISSION_HINT + '）'
    return msg


def _containment_error(candidate_fs_path: str, root_fs_path: str) -> Optional[str]:
    """
    整理流程的寫入錨點防線（CD-110b-8 抽出的小函式，供 organize_file 呼叫兩次）。

    包住 T3 的 is_fs_path_under_dir：candidate_fs_path／root_fs_path 原樣傳入，
    不得先 normalize_path()（正規化疊加，BE-PATH-01 #1）。

    Args:
        candidate_fs_path: 待檢查的寫入目標（target_dir 或 target_path），原生 FS path。
        root_fs_path: 允許範圍的根目錄（organize_file 的 original_dir），原生 FS path。

    Returns:
        None 表示在範圍內（放行）；否則回傳硬編碼繁中錯誤訊息，
        比照 organize_file 既有錯誤分支（result['error'] + return result，不 raise）。
    """
    if is_fs_path_under_dir(candidate_fs_path, root_fs_path):
        return None
    return '目標路徑超出允許範圍，請確認命名格式設定'


def _resolve_organize_title(
    original_filename: str,
    number: str,
    actors: list,
    metadata: Dict[str, Any],
    config: Dict[str, Any],
    vr_cluster: Optional[str],
) -> tuple[str, str, str, Optional[str]]:
    """Choose the translated, extracted, or original title for organizing."""
    original_title = metadata.get('title', '')
    translated_title = metadata.get('translated_title', '')
    extracted_title = None if metadata.get('manual_entry') else extract_chinese_title(original_filename, number, actors)

    # 剝除 extracted_title 尾端的 VR cluster（含可選 bracket/paren 包裝）。
    if vr_cluster and extracted_title:
        vr_tail_re = re.compile(
            r'[\[(]?' + re.escape(vr_cluster) + r'[\])]?[\s_.\-]*$'
        )
        match = vr_tail_re.search(extracted_title)
        if match:
            trimmed = extracted_title[:match.start()].rstrip('_-. ')
            extracted_title = trimmed or extracted_title

    # FIX A：B2 junk-validation（CD-c5/c6）
    if (
        extracted_title
        and _extracted_has_organize_junk(
            extracted_title,
            number,
            metadata,
            config,
        )
    ):
        extracted_title = None

    if translated_title:
        title = translated_title
        title_source = 'translated'
        preserved_extracted_title = None
    elif extracted_title:
        title = extracted_title
        title_source = 'extracted'
        preserved_extracted_title = extracted_title
    else:
        title = original_title
        title_source = 'original'
        preserved_extracted_title = None

    if title:
        title = _strip_num_prefixes(title, number)
    return title, original_title, title_source, preserved_extracted_title


def _build_organize_format_data(
    original_filename: str,
    number: str,
    title: str,
    actors: list,
    metadata: Dict[str, Any],
    config: Dict[str, Any],
    external_manager: str,
) -> dict[str, Any]:
    """Build template values and detect version suffixes."""
    format_data = {
        'number': number,
        'title': truncate_title(title, config.get('max_title_length', 50)),
        'actors': actors,
        'maker': metadata.get('maker', ''),
        'date': metadata.get('date', ''),
    }

    suffix_keywords = config.get('suffix_keywords', [])
    if external_manager != 'off' or _detect_multipart_token(original_filename):
        detect_keywords = [
            keyword
            for keyword in suffix_keywords
            if not _is_multipart_kw(keyword)
        ]
    else:
        detect_keywords = suffix_keywords
    suffix = _detect_suffixes(original_filename, detect_keywords)
    format_data['suffix'] = suffix
    return format_data


def _collect_folder_fallbacks(
    config: Dict[str, Any],
    format_data: dict[str, Any],
) -> list[str]:
    """Report folder placeholders that required fallback values."""
    used_fallbacks = []
    if not config.get('create_folder', True):
        return used_fallbacks

    layers = config.get('folder_layers', [])
    if not layers:
        old_format = config.get('folder_format', '{num}')
        layers = [
            part.strip()
            for part in old_format.replace('\\', '/').split('/')
            if part.strip()
        ]
    folder_template = ' '.join(layers)

    if (
        ('{actor}' in folder_template or '{actors}' in folder_template)
        and not format_data.get('actors')
    ):
        used_fallbacks.append('女優')
    if '{maker}' in folder_template and not format_data.get('maker'):
        used_fallbacks.append('片商')
    date_value = format_data.get('date', '') or ''
    date_missing = (
        ('{date}' in folder_template and not date_value)
        or ('{year}' in folder_template and len(date_value) < 4)
        or ('{month}' in folder_template and len(date_value) < 7)
        or ('{day}' in folder_template and len(date_value) < 10)
    )
    if date_missing:
        used_fallbacks.append('日期')
    if '{title}' in folder_template and not format_data.get('title'):
        used_fallbacks.append('標題')
    return used_fallbacks


def _compute_organize_paths(
    original_dir: str,
    original_ext: str,
    config: Dict[str, Any],
    format_data: dict[str, Any],
    vr_tail: str,
    part_tail: str,
) -> tuple[str, str, str]:
    """Compute target directory, filename stem, and full target path."""
    if config.get('create_folder', True):
        layers = config.get('folder_layers', [])
        if not layers:
            old_format = config.get('folder_format', '{num}')
            layers = [
                part.strip()
                for part in old_format.replace('\\', '/').split('/')
                if part.strip()
            ]

        max_folder_chars = min(config.get('max_filename_length', 60), 120)
        path_parts = []
        for layer in layers[:3]:
            if layer:
                part = truncate_to_chars(
                    format_string(layer, format_data, use_fallback=True),
                    max_folder_chars,
                )
                if part:
                    path_parts.append(part)
        target_dir = (
            os.path.join(original_dir, *path_parts)
            if path_parts
            else original_dir
        )
    else:
        target_dir = original_dir

    filename_template = config.get('filename_format', '{num} {title}')
    max_filename_chars = min(config.get('max_filename_length', 60), 120)
    max_chars = max_filename_chars - len(original_ext)
    reserve = len(vr_tail) + len(part_tail)
    suffix = format_data.get('suffix', '')
    if suffix and '{suffix}' in filename_template:
        no_suffix_data = dict(format_data, suffix='')
        base_without_suffix = format_string(filename_template, no_suffix_data)
        base_budget = max(0, max_chars - len(suffix) - reserve)
        if base_budget == 0:
            filename_base = truncate_to_chars(
                suffix,
                max(0, max_chars - reserve),
            )
        else:
            base_without_suffix = truncate_to_chars(
                base_without_suffix,
                base_budget,
            )
            filename_base = base_without_suffix + suffix
    else:
        filename_base = format_string(filename_template, format_data)
        filename_base = truncate_to_chars(
            filename_base,
            max(0, max_chars - reserve),
        )

    filename_base = filename_base + vr_tail
    if part_tail:
        filename_base = _strip_part_token(filename_base)
    filename_base = filename_base + part_tail
    filename_base = truncate_to_chars(filename_base, max_chars)
    target_path = os.path.join(target_dir, filename_base + original_ext)
    return target_dir, filename_base, target_path


def _acquire_cover(
    base_stem: str,
    ext_mode: str,
    metadata: Dict[str, Any],
    uploaded_cover: Optional[str],
) -> Optional[str]:
    """Place the uploaded cover or download the source cover next to the video."""
    if uploaded_cover:
        cover_path = resolve_cover_target(base_stem, ext_mode)
        try:
            _copy_file_with_mobile_fallback(uploaded_cover, cover_path)
        except Exception:
            logger.warning("上传封面复制失败 %s", uploaded_cover, exc_info=True)
            return None
        return cover_path

    img_url = metadata.get('cover', '')
    if not img_url:
        return None
    cover_path = resolve_cover_target(base_stem, ext_mode)
    preview_cover = metadata.get('preview_cover_url') or ''
    cover_ok = (
        download_image(img_url, cover_path, fallback_url=preview_cover)
        if preview_cover
        else download_image(img_url, cover_path)
    )
    return cover_path if cover_ok else None


def _remove_reservation(path: str, reserved: os.stat_result) -> bool:
    """Release only our own unchanged empty file, never another writer's output."""
    try:
        current = os.lstat(path)
        if (not reserved.st_ino or not os.path.samestat(current, reserved)
                or current.st_size or current.st_mtime_ns != reserved.st_mtime_ns
                or current.st_ctime_ns != reserved.st_ctime_ns):
            return False
        os.unlink(path)
        return True
    except OSError:
        return False


def _move_new_file(source: str, target: str) -> None:
    import errno

    def provider_move():
        try:
            android_storage.move_via_saf(source, target)
        except AndroidStorageWriteError as exc:
            if str(exc) == 'target_exists':
                raise FileExistsError(errno.EEXIST, 'target_exists', target) from exc
            raise

    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError as exc:
        if not android_storage.is_access_error(exc):
            raise
        # A failed exclusive create gives no ownership. A direct rename here
        # could replace an invisible file even if exists() returned false.
        return provider_move()
    try:
        reserved = os.fstat(fd)
    finally:
        os.close(fd)
    try:
        atomic_move(source, target)
    except Exception as exc:
        removed = _remove_reservation(target, reserved)
        if removed and isinstance(exc, AndroidStorageWriteError) and str(exc) == 'target_exists':
            return provider_move()
        raise


def _move_video_group(source: str, target: str, subtitles: List[str]) -> None:
    import errno

    stem = Path(source).stem
    base = os.path.splitext(target)[0]
    moves = [(sub, base + os.path.basename(sub)[len(stem):]) for sub in subtitles]
    moves.append((source, target))
    # Preflight visible conflicts, then reserve each name again at move time.
    # Move the video last, so a failed subtitle never leaves the DB path stale.
    planned = []
    for src, dst in moves:
        if os.path.lexists(dst):
            if (os.path.abspath(src).casefold() == os.path.abspath(dst).casefold()
                    and os.path.samefile(src, dst)):
                continue
            raise FileExistsError(errno.EEXIST, 'target_exists', dst)
        planned.append((src, dst))
    moved = []
    try:
        for src, dst in planned:
            _move_new_file(src, dst)
            moved.append((src, dst))
    except Exception:
        for src, dst in reversed(moved):
            try:
                _move_new_file(dst, src)
            except Exception:
                logger.exception('Could not restore subtitle from %s to %s', dst, src)
        raise


def organize_file(  # noqa: C901 — 整理主流程；Phase 2（110b）會在其中加 containment 防線，加的是「呼叫一個新的小函式」，不得讓本函式本身更複雜（見 plan-110b）
    file_path: str,
    metadata: Dict[str, Any],
    config: Dict[str, Any],
    uploaded_cover: Optional[str] = None,
) -> Dict[str, Any]:
    """
    整理單個檔案

    Args:
        file_path: 原始檔案路徑
        metadata: 影片元數據 {number, title, actors, tags, date, maker, img, url}
        config: 設定 {create_folder, folder_format, filename_format, download_cover,
                      cover_filename, create_nfo, max_title_length, max_filename_length}

    Returns:
        {success, original_path, new_folder, new_filename, cover_path, nfo_path, error}
    """
    result = {
        'success': False,
        'original_path': file_path,
        'new_folder': None,
        'new_filename': None,
        'cover_path': None,
        'nfo_path': None,
        'error': None,
        'used_fallbacks': []
    }

    # 轉換路徑為當前環境格式
    try:
        file_path = normalize_path(file_path)
    except ValueError:
        logger.exception("normalize_path 失敗")
        result['error'] = '路徑格式不支援，請確認路徑設定'
        return result

    if not os.path.exists(file_path):
        result['error'] = '檔案不存在'
        return result

    # 提取必要資訊
    number = metadata.get('number', '')
    if not number:
        result['error'] = '缺少番號'
        return result

    # 原始檔案資訊
    original_dir = os.path.dirname(file_path)
    original_ext = os.path.splitext(file_path)[1]
    original_filename = os.path.basename(file_path)

    # 外部管理器模式（單一來源，早偵測層；CD-72b-T5）
    ext_mode = config.get('external_manager', 'off')

    # 偵測 VR cluster（CD-68-5/6/7）：算一次，作用域涵蓋 title 剝除、組裝段與 nfo 呼叫（GA）
    # 上移至 extract_chinese_title 之前，用於剝除 extracted_title 尾端的 VR token（Codex P2）
    vr_cluster = _detect_vr_cluster(original_filename)
    vr_tail = f'_{vr_cluster}' if vr_cluster else ''

    # Segment identity belongs to the local file, also when no external
    # manager is in use. Only explicit, matching peers can share a title.
    part_match = _detect_multipart_token(original_filename)
    part_tail = f'-{part_match[0]}' if part_match else ''
    anchor, peers = mobile_organize_parts.plan(file_path, number, config)

    # 準備格式化資料
    actors = metadata.get('actors', [])

    # 標題優先順序：翻譯 > 檔名提取 > 日文原始
    title, original_title, title_source, extracted_title = _resolve_organize_title(
        original_filename,
        number,
        actors,
        metadata,
        config,
        vr_cluster,
    )
    if anchor:
        title = anchor.title
    result['title_source'] = title_source
    if extracted_title:
        result['extracted_title'] = extracted_title

    format_data = _build_organize_format_data(
        original_filename,
        number,
        title,
        actors,
        metadata,
        config,
        ext_mode,
    )

    # 記錄哪些欄位實際用了 fallback（僅資料夾層級會觸發 fallback）
    used_fallbacks = _collect_folder_fallbacks(config, format_data)
    stem = os.path.splitext(original_filename)[0]
    release = _release_tail(_strip_part_token(stem) if part_match else stem)
    if release and not title.casefold().endswith(release.casefold()):
        if '{suffix}' in config.get('filename_format', '{num} {title}'):
            if not format_data['suffix'] or release.casefold().endswith(format_data['suffix'].casefold()):
                format_data['suffix'] = release
        else:
            part_tail = release + part_tail

    # 字幕偵測：先看 metadata，再補檔案系統級偵測
    has_subtitle = metadata.get('has_subtitle')
    subtitle_files = find_subtitle_files(file_path)
    if has_subtitle is None:
        has_subtitle = check_subtitle(original_filename) or bool(subtitle_files)
    elif subtitle_files:
        has_subtitle = True  # sidecar 字幕存在 → 覆寫上游 False

    _base_tags = list(metadata.get('tags', []) or [])
    if has_subtitle:
        _base_tags.append('中文字幕')
    if vr_cluster is not None:
        _base_tags.append('VR')
    metadata['tags'] = effective_tags(original_filename, _base_tags)

    target_dir, filename_base, target_path = _compute_organize_paths(
        original_dir,
        original_ext,
        config,
        format_data,
        vr_tail,
        part_tail,
    )
    if anchor and config.get('create_folder', True):
        target_dir = str(anchor.path.parent)
        target_path = os.path.join(target_dir, filename_base + original_ext)

    try:
        # 建立資料夾
        if config.get('create_folder', True):
            containment_error = _containment_error(target_dir, original_dir)
            if containment_error:
                result['error'] = containment_error
                return result
            try:
                ensure_directory(target_dir)
            except (PermissionError, AndroidStoragePermissionError):
                result['error'] = _permission_error_message()
                return result
            result['new_folder'] = target_dir

        # 移動並重命名檔案
        if file_path != target_path:
            containment_error = _containment_error(target_path, original_dir)
            if containment_error:
                result['error'] = containment_error
                return result
            try:
                _move_video_group(file_path, target_path, subtitle_files)
            except FileExistsError as exc:
                result['duplicate'] = True
                result['duplicate_target'] = os.path.basename(exc.filename or target_path)
                return result
            except (PermissionError, AndroidStorageError):
                result['error'] = _permission_error_message()
                return result

        result['new_filename'] = target_path

        cover_path = _acquire_cover(
            os.path.join(target_dir, filename_base),
            ext_mode,
            metadata,
            uploaded_cover,
        )
        if cover_path:
            result['cover_path'] = cover_path

        # 外部管理器模式：依 ext_mode 決定 poster/fanart 命名規則（ext_mode 已在早偵測層定義）
        # jellyfin/emby 與 kodi 均使用 stem 長格式（{stem}-poster.jpg / {stem}-fanart.jpg），
        # Kodi 在所有資料夾 layout 下均識別此命名，無需 per-folder 偵測。
        if ext_mode in STEM_IMAGE_MODES and result.get('cover_path'):
            cover_jpg = result['cover_path']
            imgs = generate_jellyfin_images(
                cover_jpg, os.path.join(target_dir, filename_base),
                number=number, maker=metadata.get('maker', ''),
            )
            if imgs.get('fanart_path'):
                result['fanart_path'] = imgs['fanart_path']
            if imgs.get('poster_path'):
                result['poster_path'] = imgs['poster_path']

        # extrafanart 下載（download_sample_images 控制，需 create_folder=True 才有 per-video 目錄）
        # create_folder=False 時多片共用同一資料夾，fanart1.jpg 會互相覆蓋，故禁用
        if config.get('download_sample_images') and config.get('create_folder'):
            sample_images = metadata.get('sample_images', [])
            if sample_images:
                extrafanart_dir = os.path.join(target_dir, 'extrafanart')
                # 同上：逐張 index 配對（不用裸 zip，長度不等不得截斷下載張數）
                sample_previews = metadata.get('preview_sample_images') or []
                try:
                    ensure_directory(extrafanart_dir)
                    for i, url in enumerate(sample_images, 1):
                        try:
                            dest = os.path.join(extrafanart_dir, f'fanart{i}.jpg')
                            pv = sample_previews[i - 1] if i - 1 < len(sample_previews) else ''
                            if pv:
                                download_image(url, dest, fallback_url=pv)
                            else:
                                download_image(url, dest)
                        except Exception as e:
                            logger.warning(f"extrafanart {i} 下載失敗: {e}")
                except Exception as e:
                    logger.warning(f"extrafanart 目錄建立失敗: {e}")

        # 生成 NFO（檔名跟隨影片命名）
        nfo_path = os.path.join(target_dir, filename_base + '.nfo')
        tags = metadata.get('tags', [])
        user_tags = metadata.get('user_tags', [])
        if generate_nfo(
            number=number,
            title=title,
            original_title=original_title,  # 日文原始標題
            actors=actors,
            tags=tags,
            user_tags=user_tags,
            date=metadata.get('date', ''),
            maker=metadata.get('maker', ''),
            url=metadata.get('url', ''),
            has_subtitle=has_subtitle,
            has_vr=(vr_cluster is not None),
            output_path=nfo_path,
            has_poster=bool(result.get('poster_path')),
            has_fanart=bool(result.get('fanart_path')),
            director=metadata.get('director', ''),
            duration=metadata.get('duration'),
            series=metadata.get('series', ''),
            label=metadata.get('label', ''),
            # 63c-5：metadata 是 raw search_jav 結果 dict，summary/rating 走 _ 前綴 carrier
            # （兩條路徑現在都帶值；該剝除機制已於 0.15.16 退場）
            summary=metadata.get('_summary', ''), rating=metadata.get('_rating'),
            external_manager=ext_mode,
            nfo_title_format=config.get('nfo_title_format', '[{num}]{title}'),
        ):
            result['nfo_path'] = nfo_path

        result['used_fallbacks'] = used_fallbacks
        result['success'] = True
        mobile_organize_parts.remember(peers, target_path, title, number, config)

    except Exception:
        logger.exception("organize_file 失敗: %s → %s", file_path, target_dir)
        result['error'] = '檔案整理失敗，請查看日誌'

    return result

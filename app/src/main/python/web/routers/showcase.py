"""
Showcase API 路由 - 影片展示資料端點

端點：
- GET /api/showcase/videos        — 取得所有影片資料（供 Showcase 頁面客戶端渲染）
- GET /api/showcase/video?path=   — 取得單筆影片資料（供 T3 enrich 後刷新卡片）
"""

import os
import random
import threading
import uuid
from pathlib import Path
from typing import Optional
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from core.database import AliasRepository, VideoRepository, get_db_path, init_db
from core.database import version_tracker
from core.database.version_tracker import (
    compute_db_fingerprint,
    compute_etag,
    etag_matches,
    get_showcase_revision,
)
from core.nfo_locator import _locate_output_nfo, locate_nfo_for_video
from core.path_utils import (
    is_path_under_dir,
    uri_to_local_fs_path,
)
from core.logger import get_logger
from core.platform_info import DSM_PERMISSION_HINT, is_synology
from core.config import load_config, get_gallery_source_paths, get_configured_gallery_dirs
from core.title_language import title_needs_translation
from core.nfo_stat import nfo_mtime_or_none
from core.nfo_title_format import build_display_title
from core.nfo_utils import find_sidecar_nfos
from core.readonly_paths import resolve_owning_output_root
from core.organizer import generate_nfo
from core.title_writeback import (
    NfoNotFoundError, NfoParseError, rewrite_nfo_titles, strip_illegal_xml_chars,
)
from core.android_storage import (
    AndroidStoragePermissionError,
    AndroidStorageWriteError,
)
from core.focal import device_state, format_focal, parse_focal
from core.focal.subprocess_runner import run_detection
from core import thumbnail_cache
from core.multipart_group import VideoGroup, group_rows, part_token, resolve_group
from core.i18n import get_config_locale, t as i18n_t

logger = get_logger(__name__)

router = APIRouter(prefix="/api/showcase", tags=["showcase"])


def _showcase_locale(config: dict | None = None) -> str:
    try:
        return get_config_locale(config)
    except Exception:
        return "zh-CN"


def _showcase_text(key: str, locale: str, **params) -> str:
    return i18n_t(f"runtime.api.{key}", locale=locale, **params)


class DetectFocalRequest(BaseModel):
    """POST /video/detect-focal body：path（DB key，Codex P0 絕不當檔案路徑開啟）。"""
    path: str


class ManualFocalRequest(BaseModel):
    """POST /video/save-focal body：path（DB key）+ focal（'x.xxxx,y.xxxx' 格式字串）+
    expected_cover_path（Codex PR#107 第二輪 P2：使用者開遮罩當下觀察到的
    row.cover_path，DB-key file:/// URI 或空字串；必填、不可省略——見
    VideoRepository.update_manual_focal 的 cover compare-and-store 說明）。"""
    path: str
    focal: str
    expected_cover_path: str


class TitleWritebackRequest(BaseModel):
    """POST /video/title body：file_path（DB key）+ title（新標題）+ original_title 三態
    （None＝沿用；""＝清空；非空＝設定）。"""
    file_path: str
    title: str
    original_title: Optional[str] = None


def _needs_translate(
    title,
    _original_title,
    nfo_mtime,
    locale: str | None = None,
    proper_terms=None,
) -> bool:
    """Whether a titled row needs translation into the active UI language."""
    return bool(
        (nfo_mtime or 0) > 0
        and title_needs_translation(
            title or "",
            locale or _showcase_locale(),
            proper_terms=proper_terms,
        )
    )


def _can_manual_translate(
    title,
    _original_title,
    _nfo_mtime,
    locale: str | None = None,
    proper_terms=None,
) -> bool:
    """Lightbox translation is available whenever the title is not on-target."""
    return title_needs_translation(
        title or "",
        locale or _showcase_locale(),
        proper_terms=proper_terms,
    )


_DEFAULT_NEEDS_TRANSLATE = _needs_translate
_DEFAULT_CAN_MANUAL_TRANSLATE = _can_manual_translate
_DEFAULT_VIDEO_REPOSITORY = VideoRepository
_DEFAULT_GET_SHOWCASE_BROWSE_ROWS = VideoRepository.get_showcase_browse_rows

_showcase_groups_cache_lock = threading.Lock()
_showcase_groups_cache: Optional[tuple[tuple, tuple]] = None


def _clear_showcase_groups_cache() -> None:
    """Clear cached grouped showcase rows (tests/maintenance)."""
    global _showcase_groups_cache
    with _showcase_groups_cache_lock:
        _showcase_groups_cache = None


def _serialize_video(
    v,
    path_mappings: dict,
    enabled: bool = False,
    locale: str | None = None,
) -> dict:
    """將 Video ORM 物件序列化為前端 JSON dict（列表端點與單筆端點共用）。

    feature/71 T4：thumbnail_cache_enabled 開關決定 cover_url 走 thumb / image 分支。
    - enabled  → cover_url 指向 T3 /api/gallery/thumb?path=<quote(v.path)>（thumb key = video path）
    - disabled → 維持現狀 /api/gallery/image?path=<quote(uri_to_local_fs_path(v.cover_path, path_mappings))>（字節不變）
    cover_full_url 恆原圖（不受 flag 影響），供 T6 燈箱 blur-up 上層淡入用。
    """
    cover_url = ""
    cover_full_url = ""
    if v.cover_path:
        original_url = f"/api/gallery/image?path={quote(uri_to_local_fs_path(v.cover_path, path_mappings), safe='')}"
        cover_full_url = original_url
        if enabled:
            cover_url = f"/api/gallery/thumb?path={quote(v.path, safe='')}"
        else:
            cover_url = original_url

    sample_urls = []
    for img_uri in (v.sample_images or []):
        local_path = uri_to_local_fs_path(img_uri, path_mappings)
        sample_urls.append(f"/api/gallery/image?path={quote(local_path, safe='')}")

    has_nfo = (v.nfo_mtime or 0) > 0
    can_translate = bool(
        _can_manual_translate(
            v.title,
            v.original_title,
            v.nfo_mtime,
            locale,
            proper_terms=v.actresses,
        )
    )
    needs_translate = (
        bool(has_nfo and can_translate)
        if _needs_translate is _DEFAULT_NEEDS_TRANSLATE
        and _can_manual_translate is _DEFAULT_CAN_MANUAL_TRANSLATE
        else _needs_translate(
            v.title,
            v.original_title,
            v.nfo_mtime,
            locale,
            proper_terms=v.actresses,
        )
    )

    return {
        "path": v.path,                                          # file:/// URI（開啟影片用）
        "title": v.title,
        "original_title": v.original_title,
        "actresses": ','.join(v.actresses) if v.actresses else '',  # 逗號分隔字串
        "number": v.number or '',
        "maker": v.maker,
        "release_date": v.release_date,
        "tags": ','.join(v.tags) if v.tags else '',              # 逗號分隔字串
        "size": v.size_bytes,
        "cover_url": cover_url,                                  # enabled→thumb / disabled→image
        "cover_full_url": cover_full_url,                        # 恆原圖 /api/gallery/image?path=...（T6 燈箱）
        "mtime": int(v.mtime) if v.mtime else 0,                 # Unix timestamp 整數
        "director": v.director or '',
        "duration": v.duration,                                  # Optional[int]，None 時前端 x-show 隱藏
        "series": v.series or '',
        "label": v.label or '',
        "sample_images": sample_urls,
        "user_tags": v.user_tags or [],              # list[str]，空時回空 list
        "user_rating": v.user_rating or 0,            # 精選標記（spec-123）；無條件輸出，未精選為 0（FE-ALPINE-06）
        "has_cover": bool(v.cover_path),             # DB 初判（不做 IO）
        "has_nfo": has_nfo,                          # 對齊 41a nfo_mtime 寫入契約，防禦 NULL
        "needs_translate": needs_translate,
        "can_translate": can_translate,
        "auto_focal": v.auto_focal,                  # canonical "x,y" 4dp 字串或 ''（98b：前端 focalObjectPosition 消費）
        "crop_mode": v.crop_mode,                    # 'auto' | 'default'（98b：default 退 baseline 右裁）
    }


def _serialize_group(
    group,
    path_mappings: dict,
    enabled: bool = False,
    locale: str | None = None,
) -> dict:
    """將 VideoGroup 序列化為前端 JSON dict（feature/122，CD-122-4）。

    以 `group.members[0]`（part-1，group_rows 已依 part_number 升冪排序）的
    `_serialize_video()` 結果為基底，只在**真的多段時**覆寫 `size`（各段 size_bytes 加總，`or 0`
    是必要防禦——`Video.from_row()` 對 DB NULL 不做防禦，size_bytes 可能是 None）
    與新增 `part_tokens` / `part_paths`。其餘欄位（含 `duration`）逐字取 part-1，
    不做欄位級 merge。單檔片：members==[v]、part_tokens/part_paths==[]，輸出與
    `_serialize_video(v, ...)` 相同，只多這兩個新鍵（AC-4）。
    """
    base = _serialize_video(group.members[0], path_mappings, enabled, locale)
    # 單檔片不碰 size：`_serialize_video()` 原樣傳 `v.size_bytes`（DB NULL → None），
    # 套 `or 0` 會把 None 變 0，違反 AC-4「單檔片逐位元組不變」的字面契約。
    # 只有真的多段時才加總，`or 0` 的 NULL 防禦留在那條路上（T2 review P3）。
    if len(group.members) > 1:
        base['size'] = sum(m.size_bytes or 0 for m in group.members)
    base['part_tokens'] = group.part_tokens
    base['part_paths'] = (
        [member.path for member in group.members]
        if len(group.members) > 1 else []
    )
    return base


def _group_sort_key(group, sort: str):
    """Return the same primary sort value the showcase client uses."""
    video = group.members[0]
    if sort == 'size':
        return sum(member.size_bytes or 0 for member in group.members)
    if sort == 'mdate':
        return video.mtime or 0
    if sort == 'actor':
        return ','.join(video.actresses or [])
    if sort == 'title':
        return video.title or ''
    if sort == 'num':
        return video.number or ''
    if sort == 'maker':
        return video.maker or ''
    if sort == 'date':
        return video.release_date or ''
    return video.path or ''


def _browse_lower(value: str) -> str:
    # Match Dart's simple lowercase mapping for dotted I and Greek sigma.
    return value.replace('İ', 'i').replace('Σ', 'σ').lower()


def _browse_csv_values(values):
    # The mobile model splits and trims the comma-separated API fields.
    return [value for part in ','.join(values or []).split(',') if (value := part.strip())]


def _matches_browse_filters(video, keyword: str, tag: str, favorites_only: bool) -> bool:
    if favorites_only and (video.user_rating or 0) <= 0:
        return False
    if not (tag or keyword):
        return True
    tags = (*_browse_csv_values(video.tags), *(video.user_tags or []))
    if tag and not any(_browse_lower(str(value)) == tag for value in tags):
        return False
    if not keyword:
        return True
    fields = (
        video.number, video.title, video.maker, video.director, video.series, video.label,
        *_browse_csv_values(video.actresses), *tags,
    )
    return any(keyword in _browse_lower(str(value)) for value in fields if value is not None)


def _sort_groups(groups, sort: str, order: str, *,
                 random_seed: Optional[int] = None, filtered: bool = False):
    """Sort before slicing so server pages have stable global order."""
    if sort == 'random':
        shuffled = list(groups)
        random.Random(random_seed).shuffle(shuffled)
        return shuffled

    def key(group):
        value = _group_sort_key(group, sort)
        if not filtered:
            return value
        # Filtered mobile lists previously sorted their decoded display fields.
        if sort == 'actor':
            value = ','.join(_browse_csv_values(group.members[0].actresses))
        if sort in {'actor', 'title', 'num', 'maker'}:
            value = _browse_lower(value)
        if sort == 'mdate':
            return int(value)
        # Dart compares strings by UTF-16 code unit.
        return value.encode('utf-16-be') if isinstance(value, str) else value

    # Keep DB insertion order for equal keys in either direction.
    return sorted(groups, key=key, reverse=order == 'desc')


_etag_matches = etag_matches


def _load_showcase_groups(
    db_path: Path,
    configured_dir_uris: set[str],
    path_mappings: dict,
    actress_names: Optional[list[str]],
    *,
    revision: int,
    db_fingerprint: tuple,
):
    """Load and group showcase rows, reusing an in-memory snapshot when unchanged."""
    global _showcase_groups_cache

    can_cache = (
        VideoRepository is _DEFAULT_VIDEO_REPOSITORY
        and VideoRepository.get_showcase_browse_rows is _DEFAULT_GET_SHOWCASE_BROWSE_ROWS
    )
    cache_key = None
    if can_cache:
        cache_key = (
            str(db_path),
            revision,
            version_tracker.get_showcase_revision(),
            db_fingerprint,
            version_tracker.compute_db_fingerprint(db_path),
            tuple(sorted(configured_dir_uris)),
            tuple(sorted((str(k), str(v)) for k, v in (path_mappings or {}).items())),
            tuple(actress_names or ()),
        )
        with _showcase_groups_cache_lock:
            if _showcase_groups_cache is not None and _showcase_groups_cache[0] == cache_key:
                return list(_showcase_groups_cache[1])

    repo = VideoRepository(db_path)
    all_videos = [
        v for v in repo.get_showcase_browse_rows(configured_dir_uris, actress_names)
        if any(is_path_under_dir(v.path, uri) for uri in configured_dir_uris)
    ]
    groups = group_rows(
        all_videos,
        fs_path_of=lambda v: uri_to_local_fs_path(v.path, path_mappings),
    )
    if can_cache and cache_key is not None:
        with _showcase_groups_cache_lock:
            _showcase_groups_cache = (cache_key, tuple(groups))
    return groups


@router.get("/videos")
def get_videos(
    request: Request,
    page: int = Query(1, ge=1),
    per_page: int = Query(0, ge=0, le=500),
    sort: str = Query('date'),
    order: str = Query('desc'),
    paged: bool = Query(False),
    actress: Optional[str] = Query(None, max_length=200),
    q: Optional[str] = None,
    tag: Optional[str] = None,
    favorites_only: bool = False,
    random_seed: Optional[int] = None,
):
    """取得所有影片資料（用於 Showcase 頁面客戶端渲染）。

    ``actress`` 可選：先以 AliasRepository.resolve() 展開別名群組，再在
    SQLite 的 json_each 上做精確 membership 篩選，避免前端為女優牆下載
    整份片庫。篩選後的 rows 才進入 group/sort/pagination。

    Mobile browse filters match the displayed member of each logical group.
    Seeded random requests use paging when requested. Unseeded random requests
    retain the classic full-list contract.

    帶 ETag（CD-145a-8/11/12）：涵蓋 DB 內部寫入 revision、DB/-wal 檔案指紋（涵蓋外部
    抽換或還原備份）、無機密設定投影（來源資料夾／path_mappings／縮圖開關）三項，
    加上開機隨機值一起 HMAC（`core.database.version_tracker.compute_etag`）。命中
    `If-None-Match` 時在序列化之前短路回 304，資料真的沒變時不用重新序列化整份清單、
    不用把整包 JSON 再傳一次。
    """
    try:
        db_path = get_db_path()

        # 空庫情境：資料庫檔案不存在
        if not db_path.exists():
            return JSONResponse({
                "success": True,
                "videos": [],
                "total": 0
            })

        init_db(db_path)  # 確保 schema 存在（防止半毀損 DB）

        # 只取「當前設定資料夾」底下的記錄（DB 保留全部當 cache）
        config = load_config()
        locale = _showcase_locale(config)
        gallery_config = config.get('gallery', {})
        configured_dir_uris, path_mappings = get_configured_gallery_dirs(config)
        thumb_enabled = config.get('thumbnail_cache_enabled', False)

        requested_sort = sort if sort in {
            'title', 'actor', 'num', 'maker', 'date', 'size', 'mdate', 'random'
        } else 'date'
        requested_order = 'asc' if order == 'asc' else 'desc'
        use_pagination = bool(
            paged and per_page > 0 and (requested_sort != 'random' or random_seed is not None)
        )
        keyword = _browse_lower((q or '').strip())
        browse_tag = _browse_lower(tag or '')
        has_browse_filters = bool(keyword or browse_tag or favorites_only)

        # Direct Python callers (tests and internal callers) may omit the
        # FastAPI Query default entirely, in which case the default object is
        # not a string. Treat only a real string as a filter.
        actress_name = actress.strip() if isinstance(actress, str) else ''
        actress_names = None
        if actress_name:
            # Resolve aliases before touching the video table. A request for
            # an old name must include rows indexed under every current name
            # in the same alias group.
            actress_names = sorted(AliasRepository(db_path).resolve(actress_name))

        projection = {
            "directories": sorted(get_gallery_source_paths(gallery_config)),
            "path_mappings": path_mappings,
            "thumbnail_cache_enabled": thumb_enabled,
            "locale": locale,
            "page": page if use_pagination else 1,
            "per_page": per_page if use_pagination else 0,
            "sort": requested_sort if use_pagination else 'client',
            "order": requested_order if use_pagination else 'client',
            "actress_names": actress_names or [],
        }
        if has_browse_filters:
            projection.update(q=keyword, tag=browse_tag, favorites_only=favorites_only)
        revision = get_showcase_revision()
        db_fingerprint = compute_db_fingerprint(db_path)
        etag = None
        if requested_sort != 'random':
            etag = compute_etag(
                revision,
                db_fingerprint,
                projection,
            )

        if etag and _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})

        # feature/122 CD-122-1：分組在序列化層收斂，前端拿到的 videos 陣列已是
        # 合併後的一筆一組（多一個 part_tokens 欄位）。單檔片的 group 只有自己
        # 一個 member，_serialize_group() 輸出與改動前逐鍵逐值相同（AC-4）。
        groups = _load_showcase_groups(
            db_path,
            configured_dir_uris,
            path_mappings,
            actress_names,
            revision=revision,
            db_fingerprint=db_fingerprint,
        )

        if has_browse_filters:
            groups = [
                group for group in groups
                if _matches_browse_filters(group.members[0], keyword, browse_tag, favorites_only)
            ]
        total = len(groups)
        total_pages = 1
        if use_pagination:
            groups = _sort_groups(
                groups, requested_sort, requested_order,
                random_seed=random_seed, filtered=has_browse_filters,
            )
            total_pages = max(1, (total + per_page - 1) // per_page)
            page = min(page, total_pages)
            start = (page - 1) * per_page
            groups = groups[start:start + per_page]

        videos_json = [
            _serialize_group(g, path_mappings, thumb_enabled, locale)
            for g in groups
        ]

        resp = JSONResponse({
            "success": True,
            "videos": videos_json,
            "total": total,
            "page": page if use_pagination else 1,
            "per_page": per_page if use_pagination else 0,
            "total_pages": total_pages if use_pagination else 1,
            "paged": use_pagination,
            "actress_filter": actress_name,
        })
        if etag:
            resp.headers["ETag"] = etag
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    except Exception as e:
        logger.error("取得影片資料失敗: %s", e)
        locale = _showcase_locale()
        return JSONResponse({
            "success": False,
            "error": _showcase_text("video_data_load_failed", locale),
            "videos": [],
            "total": 0
        }, status_code=500)


def _find_showcase_video(repo, in_scope, path, number, title):
    if path and in_scope(path):
        video = repo.get_by_path(path)
        if video is not None:
            return video
    for value, by_number in ((number, True), (title, False)):
        if value:
            for video in repo.get_showcase_lookup_rows(value, by_number=by_number):
                if in_scope(video.path):
                    return video
    return None


@router.get("/video/lookup")
def lookup_video(
    path: Optional[str] = None,
    number: Optional[str] = None,
    title: Optional[str] = None,
):
    """Find one logical Showcase video by path, exact number, or exact title."""
    locale = None
    try:
        db_path = get_db_path()
        if db_path.exists():
            init_db(db_path)
            config = load_config()
            locale = _showcase_locale(config)
            configured_dir_uris, path_mappings = get_configured_gallery_dirs(config)
            repo = VideoRepository(db_path)

            def in_scope(candidate):
                return any(is_path_under_dir(candidate, uri) for uri in configured_dir_uris)

            video = _find_showcase_video(
                repo, in_scope, path, (number or '').strip(), (title or '').strip(),
            )
            if video is not None:
                group = None
                if part_token(uri_to_local_fs_path(video.path, path_mappings)):
                    group = resolve_group(repo, video.path, path_mappings)
                if group is None or not all(in_scope(member.path) for member in group.members):
                    group = VideoGroup(members=[video], part_tokens=[])
                return JSONResponse({
                    "success": True,
                    "video": _serialize_group(
                        group, path_mappings, config.get('thumbnail_cache_enabled', False), locale,
                    ),
                })
    except Exception as exc:
        logger.error("取得單筆影片失敗: %s", exc)
        return JSONResponse({
            "success": False,
            "error": _showcase_text("video_data_load_failed", locale or _showcase_locale()),
        }, status_code=500)
    return JSONResponse({
        "success": False,
        "error": _showcase_text("video_not_found", locale or _showcase_locale()),
    }, status_code=404)


@router.get("/video")
def get_video(path: str = Query(..., description="file:/// URI")):
    """取得單筆影片資料（用於 T3 refreshVideoData enrich 後刷新卡片）"""
    locale = _showcase_locale()
    try:
        db_path = get_db_path()
        if not db_path.exists():
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        init_db(db_path)
        repo = VideoRepository(db_path)

        config = load_config()
        locale = _showcase_locale(config)
        configured_dir_uris, path_mappings = get_configured_gallery_dirs(config)

        if not any(is_path_under_dir(path, uri) for uri in configured_dir_uris):
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        v = repo.get_by_path(path)
        if v is None:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        thumb_enabled = config.get('thumbnail_cache_enabled', False)

        # feature/122：用查到列的 v.path（而非使用者傳入的原始 path 字面，更可靠）
        # 算同資料夾候選列，反解該 path 所屬的組。找不到組（極端狀況：part-1 被
        # 刪但 part-2 還在、或路徑不再是任何組的代表）→ fail-safe 退回單檔序列化，
        # 不 500（CD-122-6）。
        group = resolve_group(repo, path, path_mappings, folder_source_uri=v.path)
        if group is None:
            return JSONResponse({"success": True,
                                 "video": _serialize_video(v, path_mappings, thumb_enabled, locale)})

        return JSONResponse({"success": True,
                             "video": _serialize_group(group, path_mappings, thumb_enabled, locale)})

    except Exception as e:
        logger.error("取得單筆影片失敗: %s", e)
        return JSONResponse(
            {
                "success": False,
                "error": _showcase_text(
                    "video_data_load_failed", _showcase_locale()
                ),
            },
            status_code=500,
        )


@router.delete("/video")
def delete_video(path: str = Query(..., description="file:/// URI")):
    """從收藏移除影片（71-T7，CD-10 / §1.6；feature/122 T4 改整組刪除）。

    只刪 DB row（repo.delete_by_paths，DB-only）+ 砍衍生縮圖 WebP
    （thumbnail_cache.invalidate）。**絕不 unlink 影片檔或原始封面檔。**

    刻意「無 scope guard」：issue #57 要刪的正是已移出 gallery 設定資料夾的
    stale DB row，那些 path 依定義不在任何 configured dir 下，scope guard 會
    擋掉正當用例。未知 path → delete_by_paths rowcount=0，安全 no-op。

    feature/122：合併卡刪除時反解同組全部成員，一次刪除整組 DB 列，並對
    每一個 member 呼叫 thumbnail_cache.invalidate。`deleted` 為本次刪除的列數。
    反解失敗（找不到組、或載入設定時拋例外）→ fail-safe 退回單路徑刪除，不 500。
    注意 try 只包住「反解組」那一段，**不包實際刪除**——DB 真的壞掉仍會照常
    拋出 500，不會偽裝成刪除成功。（路徑運算本身不拋：uri_to_fs_path 對畸形
    輸入是原樣回傳，那條路走的是「反解不到組 → 退回單筆」而非例外。）

    `def`（非 async）→ Starlette threadpool，body 內 DB / unlink 在 worker thread。
    不進 capabilities（D9）。
    """
    db_path = get_db_path()
    if not db_path.exists():
        return JSONResponse({"deleted": 0})

    init_db(db_path)
    repo = VideoRepository(db_path)

    group = None
    try:
        config = load_config()
        _, path_mappings = get_configured_gallery_dirs(config)
        group = resolve_group(repo, path, path_mappings)
    except Exception:
        logger.warning("delete_video: 分組反解失敗，退回單路徑刪除", exc_info=True)
        group = None

    if group is None:
        n = repo.delete_by_paths([path])
        thumbnail_cache.invalidate(path)
    else:
        member_paths = [m.path for m in group.members]
        n = repo.delete_by_paths(member_paths)
        for m in group.members:
            thumbnail_cache.invalidate(m.path)

    return JSONResponse({"deleted": n})


_MANUAL_DETECT_TIMEOUT_S = 5.0  # D2/D9: 前景與背景共用同一個 5 秒定義（CD-152d-1），不是批次上限外的安全網
_MANUAL_DETECT_WALL_BUDGET_S = 5.0
_manual_detect_executor = ThreadPoolExecutor(max_workers=1)


@router.post("/video/detect-focal")
def detect_video_focal(req: DetectFocalRequest):
    """使用者主動 force-detect 封面焦點預覽（98b-T4 CD-98b-7 / Codex P0；99a-T1a 改純預覽-only）。

    **安全不變式：body `path` 一律當 DB key，絕不當檔案路徑開啟。** 偵測目標是
    `row.cover_path` 反解的封面 fs（非 body path 的影片 URI）。
    - 非 DB path → 404（不開任何檔）。
    - configured-dir scope 外 → 拒（scope 外 force-detect 無意義）。
    - **不寫 DB**（99a-T1a）：純預覽供前端遮罩顯示，唯讀來源亦放行（D4/CD-7——
      偵測本身不寫入，不需要可寫權限）。要存入需另呼叫 `POST /video/save-focal` mutator。
    - row.cover_path 空或檔案不存在 → 固定字串（不崩）。
    - 無臉 → format_focal(None) = '' 回傳（不存）。

    回應（row 找到、in-scope 之後的所有分支：成功偵測 / 封面檔缺失）皆帶
    `cover_path`（row 當下的 DB-key `cover_path`，Codex PR#107 第二輪 P2）：
    前端拿這個值原樣存為 mask session 的 `expected_cover_path`，之後
    `POST /video/save-focal` 存檔時原樣帶回，讓 `update_manual_focal` 的
    compare-and-store 守衛比對「使用者觀察當下」與「存檔當下」的封面是否一致，
    擋掉 rescan/rescrape 換封面卻把舊座標存成新封面 manual 值的 race。
    成功分支另帶 ``reason``（CD-152d-4b 五值：``""`` / ``device_disabled`` /
    ``too_slow_auto_disabled`` / ``too_slow`` / ``failed``），供前端區分提示。
    `def`（非 async）→ threadpool。使用者回應有 5 秒 wall budget（`_MANUAL_DETECT_WALL_BUDGET_S`，
    逾時回 ``still_detecting``：背景那輪還在跑，這裡不記帳——它之後照既有規則記；
    等待時間含排隊與子程序啟動，不能當成「偵測本身太慢」停用）；以下描述的是**背景執行緒**的時間，不是 HTTP 回應會等多久：
    有計時預算的只有兩段：`_MANUAL_DETECT_TIMEOUT_S = 5.0`（偵測階段本身）＋ 最長 10 秒的子程序
    啟動逾時（`_STARTUP_TIMEOUT_S`，寫死在 `core/focal/subprocess_runner.py`，不受本端點傳入的
    `timeout_s` 影響），兩者相加 15 秒是**名義預算**。總 wall time 另外包含兩段**沒有 timeout**
    的等待：取全域 `_slot_lock`（`subprocess_runner.py` 裸 acquire）與 kill 之後的 `child.wait()`
    （已接受的 residual，見 CHANGELOG「封面放在 NAS／網路磁碟上而中途斷線」那條）。
    ⚠️ 停用狀態已於上方端點層短路，不會走到這裡，所以「關掉之後直接進手動」不受鎖排隊影響。
    **不進 capabilities（不揭露）。**
    """
    locale = _showcase_locale()
    try:
        db_path = get_db_path()
        if not db_path.exists():
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        init_db(db_path)
        repo = VideoRepository(db_path)

        row = repo.get_by_path(req.path)
        if row is None:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        config = load_config()
        locale = _showcase_locale(config)
        configured_dir_uris, path_mappings = get_configured_gallery_dirs(config)

        in_scope = any(is_path_under_dir(row.path, uri) for uri in configured_dir_uris)
        if not in_scope:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text(
                        "video_out_of_scope_detect", locale
                    ),
                },
                status_code=403,
            )

        # ★ Codex P0：取 row.cover_path（非 body path）反解封面 fs
        cover_fs = uri_to_local_fs_path(row.cover_path, path_mappings) if row.cover_path else ''
        if not row.cover_path or not os.path.isfile(cover_fs):
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("cover_not_found", locale),
                    "cover_path": row.cover_path,
                },
                status_code=400,
            )

        # 152d-T-D8：停用時在這裡就回，不要進 run_detection ——
        # pre_spawn_check 跑在全域 _slot_lock 裡面（subprocess_runner.py:298→309），
        # 進去等於排隊，而文案承諾的是「直接進手動拖曳」。斷路器的兩處檢查又都排在
        # pre_spawn_check 之前，已停用 + 斷路器已開會回 circuit_open → 前端跳「偵測失敗」。
        # 重用上面那份 config 快照（同一個 request 內取的，BE-CONFIG-05 的新鮮度要求成立）。
        # runner 內的 pre_spawn_check 保留不動，封住「這裡判完之後才被關掉」的窄競態。
        # 152d-T-D9：fail-open，鏡射 runner 內 pre_spawn_check 的既有契約
        # （subprocess_runner.py:309-315）。「config 查詢失敗」與「這台機器算不算得動人臉」
        # 是兩回事——查不到不可以當成停用，更不可以讓整個請求失敗。
        try:
            _focal_disabled = device_state.is_disabled_in(config)
        except Exception:
            logger.warning("focal 停用查詢失敗，fail-open 繼續偵測", exc_info=True)
            _focal_disabled = False
        if _focal_disabled:
            return JSONResponse({
                "success": True,
                "auto_focal": "",
                "cover_path": row.cover_path,
                "reason": "device_disabled",
            })

        decision = {}

        def _on_outcome(o):
            decision["just_disabled"] = device_state.record_manual_outcome(o)

        future = _manual_detect_executor.submit(
            run_detection,
            cover_fs, 0.71, job_key=str(uuid.uuid4()), timeout_s=_MANUAL_DETECT_TIMEOUT_S,
            pre_spawn_check=device_state.is_disabled, on_outcome=_on_outcome,
        )
        try:
            outcome = future.result(timeout=_MANUAL_DETECT_WALL_BUDGET_S)
        except TimeoutError:
            return JSONResponse({
                "success": True, "auto_focal": "", "cover_path": row.cover_path, "reason": "still_detecting",
            })
        focal = outcome.focal if outcome.kind == "FOUND" else None
        auto_focal = format_focal(focal)          # None → ''，純預覽不寫 DB
        reason = device_state.classify_manual_reason(
            outcome, decision.get("just_disabled", False),
        )
        return JSONResponse({
            "success": True,
            "auto_focal": auto_focal,
            "cover_path": row.cover_path,
            "reason": reason,
        })

    except Exception as e:
        logger.error("偵測焦點失敗: %s", e)
        return JSONResponse(
            {
                "success": False,
                "error": _showcase_text("focal_detect_failed", locale),
            },
            status_code=500,
        )


@router.post("/video/save-focal")
def set_manual_focal(req: ManualFocalRequest):
    """使用者手動存入焦點座標（99a-T1a，CD-2 / spec §3.9-2）。

    body {path, focal}；focal 非合法 "x.xxxx,y.xxxx"（[0,1]x[0,1]，含空字串）格式
    → 400 固定字串，**不碰 DB**（格式驗證先於 scope 檢查，非法輸入不需要多一次
    DB round-trip）。格式合法才進 scope guard：path 不存在 DB → 404；path 不在
    任何 configured dir 下 → 403，DB 皆不變。**不判 readonly**（D4/CD-7：唯讀不擋
    手動存，與 `/detect-focal` 現行為一致——mutator 從一開始就不含 readonly 邏輯）。
    正規化後存（`format_focal(parse_focal(...))`），與 `/detect-focal` 存
    `format_focal(focal)` 的既有慣例一致。原子單一 UPDATE 同時寫 auto_focal +
    crop_mode='manual'（`VideoRepository.update_manual_focal`）。

    body 另帶必填 `expected_cover_path`（Codex PR#107 第二輪 P2）：使用者開遮罩當下
    觀察到的 `cover_path`，原樣帶回與存檔當下的 `row.cover_path` 比對——不符（rescan/
    rescrape 期間換了封面）→ 409，DB 不變，前端應提示使用者重新開啟裁切工具。
    `def`（非 async）→ Starlette threadpool。**不進 capabilities（不揭露）。**
    """
    locale = _showcase_locale()
    parsed = parse_focal(req.focal)
    if parsed is None:
        return JSONResponse(
            {
                "success": False,
                "error": _showcase_text("focal_invalid", locale),
            },
            status_code=400,
        )

    try:
        db_path = get_db_path()
        if not db_path.exists():
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        init_db(db_path)
        repo = VideoRepository(db_path)

        row = repo.get_by_path(req.path)
        if row is None:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        config = load_config()
        locale = _showcase_locale(config)
        configured_dir_uris, _path_mappings = get_configured_gallery_dirs(config)

        in_scope = any(is_path_under_dir(row.path, uri) for uri in configured_dir_uris)
        if not in_scope:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text(
                        "video_out_of_scope_save", locale
                    ),
                },
                status_code=403,
            )

        normalized = format_focal(parsed)
        written = repo.update_manual_focal(req.path, normalized, req.expected_cover_path)
        if not written:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("cover_changed", locale),
                },
                status_code=409,
            )
        return JSONResponse({"success": True, "auto_focal": normalized})

    except Exception as e:
        logger.error("存入手動焦點失敗: %s", e)
        return JSONResponse(
            {
                "success": False,
                "error": _showcase_text("focal_save_failed", locale),
            },
            status_code=500,
        )


_TITLE_ERROR_KEYS = {
    "not_found": "error_not_found",
    "title_empty": "error_title_empty",
    "no_nfo": "error_no_nfo",
    "nfo_ambiguous": "error_nfo_ambiguous",
    "nfo_unreadable": "error_nfo_unreadable",
    "storage_permission_required": "error_storage_permission_required",
    "nfo_write_failed": "error_nfo_write_failed",
    "db_write_failed": "error_db_write_failed",
    "invalid_path": "error_invalid_path",
}


def _title_fail(code: str, locale: str | None = None) -> dict:
    """寫回失敗一律 HTTP 200 ＋ {success:false, error:<code>, message}。"""
    locale = locale or _showcase_locale()
    key = _TITLE_ERROR_KEYS.get(code, "error_nfo_write_failed")
    return {
        "success": False,
        "error": code,
        "message": i18n_t(f"runtime.title.{key}", locale=locale),
    }


def _new_original_title(req, video) -> str:
    """original_title 三態：None＝沿用（現值也空就搬目前標題本體）；""＝清空；非空＝設定。"""
    if req.original_title is not None:
        return req.original_title
    return video.original_title or video.title


def _locate_readonly_nfo(video, path_mappings: dict, output_uri: str):
    """唯讀來源：委派 core.nfo_locator._locate_output_nfo（單一真理來源）。"""
    return _locate_output_nfo(video, output_uri, path_mappings)


_DEFAULT_LOCATE_READONLY_NFO = _locate_readonly_nfo


def _locate_title_nfo(video, config: dict, path_mappings: dict):
    """回 (nfo_path, err)：委派 core.nfo_locator.locate_nfo_for_video。"""
    if _locate_readonly_nfo is not _DEFAULT_LOCATE_READONLY_NFO:
        owning = resolve_owning_output_root(video.path, config)
        if owning is not None:
            return _locate_readonly_nfo(video, path_mappings, owning[2])
    return locate_nfo_for_video(video, config, path_mappings)


def _write_title_nfo(nfo_path: str, video, body: str, new_original: str, fmt: str) -> Optional[str]:
    """改寫 NFO 標題元素；成功回 None，失敗回錯誤碼（NFO 先、DB 後，無回滾）。"""
    try:
        rewrite_nfo_titles(
            nfo_path, number=video.number or '', title_body=body, original_title=new_original,
            actors=video.actresses, maker=video.maker, date=video.release_date,
            nfo_title_format=fmt,
        )
    except NfoNotFoundError:
        return "no_nfo"
    except NfoParseError:
        return "nfo_unreadable"
    except AndroidStoragePermissionError:
        return "storage_permission_required"
    except AndroidStorageWriteError as e:
        logger.error("[title-writeback] SAF NFO 寫入失敗: %s", e)
        return "nfo_write_failed"
    except Exception as e:
        logger.error("[title-writeback] NFO 寫入失敗: %s", e)
        return "nfo_write_failed"
    return None


def _create_title_nfo(video, body: str, new_original: str, config: dict, path_mappings: dict):
    """Create the missing sidecar NFO and return ``(path, error)``."""
    owning = resolve_owning_output_root(video.path, config)
    if owning is not None:
        if not video.output_dir:
            return None, "no_nfo"
        output_dir = Path(uri_to_local_fs_path(video.output_dir, path_mappings))
        video_fs = Path(uri_to_local_fs_path(video.path, path_mappings))
        nfo_path = output_dir / f"{video_fs.stem}.nfo"
    else:
        nfo_path = Path(
            uri_to_local_fs_path(video.path, path_mappings)
        ).with_suffix(".nfo")

    scraper_config = config.get("scraper", {})
    external_manager = scraper_config.get("external_manager", "off")
    created = generate_nfo(
        number=video.number or "",
        title=body,
        original_title=new_original,
        actors=video.actresses,
        tags=video.tags,
        date=video.release_date,
        maker=video.maker,
        output_path=str(nfo_path),
        has_poster=bool(video.cover_path) and external_manager != "off",
        has_fanart=bool(video.cover_path) and external_manager != "off",
        director=video.director,
        duration=video.duration,
        series=video.series or "",
        label=video.label,
        user_tags=video.user_tags,
        external_manager=external_manager,
        nfo_title_format=scraper_config.get(
            "nfo_title_format", "[{num}]{title}"
        ),
    )
    if not created:
        return None, "nfo_write_failed"
    return str(nfo_path), None


def _apply_title_writeback(
    repo,
    video,
    req,
    config: dict,
    path_mappings: dict,
    locale: str | None = None,
) -> dict:
    locale = locale or _showcase_locale(config)
    fmt = config.get("scraper", {}).get("nfo_title_format", '[{num}]{title}')
    _display, body = build_display_title(
        video.number or '', strip_illegal_xml_chars(req.title).strip(), '',
        video.actresses, video.maker, video.release_date, fmt,
    )
    if not body:
        return _title_fail("title_empty", locale)
    new_original = strip_illegal_xml_chars(_new_original_title(req, video))

    nfo_path, loc_err = _locate_title_nfo(video, config, path_mappings)
    if nfo_path is None:
        if loc_err == "no_nfo":
            nfo_path, create_err = _create_title_nfo(
                video, body, new_original, config, path_mappings
            )
            if create_err is not None:
                return _title_fail(create_err, locale)
            new_mtime = nfo_mtime_or_none(Path(nfo_path))
            if new_mtime is None:
                new_mtime = video.nfo_mtime
            written = repo.update_titles(video.path, body, new_original, new_mtime)
            if not written:
                return _title_fail("not_found", locale)
            return {
                "success": True,
                "title": body,
                "original_title": new_original,
                "needs_translate": _needs_translate(
                    body,
                    new_original,
                    new_mtime,
                    proper_terms=video.actresses,
                ),
                "can_translate": _can_manual_translate(
                    body,
                    new_original,
                    new_mtime,
                    proper_terms=video.actresses,
                ),
                "nfo_updated": True,
                "nfo_created": True,
            }
        return _title_fail(loc_err, locale)
    nfo_err = _write_title_nfo(nfo_path, video, body, new_original, fmt)
    if nfo_err is not None:
        return _title_fail(nfo_err, locale)

    # 取實際寫入那份 NFO 的 mtime；取不到沿用舊值（下次掃描最多多讀一次）
    new_mtime = nfo_mtime_or_none(Path(nfo_path))
    if new_mtime is None:
        new_mtime = video.nfo_mtime
    try:
        written = repo.update_titles(video.path, body, new_original, new_mtime)
    except Exception as e:
        logger.error("[title-writeback] DB 寫入失敗: %s", e)
        return _title_fail("db_write_failed", locale)
    if not written:
        return _title_fail("not_found", locale)
    return {"success": True, "title": body, "original_title": new_original,
            "needs_translate": _needs_translate(
                body,
                new_original,
                new_mtime,
                proper_terms=video.actresses,
            ),
            "can_translate": _can_manual_translate(
                body,
                new_original,
                new_mtime,
                proper_terms=video.actresses,
            ),
            "nfo_updated": True}


@router.post("/video/title")
def write_video_title(req: TitleWritebackRequest):
    """燈箱翻譯／復原：NFO 標題與 DB 同步改寫（先 NFO、後 DB；沒有任何回滾）。

    失敗一律 HTTP 200 ＋ {success:false, error:<code>}。`def`（非 async）→ threadpool。
    端點內不呼叫翻譯；唯讀來源只改輸出夾那份 NFO，來源零寫入。
    """
    locale = _showcase_locale()
    try:
        db_path = get_db_path()
        if not db_path.exists():
            return _title_fail("not_found", locale)
        init_db(db_path)
        repo = VideoRepository(db_path)
        video = repo.get_by_path(req.file_path)
        if video is None:
            return _title_fail("not_found", locale)
        config = load_config()
        locale = _showcase_locale(config)
        configured_dir_uris, path_mappings = get_configured_gallery_dirs(config)
        if not any(is_path_under_dir(video.path, uri) for uri in configured_dir_uris):
            return _title_fail("not_found", locale)
        return _apply_title_writeback(
            repo, video, req, config, path_mappings, locale
        )
    except ValueError:
        return _title_fail("invalid_path", locale)
    except Exception as e:
        logger.error("[title-writeback] 未預期錯誤: %s", e)
        return _title_fail("nfo_write_failed", locale)


@router.get("/source-status")
async def get_source_status():
    from core.source_reachability import (
        get_snapshot,
        schedule_reprobe_if_stale,
        unc_host,
        wait_for_first_probe,
    )

    await schedule_reprobe_if_stale()
    await wait_for_first_probe()
    snapshot = get_snapshot()
    out = []
    seen_displays = set()
    for path, status in snapshot.items():
        if status not in ("unreachable", "no_permission"):
            continue
        host = unc_host(path)
        display = host if host else path
        # spec F3：同一主機底下多個來源合成一個名字。去重在端點做（CD-6：顯示名由端點算、
        # 前端不做字串處理），否則 footer 會列出兩次同一台 NAS，「N 個位置」也會多算。
        if display in seen_displays:
            continue
        seen_displays.add(display)
        out.append({"path": path, "display": display, "status": status,
                    "reason": status,
                    "dsm_hint": DSM_PERMISSION_HINT if status == "no_permission" and is_synology() else None})
    return out

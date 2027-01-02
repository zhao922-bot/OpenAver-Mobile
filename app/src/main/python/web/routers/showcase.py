"""
Showcase API 路由 - 影片展示資料端點

端點：
- GET /api/showcase/videos        — 取得所有影片資料（供 Showcase 頁面客戶端渲染）
- GET /api/showcase/video?path=   — 取得單筆影片資料（供 T3 enrich 後刷新卡片）
"""

import json
from collections import OrderedDict
import os
import random
import threading
import uuid
from pathlib import Path
from typing import Optional
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from core.database import AliasRepository, VideoRepository, get_db_path, init_db
from core.database import version_tracker
from core.mobile_tags import hidden_tags, visible
from core.database.video import FAVORITE_TIERS, matches_rating, strongest_rating
from core.database.version_tracker import (
    compute_db_fingerprint,
    compute_etag,
    etag_matches,
    get_showcase_revision,
)
from core.nfo_locator import _locate_output_nfo, describe_conflict
from core.path_utils import (
    is_path_under_dir,
    uri_to_local_fs_path,
)
from core.logger import get_logger
from core.platform_info import DSM_PERMISSION_HINT, is_synology
from core.config import load_config, get_gallery_source_paths, get_configured_gallery_dirs
from core.gallery_scanner import video_matches_scan_filters
from core.video_extensions import get_video_extensions
from core.title_language import title_needs_translation
from core.organizer import generate_nfo
from core.title_writeback import apply_title_writeback
from core.focal import device_state, format_focal, parse_focal
from core.focal.subprocess_runner import run_detection
from core import thumbnail_cache, mobile_media, mobile_works, mobile_actor_cards, mobile_cast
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
    expected_title: Optional[str] = None
    expected_original_title: Optional[str] = None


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
    with _order_lock:
        _ordered_pages.clear()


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


@dataclass
class _BrowseGroup(VideoGroup):
    playable_indices: list[int]


def _visible_group(group, extensions: set[str], min_size_bytes: int, mappings=None) -> Optional[_BrowseGroup]:
    playable_indices = [
        i for i, member in enumerate(group.members)
        if video_matches_scan_filters(member, extensions, min_size_bytes, mappings)
    ]
    if playable_indices:
        return _BrowseGroup(group.members, group.part_tokens, playable_indices)
    return None


def _playable_indices(group):
    return getattr(group, 'playable_indices', range(len(group.members)))


def _serialize_group(
    group,
    path_mappings: dict,
    enabled: bool = False,
    locale: str | None = None,
    hidden=(),
) -> dict:
    """Keep the representative's identity and metadata, with an eligible playlist."""
    base = _serialize_video(group.members[0], path_mappings, enabled, locale)
    if hidden:
        base['tags'] = ','.join(visible(_browse_csv_values(group.members[0].tags), hidden))
        base['user_tags'] = visible(base['user_tags'], hidden)
    indices = _playable_indices(group)
    # A multipart group can have just one playable part. Emit its path so
    # consumers select it even when it differs from the card's identity.
    if len(group.members) > 1:
        base['size'] = sum(group.members[i].size_bytes or 0 for i in indices)
        base['part_tokens'] = [group.part_tokens[i] for i in indices]
        base['part_paths'] = [group.members[i].path for i in indices]
    else:
        base['part_tokens'] = []
        base['part_paths'] = []
    return base


def _group_sort_key(group, sort: str):
    """Return the same primary sort value the showcase client uses."""
    video = group.members[0]
    if sort == 'size':
        return sum(group.members[i].size_bytes or 0 for i in _playable_indices(group))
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
    import unicodedata
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    # Match Dart's simple lowercase mapping for dotted I and Greek sigma.
    return value.replace('İ', 'i').replace('Σ', 'σ').lower()


def _browse_csv_values(values):
    # The mobile model splits and trims the comma-separated API fields.
    return [value for part in ','.join(values or []).split(',') if (value := part.strip())]


def _matches_browse_filters(video, keyword: str, tag: str, favorites_only: bool, hidden=(),
                            alias_hits=()) -> bool:
    if favorites_only and (video.user_rating or 0) <= 0:
        return False
    if not (tag or keyword):
        return True
    tags = visible((*_browse_csv_values(video.tags), *(video.user_tags or [])), hidden)
    if tag and not any(_browse_lower(str(value)) == tag for value in tags):
        return False
    if not keyword:
        return True
    if alias_hits and any(n in alias_hits for n in video.actresses or []):
        return True
    fields = (
        video.number, video.title, getattr(video, "original_title", ""),
        video.maker, video.director, video.series, video.label,
        *_browse_csv_values(video.actresses), *tags,
    )
    return any(keyword in _browse_lower(str(value)) for value in fields if value is not None)


def _sort_groups(groups, sort: str, order: str, *,
                 random_seed: Optional[int] = None, filtered: bool = False, aliases=None):
    """Sort before slicing so server pages have stable global order."""
    if sort == 'random':
        shuffled = list(groups)
        random.Random(random_seed).shuffle(shuffled)
        return shuffled

    def key(group):
        value = _group_sort_key(group, sort)
        if sort == 'actor' and (filtered or aliases):
            raw = _browse_csv_values(group.members[0].actresses)
            value = ','.join(mobile_cast.display(raw, aliases) if aliases else raw)
        if not filtered:
            return value
        # Filtered mobile lists previously sorted their decoded display fields.
        if sort in {'actor', 'title', 'num', 'maker'}:
            value = _browse_lower(value)
        if sort == 'mdate':
            return int(value)
        # Dart compares strings by UTF-16 code unit.
        return value.encode('utf-16-be') if isinstance(value, str) else value

    # Keep DB insertion order for equal keys in either direction.
    return sorted(groups, key=key, reverse=order == 'desc')


_etag_matches = etag_matches


def _work_rating(work):
    return strongest_rating(getattr(g.members[0], 'user_rating', 0) for g in (work.lead, *work.others))


def _mobile_card(work, facts, mappings, thumbs, locale, hidden=(), aliases=None):
    rating = _work_rating(work)

    def version(group):
        data = _serialize_group(group, mappings, thumbs, locale, hidden)
        if aliases:
            names = _browse_csv_values(group.members[0].actresses)
            data['actresses'] = ','.join(mobile_cast.display(names, aliases))
        data['user_rating'] = rating
        data['media'] = mobile_works.media_for(group, facts)
        return data

    card = version(work.lead)
    card['other_versions'] = [version(v) for v in work.others]
    return card


class MediaPulse(BaseModel):
    active: bool = True
    retry: bool = False
    refresh_tracks: bool = False


@router.post("/media-status")
def media_status(body: MediaPulse):
    """No paths from the caller. Only the gallery view registers files."""
    index = mobile_media.library_index(get_db_path())
    if body.refresh_tracks and body.active:
        return index.pulse(active=True, retry=body.retry, refresh_tracks=True)
    return index.pulse(active=body.active, retry=body.retry)


class EditionChoice(BaseModel):
    path: str


@router.post("/media-version")
def remember_version(body: EditionChoice):
    return {"success": mobile_media.library_index(get_db_path()).choose(body.path)}


# These tuples contain references to the shared read-only library rows. Bound
# retention across sort/filter changes and never cache rendered JSON or URLs.
_order_lock = threading.Lock()
_ordered_pages = OrderedDict()


def _load_showcase_groups(
    db_path: Path,
    configured_dir_uris: set[str],
    path_mappings: dict,
    actress_names: Optional[list[str]],
    *,
    video_extensions: set[str],
    min_size_bytes: int,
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
            tuple(sorted(video_extensions)),
            min_size_bytes,
        )
        with _showcase_groups_cache_lock:
            if _showcase_groups_cache is not None and _showcase_groups_cache[0] == cache_key:
                return list(_showcase_groups_cache[1])

    repo = VideoRepository(db_path)
    all_videos = [
        v for v in repo.get_showcase_browse_rows(configured_dir_uris, actress_names)
        if any(is_path_under_dir(v.path, uri) for uri in configured_dir_uris)
    ]
    groups = [
        visible for group in group_rows(
            all_videos,
            fs_path_of=lambda v: uri_to_local_fs_path(v.path, path_mappings),
        )
        if (visible := _visible_group(group, video_extensions, min_size_bytes, path_mappings)) is not None
    ]
    if can_cache and cache_key is not None:
        with _showcase_groups_cache_lock:
            _showcase_groups_cache = (cache_key, tuple(groups))
    return groups


@router.post("/videos")
def selected_videos(request: Request, ids: list[int],
                    page: int = Query(1, ge=1), per_page: int = Query(45, ge=1, le=500),
                    sort: str = 'date', order: str = 'desc', q: Optional[str] = None,
                    actress: Optional[str] = None, tag: Optional[str] = None,
                    favorites_only: bool = False, favorite_tier: str = '', favorite_op: str = 'eq',
                    random_seed: Optional[int] = None, quality: str = '', anchor_path: str = ''):
    """An ephemeral analysis selection only narrows normal in-library results."""
    request.state.insights_ids = set(ids)
    return get_videos(request, page=page, per_page=per_page, sort=sort, order=order,
                      paged=True, mobile_view=True, q=q, actress=actress, tag=tag,
                      favorites_only=favorites_only, favorite_tier=favorite_tier,
                      favorite_op=favorite_op, random_seed=random_seed, quality=quality,
                      anchor_path=anchor_path)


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
    favorite_tier: str = '',
    favorite_op: str = 'eq',
    random_seed: Optional[int] = None,
    missing_thumbnails: bool = False,
    mobile_view: bool = False,
    quality: str = '',
    anchor_path: str = '',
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
            if missing_thumbnails:
                return JSONResponse({"success": True, "thumbnails": [], "total_pages": 0})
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
        video_extensions = get_video_extensions(config)
        min_size_bytes = gallery_config.get('min_size_mb', 0) * 1024 * 1024
        thumb_enabled = config.get('thumbnail_cache_enabled', False)

        requested_sort = sort if sort in {
            'title', 'actor', 'num', 'maker', 'date', 'size', 'mdate', 'random'
        } else 'date'
        requested_order = 'asc' if order == 'asc' else 'desc'
        use_pagination = bool(
            paged and per_page > 0 and (requested_sort != 'random' or random_seed is not None)
        )
        hidden = hidden_tags(db_path)
        keyword = _browse_lower((q or '').strip())
        browse_tag = _browse_lower(tag or '')
        if (favorite_tier and not FAVORITE_TIERS.get(favorite_tier)) or favorite_op not in ('eq', 'gte', 'lte'):
            return JSONResponse({"success": False, "error": "Invalid favorite filter"}, status_code=400)
        has_browse_filters = bool(keyword or browse_tag or favorites_only or favorite_tier)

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
            "video_extensions": sorted(video_extensions),
            "min_size_bytes": min_size_bytes,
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
            if favorite_tier:
                projection.update(favorite_tier=favorite_tier, favorite_op=favorite_op)
        revision = get_showcase_revision()
        db_fingerprint = compute_db_fingerprint(db_path)
        etag = None
        # Cache-file existence changes independently of the DB revision.
        if not mobile_view and not missing_thumbnails and requested_sort != 'random':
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
            video_extensions=video_extensions,
            min_size_bytes=min_size_bytes,
            revision=revision,
            db_fingerprint=db_fingerprint,
        )

        aliases = mobile_actor_cards.display_names(db_path) if mobile_view else {}
        if mobile_view:
            matching = {shown for name, shown in aliases.items() if keyword and keyword in _browse_lower(name)}
            alias_hits = {name for name, shown in aliases.items() if shown in matching}
            index = mobile_media.library_index(db_path)
            index.register((v for group in groups for v in mobile_works.playable(group)),
                           config, partial=bool(actress_names),
                           snapshot_key=(revision, db_fingerprint, tuple(sorted(video_extensions)), min_size_bytes))
            media_revision = index.status().get("revision", 0)
            facts = index.snapshot()
            ids = getattr(getattr(request, 'state', None), 'insights_ids', None)
            order_key = None
            ordered = None
            if use_pagination and VideoRepository is _DEFAULT_VIDEO_REPOSITORY and (
                    VideoRepository.get_showcase_browse_rows is _DEFAULT_GET_SHOWCASE_BROWSE_ROWS):
                # The selection excludes page, page size and anchor. Transient
                # thumbnail existence and pending counts are still read live.
                order_key = (
                    str(db_path), revision, db_fingerprint, index, media_revision,
                    tuple(sorted(configured_dir_uris)), tuple(sorted(path_mappings.items())),
                    tuple(sorted(video_extensions)), min_size_bytes, tuple(actress_names or ()),
                    requested_sort, requested_order, random_seed, keyword, browse_tag,
                    favorites_only, favorite_tier, favorite_op, quality, frozenset(hidden),
                    tuple(sorted(aliases.items())), None if ids is None else frozenset(ids),
                )
                with _order_lock:
                    ordered = _ordered_pages.get(order_key)
                    if ordered is not None:
                        _ordered_pages.move_to_end(order_key)
            if ordered is None:
                groups = mobile_works.group_works(
                    groups, facts, index.choices(), quality=quality,
                    accept=(lambda row: _matches_browse_filters(row, keyword, browse_tag, False, hidden, alias_hits))
                    if keyword or browse_tag else None,
                )
                if ids is not None:
                    groups = [work for work in groups if mobile_works.selection_id(work) in ids]
                if favorites_only or favorite_tier:
                    # Seeded shuffle depends on input length. Shuffle the same works
                    # as All, then collect each tier in that relative order.
                    if use_pagination and requested_sort == 'random':
                        groups = _sort_groups(groups, requested_sort, requested_order,
                                              random_seed=random_seed)
                    by_grade = {}
                    for work in groups:
                        rating = _work_rating(work)
                        if rating and matches_rating(rating, favorite_tier, favorite_op):
                            by_grade.setdefault(rating, []).append(work)
                    groups = []
                    for rating in sorted(by_grade):
                        bucket = by_grade[rating]
                        if use_pagination and requested_sort != 'random':
                            bucket = _sort_groups(bucket, requested_sort, requested_order,
                                                  filtered=bool(keyword or browse_tag), aliases=aliases)
                        groups.extend(bucket)
                elif use_pagination:
                    groups = _sort_groups(groups, requested_sort, requested_order, random_seed=random_seed,
                                          filtered=has_browse_filters, aliases=aliases)
                if order_key is not None:
                    with _order_lock:
                        _ordered_pages[order_key] = tuple(groups)
                        while len(_ordered_pages) > 3:
                            _ordered_pages.popitem(last=False)
            else:
                groups = ordered
        elif has_browse_filters:
            groups = [
                group for group in groups
                if _matches_browse_filters(group.members[0], keyword, browse_tag, favorites_only, hidden)
                and matches_rating(group.members[0].user_rating, favorite_tier, favorite_op)
            ]
        total = len(groups)
        total_pages = 1
        anchor_index = -1
        if use_pagination:
            if not mobile_view:
                groups = _sort_groups(
                    groups, requested_sort, requested_order,
                    random_seed=random_seed, filtered=has_browse_filters, aliases=aliases,
                )
            if mobile_view and anchor_path:
                anchor_index = next((i for i, w in enumerate(groups)
                                     if any(v.path == anchor_path for g in (w.lead, *w.others)
                                            for v in g.members)), -1)
            total_pages = max(1, (total + per_page - 1) // per_page)
            page = min(page, total_pages)
            start = (page - 1) * per_page
            groups = groups[start:start + per_page]

        if missing_thumbnails:
            # Only return in-scope, visible representatives. No source image reads
            # or generation in the listing. The normal thumb route revalidates
            # paths when work is actually admitted.
            if not use_pagination or not thumb_enabled:
                return JSONResponse({"success": True, "thumbnails": [], "total_pages": 0})
            pending, preview = [], []
            for index, group in enumerate(groups):
                video = group.members[0]
                if not video.cover_path:
                    continue
                local_url = f"/api/gallery/thumb?path={quote(video.path, safe='')}"
                # Include the next screen in library order. Flutter budgets how
                # many to decode using the actual grid width and free image cache.
                if page == 1 and index < 24:
                    preview.append(local_url)
                if not thumbnail_cache.thumb_file_for(video.path).is_file():
                    pending.append(local_url)
            return JSONResponse({
                "success": True, "page": page, "total_pages": total_pages,
                "thumbnails": pending, "preview": preview,
            }, headers={"Cache-Control": "no-store"})

        videos_json = [
            _mobile_card(g, facts, path_mappings, thumb_enabled, locale, hidden, aliases) if mobile_view
            else _serialize_group(g, path_mappings, thumb_enabled, locale, hidden)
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
            **({"media_status": index.status(), "anchor_index": anchor_index} if mobile_view else {}),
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


def _find_showcase_videos(repo, in_scope, path, number, title):
    if path and in_scope(path):
        video = repo.get_by_path(path)
        if video is not None:
            yield video
    for value, by_number in ((number, True), (title, False)):
        if value:
            for video in repo.get_showcase_lookup_rows(value, by_number=by_number):
                if in_scope(video.path):
                    yield video


def _resolve_browse_group(repo, video, in_scope, path_mappings, config):
    group = None
    if part_token(uri_to_local_fs_path(video.path, path_mappings)):
        group = resolve_group(repo, video.path, path_mappings)
    if group is None or not all(in_scope(member.path) for member in group.members):
        group = VideoGroup(members=[video], part_tokens=[])
    min_size_bytes = config.get('gallery', {}).get('min_size_mb', 0) * 1024 * 1024
    return _visible_group(group, get_video_extensions(config), min_size_bytes, path_mappings)


def _playback_identity(video, config):
    """Bounded reads on the HTTP worker, never on the UI thread or per grid item."""
    import hashlib
    from core.mobile_download_state import file_stamp
    from core.mobile_transfer import DownloadError
    from core.nfo_locator import resolve_library_media
    from core.scrapers.utils import normalize_number_impl

    if not video:
        return ""
    mappings = (config.get("gallery") or {}).get("path_mappings", {})
    try:
        local = uri_to_local_fs_path(video.path, mappings)
        media, _, _ = resolve_library_media(local, config, mappings)
        stamp = file_stamp(media)
    except (DownloadError, OSError, RuntimeError, ValueError):
        return ""
    # A rename or metadata edit need not reset progress. Include catalogue
    # identity to distinguish different releases with identical samples.
    number = normalize_number_impl(video.number or "").replace("_", "-")
    body = f"{number}:{stamp['size']}:{stamp['sample']}"
    return "v1-" + hashlib.sha256(body.encode()).hexdigest()


@router.get("/video/playback-identity")
def playback_identity(path: str):
    db = get_db_path()
    if not db.is_file():
        return {"identity": ""}
    config = load_config()
    row = VideoRepository(db).get_by_path(path)
    identity = _playback_identity(row, config)
    return {"identity": identity, "original_title": row.original_title if identity else ""}


@router.get("/video/lookup")
def lookup_video(
    path: Optional[str] = None,
    number: Optional[str] = None,
    title: Optional[str] = None,
    mobile_view: bool = False,
    include_identity: bool = False,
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

            for video in _find_showcase_videos(
                repo, in_scope, path, (number or '').strip(), (title or '').strip(),
            ):
                if mobile_view:
                    card = _mobile_for_path(db_path, video.path, config, locale)
                    if card is not None:
                        response = {"success": True, "video": card}
                        if include_identity and path == video.path:
                            response["playback_identity"] = _playback_identity(video, config)
                        return JSONResponse(response)
                    continue
                group = _resolve_browse_group(repo, video, in_scope, path_mappings, config)
                if group is None:
                    continue
                return JSONResponse({
                    "success": True,
                    "video": _serialize_group(
                        group, path_mappings, config.get('thumbnail_cache_enabled', False), locale, hidden_tags(db_path),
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
def get_video(path: str = Query(..., description="file:/// URI"), mobile_view: bool = False):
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

        def in_scope(candidate):
            return any(is_path_under_dir(candidate, uri) for uri in configured_dir_uris)

        if mobile_view:
            card = _mobile_for_path(db_path, path, config, locale) if in_scope(path) else None
            if card is not None:
                return JSONResponse({"success": True, "video": card})
            return JSONResponse({"success": False, "error": _showcase_text("video_not_found", locale)},
                                status_code=404)
        v = repo.get_by_path(path) if in_scope(path) else None
        group = _resolve_browse_group(repo, v, in_scope, path_mappings, config) if v is not None else None
        if group is None:
            return JSONResponse(
                {
                    "success": False,
                    "error": _showcase_text("video_not_found", locale),
                },
                status_code=404,
            )

        thumb_enabled = config.get('thumbnail_cache_enabled', False)

        return JSONResponse({"success": True,
                             "video": _serialize_group(group, path_mappings, thumb_enabled, locale, hidden_tags(db_path))})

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


def _mobile_for_path(db_path, path, config, locale):
    """Use the mobile edition and exact segment in every navigation path."""
    roots, mappings = get_configured_gallery_dirs(config)
    extensions = get_video_extensions(config)
    minimum = config.get('gallery', {}).get('min_size_mb', 0) * 1024 * 1024
    revision, fingerprint = get_showcase_revision(), compute_db_fingerprint(db_path)
    groups = _load_showcase_groups(
        db_path, roots, mappings, None, video_extensions=extensions,
        min_size_bytes=minimum, revision=revision, db_fingerprint=fingerprint,
    )
    index = mobile_media.library_index(db_path)
    index.register((r for g in groups for r in mobile_works.playable(g)), config,
                   snapshot_key=(revision, fingerprint, tuple(sorted(extensions)), minimum))
    facts = index.snapshot()
    folder = path.rpartition('/')[0]
    nearby = [g for g in groups if g.members[0].path.rpartition('/')[0] == folder]
    for work in mobile_works.group_works(nearby, facts, {}):
        editions = (work.lead, *work.others)
        for edition in editions:
            if any(member.path == path for member in edition.members):
                chosen = mobile_works.Work(edition, [g for g in editions if g is not edition])
                return _mobile_card(chosen, facts, mappings, config.get('thumbnail_cache_enabled', False),
                                    locale, hidden_tags(db_path), mobile_actor_cards.display_names(db_path))
    return None


def _video_cast(path, change=None):
    db_path = get_db_path()
    if db_path.is_file():
        config = load_config()
        card = _mobile_for_path(db_path, path, config, _showcase_locale(config))
        if card and card['path'] == path:
            # Re-resolve the edition on every change. Client input never supplies extra paths.
            paths = list(dict.fromkeys([path, *card['part_paths']]))
            try:
                return mobile_cast.cast(db_path, paths, change)
            except mobile_actor_cards.CardError as exc:
                return JSONResponse(dict(success=False, code=exc.code), status_code=exc.status)
    return JSONResponse(dict(success=False, code='missing'), status_code=404)


@router.get('/video/cast')
def video_cast(path: str):
    return _video_cast(path)


@router.post('/video/cast')
def edit_video_cast(request: mobile_cast.CastEdit):
    return _video_cast(request.path, request)


def _confirmed_edition(db_path, path, expected):
    """Never expand a stale playlist or trust client paths."""
    try:
        playlist = json.loads(expected)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(playlist, list) or not playlist or not all(isinstance(p, str) for p in playlist):
        return None
    config = load_config()
    card = _mobile_for_path(db_path, path, config, _showcase_locale(config))
    if not card or card['path'] != path:
        return None
    confirmed = card['part_paths'] or [path]
    return confirmed if confirmed == playlist else None


@router.delete("/video")
def delete_video(path: str = Query(..., description="file:/// URI"), expected: Optional[str] = None):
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

    if expected is not None:
        confirmed = _confirmed_edition(db_path, path, expected)
        if not confirmed:
            return JSONResponse({"deleted": 0, "error": "edition_changed"}, status_code=409)
        n = repo.delete_by_paths(confirmed)
        for member in confirmed:
            thumbnail_cache.invalidate(member)
        return JSONResponse({"deleted": n})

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
_manual_detect_slot = threading.BoundedSemaphore(1)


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

        pending = {"success": True, "auto_focal": "", "cover_path": row.cover_path, "reason": "still_detecting"}
        if not _manual_detect_slot.acquire(blocking=False):
            return JSONResponse(pending)
        try:
            future = _manual_detect_executor.submit(
                run_detection,
                cover_fs, 0.71, job_key=str(uuid.uuid4()), timeout_s=_MANUAL_DETECT_TIMEOUT_S,
                pre_spawn_check=device_state.is_disabled, on_outcome=_on_outcome,
            )
        except BaseException:
            _manual_detect_slot.release()
            raise
        # A request timeout or disconnect can precede actual worker completion.
        future.add_done_callback(lambda _: _manual_detect_slot.release())
        try:
            outcome = future.result(timeout=_MANUAL_DETECT_WALL_BUDGET_S)
        except TimeoutError:
            return JSONResponse(pending)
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
        logger.error("偵測焦點失敗: %s", type(e).__name__)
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
    "source_changed": "error_source_changed",
    "no_nfo": "error_no_nfo",
    "nfo_ambiguous": "error_nfo_ambiguous",
    "nfo_number_conflict": "error_nfo_number_conflict",
    "nfo_rollback_failed": "error_nfo_rollback_failed",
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


def _locate_readonly_nfo(video, path_mappings: dict, output_uri: str):
    """Locate the existing readonly NFO under its current output root."""
    return _locate_output_nfo(video, output_uri, path_mappings)


def _create_title_nfo(nfo_path: Path, video, body: str, new_original: str, config: dict) -> bool:
    """Populate a new Web sidecar with available library metadata."""
    if nfo_path.exists() or nfo_path.is_symlink():
        raise FileExistsError(str(nfo_path))
    scraper_config = config.get("scraper", {})
    external_manager = scraper_config.get("external_manager", "off")
    return generate_nfo(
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


def _apply_title_writeback(
    repo,
    video,
    req,
    config: dict,
    path_mappings: dict,
    locale: str | None = None,
) -> dict:
    locale = locale or _showcase_locale(config)
    result = apply_title_writeback(
        repo, video, req.title, req.original_title, config, path_mappings,
        create_nfo=_create_title_nfo,
        expected_title=req.expected_title,
        expected_original_title=req.expected_original_title,
    )
    if not result["success"]:
        return describe_conflict(_title_fail(result["error"], locale), result)

    new_mtime = result.pop("nfo_mtime")
    body = result["title"]
    new_original = result["original_title"]
    result["needs_translate"] = _needs_translate(
        body, new_original, new_mtime, proper_terms=video.actresses,
    )
    result["can_translate"] = _can_manual_translate(
        body, new_original, new_mtime, proper_terms=video.actresses,
    )
    return result


@router.post("/video/title")
def write_video_title(req: TitleWritebackRequest):
    """燈箱翻譯／復原：NFO 標題與 DB 同步改寫，失敗時保護外部變更並嘗試復原。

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

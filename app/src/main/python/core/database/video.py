"""core.database.video — Video 資料模型與 VideoRepository（spec-87 子模組）。"""
import sqlite3
import json
from dataclasses import dataclass, field, asdict, fields
from functools import cached_property
from pathlib import Path
from typing import Iterator, NamedTuple, Optional, List, Sequence, Tuple
from datetime import datetime

from core.logger import get_logger

from . import connection, video_edits

logger = get_logger(__name__)

# get_mtime_index() 的哨兵值：sample_images 欄位壞掉（空字串／NULL／損毀 JSON／
# 非 list 合法 JSON）時的張數「未知」標記。負值刻意選擇，因為真實檔案系統掃描
# 算出來的張數恆為 >= 0，兩者永遠不相等，比對式會自然觸發重掃（見
# get_mtime_index() docstring，TASK-118b-T9 Opus 裁決④）。
_SAMPLE_COUNT_UNKNOWN = -1
_SQLITE_IN_CHUNK = 900

# A tag edit or another scan can commit after this scan read the row.
_SCAN_TAG_BASELINE_MATCHES = (
    "excluded.nfo_user_tags_mtime IS NOT NULL "
    "AND videos.id = :scan_row_id "
    "AND COALESCE(videos.nfo_user_tags_mtime, videos.nfo_mtime) IS :scan_tag_mtime"
)


class _CountRow(NamedTuple):
    path: str
    size_bytes: Optional[int]
    number: Optional[str]
    nfo_mtime: float
    duration: Optional[int]
    mtime: float
    cover_path: str


class MtimeIndexEntry(NamedTuple):
    """Incremental-scan snapshot for one DB row.

    The first three fields preserve the historical tuple contract.  The two
    additive fields let scanners refresh records whose cached metadata or
    cover reference became incomplete without rescanning the whole library.
    """

    mtime: float
    nfo_mtime: float
    sample_count: int
    cover_path: str
    metadata_complete: bool
    scan_signature: str = ""


def _decode_video_json(raw):
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            pass
    return []


@dataclass
class Video:
    """影片資料模型"""
    id: Optional[int] = None
    path: str = ""
    number: Optional[str] = None
    title: str = ""
    original_title: str = ""
    actresses: List[str] = field(default_factory=list)  # JSON
    maker: str = ""
    director: str = ""
    series: Optional[str] = None
    label: str = ""
    tags: List[str] = field(default_factory=list)  # JSON
    user_tags: List[str] = field(default_factory=list)  # JSON - 用戶自訂標籤
    sample_images: List[str] = field(default_factory=list)  # JSON
    duration: Optional[int] = None
    size_bytes: int = 0
    cover_path: str = ""
    output_dir: str = ''
    release_date: str = ""
    mtime: float = 0.0
    nfo_mtime: float = 0.0
    scrape_attempted_at: float = 0.0
    auto_focal: str = ''
    crop_mode: str = 'auto'
    focal_attempted_at: Optional[str] = None  # NULL=從未偵測過；非 NULL=偵測跑過（Codex PR#105 P2）
    user_rating: int = 0  # 精選標記（spec-123）；判準恆為 > 0，只由 set_user_rating()/
    # set_user_rating_bulk() 與 repath() 分支 3 的最高等級合併寫入（CD-123-1/3/4）
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    nfo_user_tags_mtime: Optional[float] = None
    cast_source: str = ""

    @classmethod
    def from_video_info(cls, info) -> 'Video':
        """從 gallery_scanner.VideoInfo 轉換"""
        # info.actor 是逗號分隔字串 → list
        actresses = [a.strip() for a in info.actor.split(',') if a.strip()] if info.actor else []
        # info.genre 是逗號分隔字串 → list
        tags = [g.strip() for g in info.genre.split(',') if g.strip()] if info.genre else []

        # 將 FileTime (Windows) 轉回 Unix timestamp
        # FileTime 是從 1601-01-01 開始的 100ns 單位
        # scanner 中: int(stat.st_mtime * 10000000 + 116444736000000000)
        # 反向轉換: (filetime - 116444736000000000) / 10000000
        mtime_unix = 0.0
        if info.mtime > 0:
            try:
                mtime_unix = (info.mtime - 116444736000000000) / 10000000.0
            except (ValueError, OverflowError):
                mtime_unix = 0.0

        return cls(
            path=info.path,
            number=info.num or None,
            title=info.title,
            original_title=info.originaltitle,
            actresses=actresses,
            cast_source=getattr(info, 'cast_source', '') if actresses else '',
            maker=info.maker,
            director=info.director or '',
            series=info.series or None,
            label=info.label or '',
            tags=tags,
            user_tags=info.user_tags or [],
            sample_images=info.sample_images or [],
            duration=info.duration,
            size_bytes=info.size,
            cover_path=info.img,
            release_date=info.date,
            mtime=mtime_unix,
            nfo_mtime=0.0,  # VideoInfo 沒有直接的 nfo_mtime
            nfo_user_tags_mtime=getattr(info, 'nfo_user_tags_mtime', None),
        )

    def to_dict(self) -> dict:
        """轉為字典（JSON 欄位序列化）"""
        data = asdict(self)
        # Only tag edits and scan imports can update the observed sidecar version.
        data.pop('nfo_user_tags_mtime')
        # 序列化 JSON 欄位
        data['actresses'] = json.dumps(self.actresses, ensure_ascii=False)
        data['tags'] = json.dumps(self.tags, ensure_ascii=False)
        data['user_tags'] = json.dumps(self.user_tags, ensure_ascii=False)
        data['sample_images'] = json.dumps(self.sample_images, ensure_ascii=False)
        # 序列化 datetime
        if self.created_at:
            data['created_at'] = self.created_at.isoformat()
        if self.updated_at:
            data['updated_at'] = self.updated_at.isoformat()
        return data

    def preserve_missing_metadata(self, existing: 'Video') -> None:
        """Keep richer DB metadata when a scanner result omitted fields.

        Generating the gallery reparses sidecar NFOs.  If an NFO is incomplete
        (or a recent write only reached the DB), an unconditional upsert used
        to blank titles, tags, actresses, and cover references.  Scanners call
        this after building the fresh row so non-empty values are never erased
        by a missing value from the same video's sidecars.
        """
        text_fields = (
            'number',
            'title',
            'original_title',
            'maker',
            'director',
            'series',
            'label',
            'cover_path',
            'release_date',
        )
        for field_name in text_fields:
            if not getattr(self, field_name) and getattr(existing, field_name):
                setattr(self, field_name, getattr(existing, field_name))

        for field_name in ('actresses', 'tags'):
            if not getattr(self, field_name) and getattr(existing, field_name):
                setattr(self, field_name, list(getattr(existing, field_name)))
                if field_name == 'actresses':
                    self.cast_source = existing.cast_source

        if self.duration is None and existing.duration is not None:
            self.duration = existing.duration

    def preserve_existing_metadata(self, existing: 'Video') -> None:
        """Trust the DB over an unchanged NFO after a cover-only rescan.

        A DB edit can succeed while the NFO write is unavailable (permission,
        malformed XML, or an older build).  When the NFO mtime is unchanged,
        reparsing that stale file must not replace richer/newer DB metadata
        with an old non-empty value.
        """
        for field_name in (
            'number',
            'title',
            'original_title',
            'maker',
            'director',
            'series',
            'label',
            'release_date',
        ):
            existing_value = getattr(existing, field_name)
            if existing_value:
                setattr(self, field_name, existing_value)

        for field_name in ('actresses', 'tags'):
            existing_value = list(getattr(existing, field_name))
            if existing_value:
                setattr(self, field_name, existing_value)
                if field_name == 'actresses':
                    self.cast_source = existing.cast_source

        if existing.duration is not None:
            self.duration = existing.duration

        # The scan upsert handles personal tags against the live tag baseline.
        # A fresh sidecar discovery must win over a stale DB reference.
        if not self.cover_path and existing.cover_path:
            self.cover_path = existing.cover_path

    @classmethod
    def from_row(cls, row: tuple, columns: Sequence[str]) -> 'Video':
        """從資料庫 row 建立"""
        data = dict(zip(columns, row, strict=True))

        # 反序列化 JSON 欄位
        for key in ('actresses', 'tags', 'user_tags', 'sample_images'):
            data[key] = _decode_video_json(data.get(key))

        # 反序列化 datetime
        if 'created_at' in data and data['created_at']:
            if isinstance(data['created_at'], str):
                data['created_at'] = datetime.fromisoformat(data['created_at'])

        if 'updated_at' in data and data['updated_at']:
            if isinstance(data['updated_at'], str):
                data['updated_at'] = datetime.fromisoformat(data['updated_at'])

        # DB-only migration columns (focal_model, ai tags, plot flags, etc.)
        # must not be forwarded to the dataclass constructor.
        cast_edited = data.get("cast_original") is not None
        allowed = _VIDEO_FIELD_NAMES if cls is Video else {f.name for f in fields(cls)}
        data = {key: value for key, value in data.items() if key in allowed}
        video = cls(**data)
        # Manual cast edits include deliberately empty lists. Never expose the
        # saved original cast as a dataclass field or write it through upsert.
        if cast_edited:
            video._cast_edited = True
        return video


_VIDEO_FIELD_NAMES = frozenset(f.name for f in fields(Video))


# preserve-on-conflict 欄位集合（CD-98a-6）：比照 path — 首次 INSERT 帶 dataclass 預設值，
# 衝突/repath 走下方 4 個 builder 時不無條件覆蓋。focal 只由專用 update_auto_focal/
# update_manual_focal/reset_focal_to_auto mutator 改寫（update_crop_mode 已於 99a-T7
# retire，production 已無獨立呼叫端）；掃描/重刮的 builder 一律不直接寫入 dataclass 預設值。
#
# 三欄位行為不對稱（Codex PR#105 P2b 修正）：
# - crop_mode：純使用者裁切模式偏好，與封面無關，無條件保留 DB 既有值。
# - auto_focal / focal_attempted_at：是「針對某張封面」算出的結果，若 incoming（本次
#   掃描）cover_path 與 DB 既有 cover_path 相同（metadata-only 衝突）→ 保留既有值；
#   若 cover_path 不同（用戶換封面 / NFO・sidecar 選了不同封面）→ 重置為未偵測
#   （auto_focal='' + focal_attempted_at=NULL），否則舊封面的 stale 焦點結果會讓新
#   封面永遠不被 get_empty_focal_candidates 重新排入偵測，除非手動 force-detect。
_KEEP_CAST = ("actresses = CASE WHEN videos.cast_original IS NOT NULL "
              "THEN videos.actresses ELSE excluded.actresses END")
# A scan of unchanged names should retain the first known source, including
# when OpenAver wrote the NFO. A manual edit keeps the original for undo.
_KEEP_CAST_SOURCE = (
    "cast_source = CASE WHEN videos.cast_original IS NOT NULL "
    "OR (videos.actresses IS excluded.actresses AND COALESCE(videos.cast_source, '') <> '') "
    "THEN videos.cast_source ELSE excluded.cast_source END"
)
_FOCAL_PRESERVE = frozenset({'auto_focal', 'crop_mode', 'focal_attempted_at'})

# ON CONFLICT DO UPDATE 用的條件式 CASE 片段（cover_path 相同才保留舊值，否則重置）。
# videos.<col> 在 upsert 語境中指衝突前既有的 row 值；excluded.<col> 指本次 INSERT 的
# incoming 值——鏡射既有 user_tags/output_dir CASE-WHEN 寫法（見下方 3 個 builder）。
_FOCAL_AUTO_FOCAL_CASE_SQL = (
    "auto_focal = CASE WHEN excluded.cover_path = videos.cover_path "
    "THEN videos.auto_focal ELSE '' END"
)
_FOCAL_ATTEMPTED_AT_CASE_SQL = (
    "focal_attempted_at = CASE WHEN excluded.cover_path = videos.cover_path "
    "THEN videos.focal_attempted_at ELSE NULL END"
)
# crop_mode 版（99a-T1b CD-10）：同封面一律保留（manual/auto/default 皆不動）；
# 換封面時 manual 座標已對新內容失效 → 降回 'auto'（讓 empty-focal gate 能重掃）；
# auto/legacy default 換封面不受影響（只有 auto_focal/focal_attempted_at 被清）。
_FOCAL_CROP_MODE_CASE_SQL = (
    "crop_mode = CASE WHEN excluded.cover_path = videos.cover_path THEN videos.crop_mode "
    "WHEN videos.crop_mode = 'manual' THEN 'auto' ELSE videos.crop_mode END"
)


@dataclass
class _ShowcaseRow:
    """A row from the SQLite snapshot used throughout a browse request.

    Keep JSON in its stored form until a filter, sort or visible card needs it.
    A later page can then reuse that value without a second database read.
    """
    path: str
    number: Optional[str]
    title: Optional[str]
    original_title: Optional[str]
    actresses_json: Optional[str]
    maker: Optional[str]
    director: Optional[str]
    series: Optional[str]
    label: Optional[str]
    tags_json: Optional[str]
    sample_images_json: Optional[str]
    user_tags_json: Optional[str]
    duration: Optional[int]
    size_bytes: Optional[int]
    cover_path: Optional[str]
    release_date: Optional[str]
    mtime: Optional[float]
    nfo_mtime: Optional[float]
    auto_focal: Optional[str]
    crop_mode: Optional[str]
    user_rating: Optional[int]
    id: Optional[int] = None
    created_at: Optional[str] = None

    @cached_property
    def actresses(self):
        return _decode_video_json(self.actresses_json)

    @cached_property
    def tags(self):
        return _decode_video_json(self.tags_json)

    @cached_property
    def sample_images(self):
        return _decode_video_json(self.sample_images_json)

    @cached_property
    def user_tags(self):
        return _decode_video_json(self.user_tags_json)


_SHOWCASE_COLUMNS = tuple(f.name.removesuffix('_json') for f in fields(_ShowcaseRow))

# Insights snapshot only needs these fields for grouping and chart aggregation.
_INSIGHTS_COLUMNS = (
    'path',
    'number',
    'release_date',
    'duration',
    'actresses',
    'maker',
    'director',
    'series',
    'tags',
)


def _showcase_upper(value: Optional[str]) -> Optional[str]:
    """Match Dart's one-code-point uppercase mapping for video numbers."""
    if value is None:
        return None
    upper = value.upper()
    if len(upper) == len(value):
        return upper
    result = []
    for char in value:
        simple = char.upper()
        if len(simple) > 1:
            # Greek letters with ypogegrammeni have a single titlecase form.
            simple = char.title()
        result.append(simple if len(simple) == 1 else char)
    return ''.join(result)


def _escape_like_prefix(value: str) -> str:
    """Escape SQLite LIKE wildcards before appending a trailing '%'."""
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


# Keep the original on-disk favorite value (1) as gold. Lower positive
# numbers are stronger. Zero is always outside the range, including "≤".
FAVORITE_TIERS = {"none": 0, "gold": 1, "silver": 2, "bronze": 3}


def strongest_rating(values):
    return min((v for v in values if v and v > 0), default=0)


def matches_rating(value, tier, op="eq"):
    if not tier:
        return True
    if not value:
        return False
    target = FAVORITE_TIERS[tier]
    if op == "gte":
        return value <= target
    if op == "lte":
        return value >= target
    return value == target


class VideoRepository:
    """影片資料存取層"""

    def __init__(self, db_path: Path = None):
        self.db_path = db_path or connection.get_db_path()
        self._columns_cache: Optional[List[str]] = None

    def _get_connection(self) -> sqlite3.Connection:
        """取得資料庫連線"""
        return connection.get_connection(self.db_path)

    def _get_columns(self, conn: Optional[sqlite3.Connection] = None) -> List[str]:
        """取得欄位名稱列表；caller 已有連線時直接重用，避免多開一條。"""
        if self._columns_cache is None:
            owns_connection = conn is None
            if conn is None:
                conn = self._get_connection()
            try:
                cursor = conn.cursor()
                cursor.execute("PRAGMA table_info(videos)")
                self._columns_cache = [row[1] for row in cursor.fetchall()]
            finally:
                if owns_connection:
                    conn.close()
        return self._columns_cache

    def upsert(self, video: Video) -> int:
        """新增或更新影片（根據 path 判斷）

        Returns:
            int: 影片 id
        """
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            video_dict = video.to_dict()
            # 移除自動欄位
            video_dict.pop('id', None)
            video_dict.pop('created_at', None)
            video_dict.pop('updated_at', None)
            video_dict.pop('user_rating', None)  # CD-123-3：只由 set_user_rating() 寫入，排除在動態欄位外

            columns = list(video_dict.keys())
            placeholders = ', '.join(['?'] * len(columns))
            update_parts = []
            for col in columns:
                if col == 'path':
                    continue
                elif col == 'actresses':
                    update_parts.append(_KEEP_CAST)
                elif col == 'cast_source':
                    update_parts.append(_KEEP_CAST_SOURCE)
                elif col in _FOCAL_PRESERVE:
                    if col == 'crop_mode':
                        # 同封面保留；換封面時 manual 座標已失效 → 降回 auto（CD-10/99a-T1b）
                        update_parts.append(_FOCAL_CROP_MODE_CASE_SQL)
                    elif col == 'auto_focal':
                        # cover_path 相同 → 保留；換封面 → 重置為未偵測（Codex PR#105 P2b）
                        update_parts.append(_FOCAL_AUTO_FOCAL_CASE_SQL)
                    elif col == 'focal_attempted_at':
                        update_parts.append(_FOCAL_ATTEMPTED_AT_CASE_SQL)
                elif col == 'user_tags':
                    # user_tags = '[]' 時視同「不更新」，保留 DB 現有值
                    update_parts.append(
                        "user_tags = CASE WHEN excluded.user_tags = '[]' THEN videos.user_tags ELSE excluded.user_tags END"
                    )
                elif col == 'output_dir':
                    # output_dir = '' 時視同「不更新」，保留 DB 現有值（TASK-89a-T1）
                    update_parts.append(
                        "output_dir = CASE WHEN excluded.output_dir = '' THEN videos.output_dir ELSE excluded.output_dir END"
                    )
                elif col == 'scrape_attempted_at':
                    # scrape_attempted_at = 0 時視同「不更新」，保留 DB 現有值（P2 修正，須與 output_dir 對稱）
                    update_parts.append(
                        "scrape_attempted_at = CASE WHEN excluded.scrape_attempted_at = 0 THEN videos.scrape_attempted_at ELSE excluded.scrape_attempted_at END"
                    )
                else:
                    update_parts.append(f"{col} = excluded.{col}")
            update_clause = ', '.join(update_parts)

            sql = f"""
                INSERT INTO videos ({', '.join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(path) DO UPDATE SET
                    {update_clause},
                    updated_at = CURRENT_TIMESTAMP
            """

            cursor.execute("BEGIN IMMEDIATE")
            inserting = not cursor.execute("SELECT 1 FROM videos WHERE path = ?", (video.path,)).fetchone()
            cursor.execute(sql, list(video_dict.values()))
            if inserting:
                restore = video_edits.reclaim(cursor, video)
                if restore:
                    self._restore_work_edits(cursor, video, restore)
            conn.commit()

            # invalidate ranker cache（寫成功才 invalidate；commit 失敗跳過）
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            # 取得 id
            cursor.execute("SELECT id FROM videos WHERE path = ?", (video.path,))
            row = cursor.fetchone()
            return row[0] if row else 0
        finally:
            conn.close()

    def refresh_download(self, video: Video, *, supplied_title=False) -> bool:
        """Reconcile a reused path only when its previous owner can be identified."""
        from core.scrapers.utils import normalize_number_impl

        conn = self._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM videos WHERE path = ?", (video.path,)).fetchone()
            if row is None:
                return False
            old = Video.from_row(row, self._get_columns(conn))
            previous = normalize_number_impl(old.number or "")
            current = normalize_number_impl(video.number or "")
            if previous and current and previous != current:
                return False
            if old.size_bytes == video.size_bytes and abs((old.mtime or 0) - video.mtime) < 0.00001:
                # A retry after a lost acknowledgement must not redo metadata edits.
                return True
            if not previous or not current:
                return False

            # Do not run a general upsert here. In particular, preserve personal
            # tags, rating, cover crop, cast edits and a translated or edited title.
            data = video.to_dict()
            fields = ["size_bytes", "mtime"]
            if (supplied_title or not old.title) and not (old.original_title or old.nfo_mtime):
                fields.extend(("title", "original_title"))
            if not getattr(old, "_cast_edited", False) and video.actresses:
                fields.extend(("actresses", "cast_source"))
            for key in ("maker", "director", "series", "label", "duration",
                        "release_date", "cover_path", "sample_images", "tags"):
                if getattr(video, key) and not getattr(old, key):
                    fields.append(key)
            assignments = ", ".join(f"{key} = ?" for key in fields)
            updated = conn.execute(
                f"UPDATE videos SET {assignments}, updated_at=CURRENT_TIMESTAMP WHERE id = ?",
                [data[key] for key in fields] + [old.id],
            )
            if updated.rowcount != 1:
                return False
            conn.commit()
        finally:
            conn.close()
        try:
            from core.similar.ranker_cache import SimilarRankerCache
            SimilarRankerCache.invalidate()
        except Exception:
            logger.exception("SimilarRankerCache invalidate failed (non-fatal)")
        return True

    def insert_if_ignore(self, video: Video) -> bool:
        """新增影片，path 已存在時不覆蓋任何既有欄位（TASK-89b-T1）。

        鏡射 upsert() 的動態欄位建構，但改用 ON CONFLICT(path) DO NOTHING——
        不建 update_parts / DO UPDATE 分支。實際插入新 row 時（rowcount>0）比照
        upsert() 呼叫 SimilarRankerCache.invalidate()：placeholder row 目前雖不含
        排序特徵欄位、不影響 IDF/相似訊號，但保持「每次 INSERT INTO videos 都 invalidate」
        的 spec-57b 完整性不變式（避免日後 placeholder 補欄位時漏 invalidate 成隱性 stale）。

        Returns:
            bool: True 表示實際插入新 row；False 表示 path 已存在、未動任何欄位。
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            video_dict = video.to_dict()
            video_dict.pop('id', None)
            video_dict.pop('created_at', None)
            video_dict.pop('updated_at', None)

            columns = list(video_dict.keys())
            placeholders = ', '.join(['?'] * len(columns))

            sql = f"""
                INSERT INTO videos ({', '.join(columns)})
                VALUES ({placeholders})
                ON CONFLICT(path) DO NOTHING
            """

            cursor.execute(sql, list(video_dict.values()))
            inserted = cursor.rowcount > 0
            if inserted:
                restore = video_edits.reclaim(cursor, video)
                if restore:
                    self._restore_work_edits(cursor, video, restore)
            conn.commit()

            if inserted:
                # invalidate ranker cache（實際插入才 invalidate；DO NOTHING 命中則跳過）
                try:
                    from core.similar.ranker_cache import SimilarRankerCache
                    SimilarRankerCache.invalidate()
                except Exception:
                    logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            return inserted
        finally:
            conn.close()

    # ── B1 helper ─────────────────────────────────────────────────────────────

    @staticmethod
    def _union_tags(a: list, b: list) -> list:
        """去重保序的 tag 聯集。b 為空時回傳 a。"""
        if not b:
            return list(a)
        seen = list(a)
        for t in b:
            if t not in seen:
                seen.append(t)
        return seen

    def repath(self, old_uri: str | None, new_uri: str, video: Video) -> None:  # noqa: C901 — docstring 已明列四個互斥分支（self-no-op／正常 UPDATE／碰撞 delete-merge／old-not-in-DB），拆分會打散同一顆 SQL 語意單元到多個函式，可讀性不會變好
        """將 DB 中 old_uri 那筆重新對應到 new_uri，保留 id / created_at。

        四分支：
        1. self-no-op : old_uri is None 或 old_uri == new_uri → upsert(video)
        2. 正常 UPDATE : old 在 DB、new 不在 → UPDATE SET path=new_uri + metadata
        3. 碰撞 delete-merge : new 已有一筆 → DELETE old + INSERT...ON CONFLICT
        4. old-not-in-DB : 兩者皆不在 → upsert(video)

        Connection pattern 鏡射 update_user_tags（database.py:840-860），
        禁用 context manager（gotchas-backend）。
        """
        # ── 分支 1：self-no-op ─────────────────────────────────────────────
        if old_uri is None or old_uri == new_uri:
            self.upsert(video)
            return

        # 讀取 old / new 既有列並共用同一連線完成更新（消除單次 repath 開關 3~4 次連線）
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE")
            db_columns = self._get_columns(conn)
            cursor.execute(
                "SELECT * FROM videos WHERE path IN (?, ?)",
                (old_uri, new_uri),
            )
            by_path = {
                parsed.path: parsed
                for row in cursor.fetchall()
                for parsed in (Video.from_row(row, db_columns),)
            }
            old_row = by_path.get(old_uri)
            new_row = by_path.get(new_uri)
            old_exists = old_row is not None
            new_exists = new_row is not None

            # ── 分支 4：old-not-in-DB ─────────────────────────────────────────
            if not old_exists and not new_exists:
                conn.rollback()
                conn.close()
                conn = None
                self.upsert(video)
                return

            # ── 分支 2：正常 UPDATE（old 在 DB、new 不在 DB）────────────────────
            if old_exists and not new_exists:
                merged_tags = self._union_tags(
                    old_row.user_tags if old_row else [],
                    video.user_tags,
                )

                # 動態建 SET 子句（鏡射 upsert 的 column list 邏輯）
                video_dict = video.to_dict()
                video_dict.pop('id', None)
                video_dict.pop('created_at', None)
                video_dict.pop('updated_at', None)
                video_dict.pop('path', None)   # path 會另外指定
                video_dict.pop('user_rating', None)  # CD-123-3：只由 set_user_rating() 寫入，排除在動態欄位外

                cover_unchanged = old_row is not None and video.cover_path == old_row.cover_path

                set_parts = []
                set_values = []
                for col, val in video_dict.items():
                    if col == 'user_tags':
                        continue  # handled separately
                    elif col == 'actresses':
                        set_parts.append('actresses = CASE WHEN cast_original IS NULL THEN ? ELSE actresses END')
                        set_values.append(val)
                        continue
                    elif col == 'cast_source':
                        set_parts.append(
                            "cast_source = CASE WHEN cast_original IS NOT NULL "
                            "OR (actresses IS ? AND COALESCE(cast_source, '') <> '') "
                            "THEN cast_source ELSE ? END")
                        set_values.extend([video_dict['actresses'], val])
                        continue
                    elif col == 'crop_mode':
                        if cover_unchanged:
                            continue  # 裁切模式偏好與封面無關，同封面一律保留 DB 既有值（CD-98a-6）
                        if old_row and old_row.crop_mode == 'manual':
                            # 換封面：manual 座標對新內容已失效 → 降回 auto（CD-10/99a-T1b）
                            set_parts.append("crop_mode = ?")
                            set_values.append('auto')
                        continue  # 防 fall-through 到底部通用 append 重複 SET（Codex PR#105 P2c 教訓）
                    elif col == 'auto_focal':
                        if cover_unchanged:
                            continue  # 保留 DB 既有值
                        set_parts.append("auto_focal = ?")
                        set_values.append('')
                        continue
                    elif col == 'focal_attempted_at':
                        if cover_unchanged:
                            continue  # 保留 DB 既有值
                        set_parts.append("focal_attempted_at = ?")
                        set_values.append(None)
                        continue
                    elif col == 'output_dir' and not val:
                        continue
                    elif col == 'scrape_attempted_at' and not val:
                        continue
                    set_parts.append(f"{col} = ?")
                    set_values.append(val)

                # user_tags（Python-side union，JSON 序列化）
                set_parts.append("user_tags = ?")
                set_values.append(json.dumps(merged_tags, ensure_ascii=False))

                # path + updated_at
                set_parts.append("path = ?")
                set_values.append(new_uri)
                set_parts.append("updated_at = CURRENT_TIMESTAMP")

                sql = f"UPDATE videos SET {', '.join(set_parts)} WHERE path = ?"
                set_values.append(old_uri)

                cursor.execute(sql, set_values)
                conn.commit()
                rowcount = cursor.rowcount
                conn.close()
                conn = None

                if rowcount == 0:
                    self.upsert(video)
                    return

                try:
                    from core.similar.ranker_cache import SimilarRankerCache
                    SimilarRankerCache.invalidate()
                except Exception:
                    logger.exception("SimilarRankerCache invalidate failed (non-fatal)")
                return

            # ── 分支 3：碰撞 delete-merge（new 已有一筆）──────────────────────────
            tags_a = old_row.user_tags if old_row else []
            tags_b = new_row.user_tags if new_row else []
            tags_c = video.user_tags
            merged_tags = self._union_tags(self._union_tags(tags_a, tags_b), tags_c)

            old_ca = old_row.created_at if old_row else None
            new_ca = new_row.created_at if new_row else None
            if old_ca and new_ca:
                earliest_ca = min(str(old_ca), str(new_ca))
            elif old_ca:
                earliest_ca = str(old_ca)
            elif new_ca:
                earliest_ca = str(new_ca)
            else:
                earliest_ca = None

            old_ur = old_row.user_rating if old_row else 0
            new_ur = new_row.user_rating if new_row else 0
            merged_rating = strongest_rating((old_ur, new_ur))
            merged_output_dir = (
                video.output_dir
                or (new_row.output_dir if new_row and new_row.output_dir else '')
                or (old_row.output_dir if old_row and old_row.output_dir else '')
            )
            if new_row is not None and video.cover_path == new_row.cover_path:
                merged_auto_focal = new_row.auto_focal or ''
                merged_crop_mode = new_row.crop_mode or 'auto'
                merged_focal_attempted_at = new_row.focal_attempted_at
            elif old_row is not None and video.cover_path == old_row.cover_path:
                merged_auto_focal = old_row.auto_focal or ''
                merged_crop_mode = old_row.crop_mode or 'auto'
                merged_focal_attempted_at = old_row.focal_attempted_at
            else:
                merged_auto_focal = ''
                if new_row is not None and new_row.crop_mode == 'manual':
                    merged_crop_mode = 'auto'
                elif new_row is not None and new_row.crop_mode:
                    merged_crop_mode = new_row.crop_mode
                else:
                    merged_crop_mode = video.crop_mode or 'auto'
                merged_focal_attempted_at = None

            video_dict = video.to_dict()
            video_dict.pop('id', None)
            video_dict.pop('created_at', None)
            video_dict.pop('updated_at', None)

            columns = list(video_dict.keys())
            values = list(video_dict.values())

            for i, col in enumerate(columns):
                if col == 'path':
                    values[i] = new_uri
                elif col == 'user_tags':
                    values[i] = json.dumps(merged_tags, ensure_ascii=False)
                elif col == 'user_rating':
                    values[i] = merged_rating
                elif col == 'output_dir':
                    values[i] = merged_output_dir
                elif col == 'auto_focal':
                    values[i] = merged_auto_focal
                elif col == 'crop_mode':
                    values[i] = merged_crop_mode
                elif col == 'focal_attempted_at':
                    values[i] = merged_focal_attempted_at

            if earliest_ca:
                columns.append('created_at')
                values.append(earliest_ca)

            placeholders = ', '.join(['?'] * len(columns))

            update_parts = []
            for col in columns:
                if col == 'path':
                    continue
                elif col == 'actresses':
                    update_parts.append(_KEEP_CAST)
                elif col == 'cast_source':
                    update_parts.append(_KEEP_CAST_SOURCE)
                elif col in _FOCAL_PRESERVE:
                    update_parts.append(f"{col} = excluded.{col}")
                elif col == 'created_at':
                    update_parts.append("created_at = excluded.created_at")
                elif col == 'user_rating':
                    update_parts.append("user_rating = excluded.user_rating")
                elif col == 'user_tags':
                    update_parts.append(
                        "user_tags = CASE WHEN excluded.user_tags = '[]' "
                        "THEN videos.user_tags ELSE excluded.user_tags END"
                    )
                elif col == 'output_dir':
                    update_parts.append("output_dir = excluded.output_dir")
                elif col == 'scrape_attempted_at':
                    update_parts.append(
                        "scrape_attempted_at = CASE WHEN excluded.scrape_attempted_at = 0 "
                        "THEN videos.scrape_attempted_at ELSE excluded.scrape_attempted_at END"
                    )
                else:
                    update_parts.append(f"{col} = excluded.{col}")
            update_parts.append("updated_at = CURRENT_TIMESTAMP")
            update_clause = ', '.join(update_parts)

            insert_sql = (
                f"INSERT INTO videos ({', '.join(columns)}) VALUES ({placeholders})\n"
                f"ON CONFLICT(path) DO UPDATE SET {update_clause}"
            )

            if old_exists:
                cursor.execute("DELETE FROM videos WHERE path = ?", (old_uri,))
            cursor.execute(insert_sql, values)
            conn.commit()
        except Exception:
            if conn is not None and conn.in_transaction:
                conn.rollback()
            raise
        finally:
            if conn is not None:
                conn.close()

        # ranker invalidate
        try:
            from core.similar.ranker_cache import SimilarRankerCache
            SimilarRankerCache.invalidate()
        except Exception:
            logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

    def repath_path_only(self, old_uri: str, new_uri: str) -> bool:
        """scan-fail 保卡專用：只更新 path，不觸碰其他欄位。

        Contract:
        - old_uri 空或 old_uri == new_uri → return False（no-op）
        - new_uri 已有 row → 不 UPDATE（避免 UNIQUE 碰撞）→ return False
        - 否則 UPDATE path + updated_at WHERE path=old_uri；commit；
          invalidate ranker cache（non-fatal）；rowcount > 0 → True else False
        """
        if not old_uri or old_uri == new_uri:
            return False

        # 碰撞預檢：new_uri 已有 row → 放棄（讓 prune 自癒）
        if self.get_by_path(new_uri) is not None:
            return False

        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET path = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (new_uri, old_uri),
            )
            conn.commit()
            rowcount = cursor.rowcount  # 讀在 close() 之前
        finally:
            conn.close()

        try:
            from core.similar.ranker_cache import SimilarRankerCache
            SimilarRankerCache.invalidate()
        except Exception:
            logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

        return rowcount > 0

    def apply_rename_batch(self, updates: List[dict]) -> bool:
        """Apply rename path/cover/sample updates in one transaction.

        Rename execution can contain thousands of videos. Calling
        ``repath_path_only()`` and the metadata mutators once per row would
        open and commit a separate SQLite connection for every field. This
        method keeps the same per-row checks but commits the whole rename
        operation once. A failed check rolls the transaction back and returns
        ``False`` so the caller can roll back the filesystem changes.
        """
        if not updates:
            return True

        normalized: list[dict] = []
        old_paths: set[str] = set()
        new_paths: set[str] = set()
        for update in updates:
            old_uri = str(update.get("db_old_uri") or "")
            new_uri = str(update.get("db_new_uri") or "")
            if old_uri != new_uri:
                if not old_uri or not new_uri:
                    return False
                if old_uri in old_paths or new_uri in new_paths:
                    return False
                old_paths.add(old_uri)
                new_paths.add(new_uri)
            normalized.append(update)

        conn = self._get_connection()
        cursor = conn.cursor()
        path_changed = False
        try:
            cursor.execute("BEGIN IMMEDIATE")
            existing: set[str] = set()
            paths = list(old_paths | new_paths)
            for start in range(0, len(paths), 900):
                chunk = paths[start:start + 900]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"SELECT path FROM videos WHERE path IN ({placeholders})",
                    chunk,
                )
                existing.update(row[0] for row in cursor.fetchall())

            for update in normalized:
                old_uri = str(update.get("db_old_uri") or "")
                new_uri = str(update.get("db_new_uri") or "")
                if old_uri == new_uri:
                    continue
                if old_uri not in existing or new_uri in existing:
                    conn.rollback()
                    return False

            for update in normalized:
                old_uri = str(update.get("db_old_uri") or "")
                new_uri = str(update.get("db_new_uri") or "")
                if old_uri == new_uri:
                    continue
                cursor.execute(
                    "UPDATE videos SET path = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE path = ?",
                    (new_uri, old_uri),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    return False
                path_changed = True

            for update in normalized:
                # Only replace file-derived values for a reviewed manual edit.
                if update.get("filename_title"):
                    cursor.execute(
                        "UPDATE videos SET title=? WHERE path=? AND title=? AND COALESCE(original_title,'')=''",
                        (update["filename_title"], update["db_new_uri"], update.get("title_old")),
                    )
                if update.get("filename_number"):
                    cursor.execute("UPDATE videos SET number=? WHERE path=? AND COALESCE(number,'')=''",
                                   (update["filename_number"], update["db_new_uri"]))
                if not update.get("title_update"):
                    continue
                new_uri = str(update.get("db_new_uri") or "")
                old_title = str(update.get("title_old") or "")
                old_original_title = str(
                    update.get("original_title_old") or ""
                )
                new_title = str(update.get("title_new") or "")
                new_original_title = str(
                    update.get("original_title_new") or ""
                )
                if update.get("nfo_mtime_update"):
                    cursor.execute(
                        "UPDATE videos SET title = ?, original_title = ?, "
                        "nfo_mtime = ?, updated_at = CURRENT_TIMESTAMP "
                        "WHERE path = ? "
                        "AND COALESCE(title, '') = ? "
                        "AND COALESCE(original_title, '') = ?",
                        (
                            new_title,
                            new_original_title,
                            float(update.get("nfo_mtime_new") or 0),
                            new_uri,
                            old_title,
                            old_original_title,
                        ),
                    )
                else:
                    cursor.execute(
                        "UPDATE videos SET title = ?, original_title = ?, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE path = ? "
                        "AND COALESCE(title, '') = ? "
                        "AND COALESCE(original_title, '') = ?",
                        (
                            new_title,
                            new_original_title,
                            new_uri,
                            old_title,
                            old_original_title,
                        ),
                    )
                if cursor.rowcount != 1:
                    conn.rollback()
                    return False

            for update in normalized:
                new_uri = str(update.get("db_new_uri") or "")
                old_cover = str(update.get("cover_path_old") or "")
                new_cover = str(update.get("cover_path_new") or "")
                update_cover = update.get(
                    "cover_update",
                    old_cover != new_cover,
                )
                if not update_cover:
                    continue
                cursor.execute(
                    "UPDATE videos SET cover_path = ?, "
                    "updated_at = CURRENT_TIMESTAMP "
                    "WHERE path = ? AND COALESCE(cover_path, '') = ?",
                    (new_cover, new_uri, old_cover),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    return False

            for update in normalized:
                new_uri = str(update.get("db_new_uri") or "")
                old_samples = list(update.get("sample_images_old") or [])
                new_samples = list(update.get("sample_images_new") or [])
                update_samples = update.get(
                    "samples_update",
                    old_samples != new_samples,
                )
                if not update_samples:
                    continue
                cursor.execute(
                    "UPDATE videos SET sample_images = ?, "
                    "updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                    (
                        json.dumps(new_samples, ensure_ascii=False),
                        new_uri,
                    ),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    return False

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        if path_changed:
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

        return True

    @staticmethod
    def _separate_replaced_work(cursor, previous: Video, new_number: str):
        """Keep prior personal edits off a verified replacement in the same path.

        Read the latest edits under the same write lock as the insert. Only a
        return to the same catalogue number can reclaim them. A failed insert
        rolls back the delete, the edits and the embedding together.
        """
        from core.scrapers.utils import normalize_number_impl

        if not cursor.connection.in_transaction:
            cursor.execute("BEGIN IMMEDIATE")
        row = cursor.execute("""
            SELECT v.user_rating, v.user_tags, v.cast_original, v.actresses, v.cast_source,
                   v.crop_mode, v.auto_focal, v.cover_path, s.prior_edits
              FROM videos v LEFT JOIN video_scan_state s ON s.video_id = v.id
             WHERE v.id = ? AND v.path = ? AND v.number = ? AND v.mtime IS ?
        """, (previous.id, previous.path, previous.number, previous.mtime)).fetchone()
        if not row:
            raise ValueError("Video changed during scan. Scan again.")
        rating, tags, original, cast, source, mode, focal, cover, raw = row
        prior = json.loads(raw) if raw else {}
        key = normalize_number_impl(previous.number).replace("_", "-")
        saved = prior.pop(normalize_number_impl(new_number).replace("_", "-"), None)
        if rating or tags not in (None, "", "[]") or original is not None or mode != "auto":
            prior[key] = {
                "rating": rating, "tags": tags, "original": original,
                "actors": cast if original is not None else None, "source": source,
                "mode": mode, "focal": focal if mode == "manual" else None,
                "cover": cover if mode == "manual" else None,
            }
        cursor.execute("DELETE FROM video_embeddings WHERE video_id = ?", (previous.id,))
        cursor.execute("DELETE FROM videos WHERE id = ?", (previous.id,))
        return json.dumps(prior, ensure_ascii=False) if prior else None, saved

    @staticmethod
    def _restore_work_edits(cursor, video, saved):
        tags = list(dict.fromkeys((*_decode_video_json(saved["tags"]), *video.user_tags)))
        cursor.execute("""
            UPDATE videos SET user_rating = ?, user_tags = ?, cast_original = ?,
                actresses = CASE WHEN ? IS NULL THEN actresses ELSE ? END,
                cast_source = CASE WHEN ? IS NULL THEN cast_source ELSE ? END
            WHERE path = ?
        """, (saved["rating"], json.dumps(tags, ensure_ascii=False), saved["original"],
              saved["original"], saved["actors"], saved["original"], saved["source"], video.path))
        if saved["mode"] == "manual" and saved["cover"] == video.cover_path:
            cursor.execute("UPDATE videos SET crop_mode = 'manual', auto_focal = ? WHERE path = ?",
                           (saved["focal"], video.path))

    def upsert_batch(
        self, videos: List[Video], *, scan_rows: Optional[dict[str, Video]] = None,
    ) -> tuple:
        """批次新增或更新

        For a filesystem scan, scan_rows holds the DB rows read before parsing
        the NFOs. Compare that baseline at write time so scans preserve newer
        tag edits even when importing other metadata from the same NFO.

        Returns:
            Tuple[int, int]: (inserted, updated)
        """
        if not videos:
            return (0, 0)

        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("BEGIN IMMEDIATE")
            has_archive = cursor.execute("SELECT 1 FROM video_edit_archive LIMIT 1").fetchone()
            # 先取得現有 path 列表（分塊避免超過 SQLite 變數上限）
            paths = [v.path for v in videos]
            existing_paths: set[str] = set()
            for start in range(0, len(paths), _SQLITE_IN_CHUNK):
                chunk = paths[start:start + _SQLITE_IN_CHUNK]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"SELECT path FROM videos WHERE path IN ({placeholders})",
                    chunk,
                )
                existing_paths.update(row[0] for row in cursor.fetchall())

            inserted = 0
            updated = 0

            for video in videos:
                video_dict = video.to_dict()
                video_dict.pop('id', None)
                video_dict.pop('created_at', None)
                video_dict.pop('updated_at', None)
                video_dict.pop('user_rating', None)  # CD-123-3：只由 set_user_rating() 寫入，排除在動態欄位外

                if scan_rows is not None:
                    video_dict['nfo_user_tags_mtime'] = video.nfo_user_tags_mtime

                columns = list(video_dict.keys())
                placeholders_sql = ', '.join(f':{col}' for col in columns)
                update_parts = []
                for col in columns:
                    if col == 'path':
                        continue
                    elif col == 'actresses':
                        update_parts.append(_KEEP_CAST)
                    elif col == 'cast_source':
                        update_parts.append(_KEEP_CAST_SOURCE)
                    elif col in _FOCAL_PRESERVE:
                        if col == 'crop_mode':
                            # 同封面保留；換封面時 manual 座標已失效 → 降回 auto（CD-10/99a-T1b）
                            update_parts.append(_FOCAL_CROP_MODE_CASE_SQL)
                        elif col == 'auto_focal':
                            # cover_path 相同 → 保留；換封面 → 重置為未偵測（Codex PR#105 P2b）
                            update_parts.append(_FOCAL_AUTO_FOCAL_CASE_SQL)
                        elif col == 'focal_attempted_at':
                            update_parts.append(_FOCAL_ATTEMPTED_AT_CASE_SQL)
                    elif col == 'user_tags':
                        if scan_rows is None:
                            update_parts.append(
                                "user_tags = CASE WHEN excluded.user_tags = '[]' "
                                "THEN videos.user_tags ELSE excluded.user_tags END"
                            )
                        else:
                            update_parts.append(
                                f"user_tags = CASE WHEN {_SCAN_TAG_BASELINE_MATCHES} "
                                "AND excluded.nfo_user_tags_mtime IS NOT :scan_tag_mtime "
                                "AND excluded.nfo_user_tags_mtime IS NOT videos.nfo_mtime "
                                "AND excluded.user_tags <> '[]' "
                                "THEN excluded.user_tags ELSE videos.user_tags END"
                            )
                    elif col == 'nfo_user_tags_mtime':
                        update_parts.append(
                            f"nfo_user_tags_mtime = CASE WHEN {_SCAN_TAG_BASELINE_MATCHES} "
                            "THEN excluded.nfo_user_tags_mtime ELSE videos.nfo_user_tags_mtime END"
                        )
                    elif col == 'output_dir':
                        # output_dir = '' 時視同「不更新」，保留 DB 現有值（TASK-89a-T1，須與 upsert() 對稱）
                        update_parts.append(
                            "output_dir = CASE WHEN excluded.output_dir = '' THEN videos.output_dir ELSE excluded.output_dir END"
                        )
                    elif col == 'scrape_attempted_at':
                        # scrape_attempted_at = 0 時視同「不更新」，保留 DB 現有值（P2 修正，須與 upsert() 對稱）
                        update_parts.append(
                            "scrape_attempted_at = CASE WHEN excluded.scrape_attempted_at = 0 THEN videos.scrape_attempted_at ELSE excluded.scrape_attempted_at END"
                        )
                    else:
                        update_parts.append(f"{col} = excluded.{col}")
                update_clause = ', '.join(update_parts)

                sql = f"""
                    INSERT INTO videos ({', '.join(columns)})
                    VALUES ({placeholders_sql})
                    ON CONFLICT(path) DO UPDATE SET
                        {update_clause},
                        updated_at = CURRENT_TIMESTAMP
                """

                prior_edits = restore = None
                if scan_rows is not None:
                    scan_row = scan_rows.get(video.path)
                    if scan_row and getattr(video, "_replaced_work", False):
                        prior_edits, restore = self._separate_replaced_work(cursor, scan_row, video.number)
                    video_dict['scan_row_id'] = scan_row.id if scan_row else None
                    tag_mtime = scan_row.nfo_user_tags_mtime if scan_row else None
                    if tag_mtime is None and scan_row is not None:
                        tag_mtime = scan_row.nfo_mtime
                    video_dict['scan_tag_mtime'] = tag_mtime
                cursor.execute(sql, video_dict)
                if has_archive and not restore and (video.path not in existing_paths or
                                                    getattr(video, "_replaced_work", False)):
                    restore = video_edits.reclaim(cursor, video)
                if restore:
                    self._restore_work_edits(cursor, video, restore)
                if scan_rows is not None and hasattr(video, "_scan_signature"):
                    cursor.execute("""
                        INSERT INTO video_scan_state (video_id, signature, prior_edits)
                        SELECT id, ?, ? FROM videos WHERE path = ?
                        ON CONFLICT(video_id) DO UPDATE SET signature = excluded.signature
                    """, (video._scan_signature, prior_edits, video.path))

                if video.path in existing_paths:
                    updated += 1
                else:
                    inserted += 1

            conn.commit()

            # invalidate ranker cache（寫成功才 invalidate；commit 失敗跳過）
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            return (inserted, updated)
        finally:
            conn.close()

    def update_scan_sizes(self, sizes: dict[str, int]) -> None:
        """Record measured sizes of existing rows for gallery filtering."""
        if not sizes:
            return
        conn = self._get_connection()
        try:
            with conn:
                conn.executemany(
                    "UPDATE videos SET size_bytes = ? WHERE path = ? AND size_bytes IS NOT ?",
                    ((size, path, size) for path, size in sizes.items()),
                )
        finally:
            conn.close()

    def get_by_path(self, path: str) -> Optional[Video]:
        """根據 path 查詢"""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT * FROM videos WHERE path = ?", (path,))
            row = cursor.fetchone()
            if row:
                return Video.from_row(row, self._get_columns(conn))
            return None
        finally:
            conn.close()

    def get_by_paths(self, paths: List[str]) -> dict[str, Video]:
        """Batch-load complete rows for scanner preservation checks."""
        if not paths:
            return {}
        conn = self._get_connection()
        try:
            columns = self._get_columns(conn)
            result: dict[str, Video] = {}
            for start in range(0, len(paths), 900):
                chunk = paths[start:start + 900]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor = conn.execute(
                    f"SELECT * FROM videos WHERE path IN ({placeholders})",
                    chunk,
                )
                for row in cursor.fetchall():
                    video = Video.from_row(row, columns)
                    result[video.path] = video
            return result
        finally:
            conn.close()

    def get_focal_crop_map(self, paths: List[str]) -> dict:
        """批次讀 {path: (auto_focal, crop_mode)}（Codex PR#105 P2 修復用，避免 N+1）。

        用途：similar-covers 端點的 SimilarRankerCache 回傳快取 Video 物件，其
        auto_focal/crop_mode 可能因 update_auto_focal()/update_manual_focal()/
        reset_focal_to_auto() 寫入而 stale（這些 mutator 刻意不 invalidate 整個
        ranker cache——焦點/裁切模式是純顯示欄位、不影響排序特徵，若比照
        upsert/delete invalidate 代價不對稱）。
        呼叫端可用此 map 對 ranker 結果做 fresh 覆蓋，讓 ranker 快取仍可命中。

        單條 `SELECT path, auto_focal, crop_mode FROM videos WHERE path IN (...)`，超過
        SQLite 變數上限時分批。空 paths 直接回 {}（不查詢）。鏡射 get_empty_focal_candidates 連線 pattern。

        Args:
            paths: 影片 path（DB key，file:/// URI 格式）列表

        Returns:
            dict[str, tuple[str, str]]: {path: (auto_focal, crop_mode)}；未在 DB 的 path
            不會出現在結果中。
        """
        if not paths:
            return {}

        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            result: dict = {}
            chunk_size = 900  # 保守低於 SQLite 999 變數上限
            for i in range(0, len(paths), chunk_size):
                chunk = paths[i:i + chunk_size]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"SELECT path, auto_focal, crop_mode FROM videos WHERE path IN ({placeholders})",
                    chunk,
                )
                for row in cursor.fetchall():
                    result[row[0]] = (row[1], row[2])
            return result
        finally:
            conn.close()

    def get_empty_focal_candidates(self, paths: List[str]) -> List[Tuple[str, Optional[str], str, str]]:
        """批次讀「本次掃描 in-scope 但 auto_focal 仍空、且從未偵測過」的候選列
        （Codex PR#105 P2 修復；no-face re-enqueue 修復同號 P2）。

        舊版掃描 focal trigger 只迴圈 videos_to_upsert（= needs_scan，新檔/mtime 或
        NFO 變動的檔），既有、未變動、auto_focal='' 的列永遠不會被送偵測——「重掃
        一次自動補焦既有庫」實際上是假的（見 CHANGELOG 0.12.0 已知限制承諾）。改
        由呼叫端傳入本次掃描 in-scope 的完整 DB-key URI 集合（與 upsert 同一套
        to_file_uri(path, path_mappings) 推導，不在此另建 URI）查詢，一次補齊。

        偵測到「無臉」時 auto_focal 也存 format_focal(None) == ''，與「從未偵測過」
        無法用 auto_focal 單一欄位區分——若只篩 auto_focal 空，無臉封面會被每次重掃
        無限重排、worker 白忙。因此額外要求 focal_attempted_at IS NULL（update_auto_focal
        蓋章過的列一律排除，不論找到臉或無臉）。

        單條 `SELECT path, number, maker, cover_path FROM videos WHERE path IN (...)
        AND (auto_focal IS NULL OR auto_focal = '') AND focal_attempted_at IS NULL`，
        超過 SQLite 變數上限時分批。空 paths 直接回 []（不查詢）。gate
        （requires_face_detection）仍在 Python 側逐列判（番號/廠牌邏輯不搬 SQL），
        此處只做欄位篩選。鏡射 get_focal_crop_map 連線 pattern。

        Args:
            paths: 本次掃描 in-scope 的 path（DB key，file:/// URI 格式）列表。

        Returns:
            list[tuple[str, str|None, str, str]]: [(path, number, maker, cover_path), ...]；
            未在 DB 的 path、auto_focal 非空的 path、或已偵測過（focal_attempted_at 非
            NULL，含無臉結果）的 path 都不會出現在結果中。
        """
        if not paths:
            return []

        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            result: List[Tuple[str, Optional[str], str, str]] = []
            chunk_size = 900  # 保守低於 SQLite 999 變數上限
            for i in range(0, len(paths), chunk_size):
                chunk = paths[i:i + chunk_size]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"""SELECT path, number, maker, cover_path FROM videos
                        WHERE path IN ({placeholders})
                        AND (auto_focal IS NULL OR auto_focal = '')
                        AND focal_attempted_at IS NULL""",
                    chunk,
                )
                result.extend(cursor.fetchall())
            return result
        finally:
            conn.close()

    def get_count_rows(self) -> List[_CountRow]:
        """Read only what eligibility filtering and multipart grouping require."""
        conn = self._get_connection()
        try:
            return [_CountRow(*row) for row in conn.execute(
                "SELECT path, size_bytes, number, nfo_mtime, duration, mtime, cover_path FROM videos ORDER BY id"
            )]
        finally:
            conn.close()

    def get_all(self) -> List[Video]:
        """取得所有影片"""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT * FROM videos ORDER BY id")
            rows = cursor.fetchall()
            columns = self._get_columns(conn)
            return [Video.from_row(row, columns) for row in rows]
        finally:
            conn.close()

    def get_untranslated_title_candidates(self) -> List[Video]:
        """Return all titled rows that can be checked by the target-language policy.

        Language detection stays in the router so this repository method remains
        a storage query. It intentionally does not require an empty
        ``original_title`` because changing the UI language must be able to
        retranslate a previously translated title.
        """
        conn = self._get_connection()
        try:
            columns = self._get_columns(conn)
            cursor = conn.execute(
                """
                SELECT * FROM videos
                WHERE TRIM(COALESCE(title, '')) != ''
                ORDER BY id
                """
            )
            return [Video.from_row(row, columns) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_missing_sample_candidates(self) -> List[Video]:
        """Return lightweight rows whose stored sample-image list is empty.

        Only the fields needed to call the existing fetch-samples endpoint are
        selected.  Malformed/non-list JSON is treated as missing, matching the
        backfill preview logic in the scanner router.
        """
        conn = self._get_connection()
        try:
            cursor = conn.execute(
                """
                SELECT path, number, title, sample_images, size_bytes, mtime
                FROM videos
                ORDER BY id
                """
            )
            candidates: List[Video] = []
            for path, number, title, raw_samples, size, mtime in cursor.fetchall():
                parsed = []
                if raw_samples:
                    try:
                        loaded = json.loads(raw_samples)
                        if isinstance(loaded, list):
                            parsed = loaded
                    except (json.JSONDecodeError, TypeError):
                        parsed = []
                has_sample = any(
                    isinstance(url, str) and url.strip()
                    for url in parsed
                )
                if not has_sample:
                    candidates.append(
                        Video(path=path, number=number, title=title or '', size_bytes=size, mtime=mtime)
                    )
            return candidates
        finally:
            conn.close()

    def get_showcase_rows(
        self,
        configured_dir_uris: set[str],
        actress_names: Optional[List[str]] = None,
    ) -> List[Video]:
        """Return hydrated Video objects for callers that need the full projection."""
        return [
            Video.from_row(row, _SHOWCASE_COLUMNS)
            for row in self._iter_showcase_values(configured_dir_uris, actress_names)
        ]

    def get_showcase_browse_rows(
        self,
        configured_dir_uris: set[str],
        actress_names: Optional[List[str]] = None,
    ) -> List[_ShowcaseRow]:
        return [
            _ShowcaseRow(*row)
            for row in self._iter_showcase_values(configured_dir_uris, actress_names)
        ]

    def _iter_showcase_values(
        self,
        configured_dir_uris: set[str],
        actress_names: Optional[List[str]] = None,
    ) -> Iterator[tuple]:
        """Load the showcase projection only for configured gallery roots.

        The SQL predicate is intentionally a broad prefix prefilter; callers
        still run ``is_path_under_dir`` afterwards so path boundaries and
        platform-specific case rules remain identical to the previous Python
        filter. This removes unrelated DB rows and avoids ``SELECT *`` while
        preserving the final scope guard.

        When ``actress_names`` is supplied, the SQL prefilter also matches the
        actress JSON array with exact-name membership. The caller resolves
        aliases first; this method deliberately does not know alias semantics.
        """
        if not configured_dir_uris:
            return

        scope_clauses: List[str] = []
        params: List[str] = []
        for dir_uri in sorted(configured_dir_uris):
            prefix = dir_uri if dir_uri.endswith('/') else dir_uri + '/'
            scope_clauses.append("(path = ? OR path LIKE ? ESCAPE '\\')")
            params.extend((dir_uri, _escape_like_prefix(prefix) + '%'))

        where_clauses = [f"({' OR '.join(scope_clauses)})"]
        if actress_names:
            placeholders = ",".join("?" * len(actress_names))
            where_clauses.append(
                "EXISTS ("
                "SELECT 1 FROM json_each(videos.actresses) "
                "WHERE json_valid(videos.actresses) "
                f"AND json_each.value IN ({placeholders})"
                ")"
            )
            params.extend(actress_names)

        columns = ', '.join(_SHOWCASE_COLUMNS)
        query = (
            f"SELECT {columns} FROM videos "
            f"WHERE {' AND '.join(where_clauses)} ORDER BY id"
        )
        conn = self._get_connection()
        try:
            yield from conn.execute(query, params)
        finally:
            conn.close()

    def get_showcase_lookup_rows(self, value: str, *, by_number: bool = False) -> List[Video]:
        """Return exact matches in library order for the Showcase scope check."""
        conn = self._get_connection()
        try:
            predicate = "title = ?"
            if by_number:
                # SQLite's built-in UPPER only handles ASCII. Flutter's number
                # comparison was Unicode-aware, including for older DB rows.
                conn.create_function("showcase_upper", 1, _showcase_upper)
                predicate = "showcase_upper(number) = ?"
                value = _showcase_upper(value)
            columns = ', '.join(_SHOWCASE_COLUMNS)
            rows = conn.execute(
                f"SELECT {columns} FROM videos WHERE {predicate} ORDER BY id", (value,),
            )
            return [Video.from_row(row, list(_SHOWCASE_COLUMNS)) for row in rows]
        finally:
            conn.close()

    def get_insights_rows(
        self,
        configured_dir_uris: Optional[set[str]] = None,
    ) -> List[Video]:
        """Load the lightweight projection needed by GET /api/insights/snapshot."""
        if configured_dir_uris is not None and not configured_dir_uris:
            return []

        params: List[str] = []
        where_sql = ""
        if configured_dir_uris:
            scope_clauses: List[str] = []
            for dir_uri in sorted(configured_dir_uris):
                prefix = dir_uri if dir_uri.endswith('/') else dir_uri + '/'
                scope_clauses.append("(path = ? OR path LIKE ? ESCAPE '\\')")
                params.extend((dir_uri, _escape_like_prefix(prefix) + '%'))
            where_sql = f"WHERE ({' OR '.join(scope_clauses)}) "

        columns = ', '.join(_INSIGHTS_COLUMNS)
        query = f"SELECT {columns} FROM videos {where_sql}ORDER BY id"
        conn = self._get_connection()
        try:
            cursor = conn.execute(query, params)
            return [
                Video.from_row(row, list(_INSIGHTS_COLUMNS))
                for row in cursor.fetchall()
            ]
        finally:
            conn.close()

    def get_library_title_rows(self) -> List[Video]:
        """輕量取列：只填 path／number／maker／release_date（其餘取預設），不 SELECT *。"""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT path, number, maker, release_date FROM videos ORDER BY id")
            return [
                Video(path=path, number=number, maker=maker, release_date=release_date)
                for path, number, maker, release_date in cursor.fetchall()
            ]
        finally:
            conn.close()

    def get_mtime_index(self) -> dict[str, MtimeIndexEntry]:
        """取得增量掃描索引 `{path: MtimeIndexEntry}`。

        sample_count（TASK-118b-T9）：合法 JSON list → 實際張數。空字串／NULL／
        損毀 JSON／非 list 的合法 JSON 這四種壞值一律回傳哨兵值
        `_SAMPLE_COUNT_UNKNOWN`（-1），代表「筆數未知」——不是悄悄當成 0（Opus
        裁決④：壞資料要 fail-safe 成「需要重掃」，不得讓單筆壞資料中止整個
        SELECT／整次掃描）。真實檔案系統算出來的張數恆為 >= 0，-1 必定與任何
        真實張數不相等，呼叫端的比對式因此自然觸發重掃，不需要額外的例外分支。

        Sidecar signatures include image names and the NFO stat. Rows written by
        older versions are rechecked once before trusting negative cache hits.
        NamedTuple 保留前三個位置索引，既有呼叫端不需同步改寫。
        """
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute(
                "SELECT path, mtime, nfo_mtime, sample_images, cover_path, "
                "title, number, actresses, tags, maker, release_date, COALESCE(s.signature, '') "
                "FROM videos v LEFT JOIN video_scan_state s ON s.video_id = v.id"
            )
            rows = cursor.fetchall()
            result = {}

            def _has_json_list(raw) -> bool:
                if not raw:
                    return False
                try:
                    parsed = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    return False
                return isinstance(parsed, list) and bool(parsed)

            for (
                path,
                mtime,
                nfo_mtime,
                sample_images_raw,
                cover_path,
                title,
                number,
                actresses_raw,
                tags_raw,
                maker,
                release_date,
                scan_signature,
            ) in rows:
                sample_count = _SAMPLE_COUNT_UNKNOWN
                if sample_images_raw:
                    try:
                        parsed = json.loads(sample_images_raw)
                        if isinstance(parsed, list):
                            sample_count = len(parsed)
                    except (json.JSONDecodeError, TypeError):
                        pass

                metadata_complete = bool(
                    title
                    and number
                    and _has_json_list(actresses_raw)
                    and _has_json_list(tags_raw)
                    and maker
                    and release_date
                )
                result[path] = MtimeIndexEntry(
                    mtime=mtime,
                    nfo_mtime=nfo_mtime,
                    sample_count=sample_count,
                    cover_path=cover_path or '',
                    metadata_complete=metadata_complete,
                    scan_signature=scan_signature,
                )
            return result
        finally:
            conn.close()

    def get_attempted_index(self) -> dict:
        """取得 {path: scrape_attempted_at} 索引，供 T3 `_should_skip` 冷啟動判斷用（TASK-89b-T1）。

        Additive read-only method。回傳的是 {path: int}——**不是** get_mtime_index() 的
        形狀（那支回 MtimeIndexEntry，含劇照張數、封面與 metadata 完整度）。SELECT 不加 WHERE，
        含 scrape_attempted_at == 0 的 row（不過濾）——呼叫端用 `.get(path, 0) > 0`
        統一判斷「從未試過」（key 不存在或值為 0 皆視為未試過）。
        """
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT path, scrape_attempted_at FROM videos")
            rows = cursor.fetchall()
            return {row[0]: row[1] for row in rows}
        finally:
            conn.close()

    def delete_by_paths(self, paths: List[str], *, missing=False) -> int:
        """批次刪除

        Returns:
            int: 刪除數量
        """
        if not paths:
            return 0

        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("BEGIN IMMEDIATE")
            deleted_count = 0
            for start in range(0, len(paths), _SQLITE_IN_CHUNK):
                chunk = paths[start:start + _SQLITE_IN_CHUNK]
                if missing:
                    video_edits.archive_edits(cursor, chunk)
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"DELETE FROM videos WHERE path IN ({placeholders})",
                    chunk,
                )
                deleted_count += cursor.rowcount
            conn.commit()

            # invalidate ranker cache（寫成功才 invalidate；commit 失敗跳過）
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            return deleted_count
        finally:
            conn.close()

    def get_distinct_makers(self) -> List[str]:
        """片庫中出現過的片商名（distinct；濾掉 NULL／空字串）"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT maker FROM videos WHERE maker IS NOT NULL AND maker != ''")
            return [row[0] for row in cursor.fetchall()]
        finally:
            conn.close()

    def count(self) -> int:
        """取得總數"""
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("SELECT COUNT(*) FROM videos")
            row = cursor.fetchone()
            return row[0] if row else 0
        finally:
            conn.close()

    def clear_all(self, *, reset_revision: bytes | None = None) -> int:
        """清除所有影片快取

        Returns:
            int: 刪除數量
        """
        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            cursor.execute("BEGIN IMMEDIATE")
            cursor.execute("SELECT COUNT(*) FROM videos")
            count = cursor.fetchone()[0]
            if reset_revision is None:
                video_edits.archive_edits(cursor)
            elif reset_revision == video_edits.reset_revision(conn):
                cursor.execute("DELETE FROM video_edit_archive")
            else:
                raise ValueError("library_changed")
            cursor.execute("DELETE FROM video_embeddings")
            cursor.execute("DELETE FROM videos")
            conn.commit()

            # invalidate ranker cache（寫成功才 invalidate；commit 失敗跳過）
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            return count
        finally:
            conn.close()

    def get_by_id(self, video_id: int) -> Optional[Video]:
        """根據整數 id 查詢單筆影片（供 T6 主端點使用）。

        Returns:
            Video 若找到，None 若 id 不存在
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT * FROM videos WHERE id = ?", (video_id,))
            row = cursor.fetchone()
            if row:
                return Video.from_row(row, self._get_columns(conn))
            return None
        finally:
            conn.close()

    def get_by_number(self, number: str) -> Optional[Video]:
        """根據番號查詢單筆影片，大小寫不敏感（供 by-number 端點使用）。

        Returns:
            Video 若找到，None 若番號不存在
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM videos WHERE UPPER(number) = UPPER(?) LIMIT 1",
                (number,)
            )
            row = cursor.fetchone()
            if row:
                return Video.from_row(row, self._get_columns(conn))
            return None
        finally:
            conn.close()

    def get_by_numbers(self, numbers: List[str]) -> dict:
        """根據番號批次查詢（大小寫不敏感）

        Args:
            numbers: 番號列表 (e.g., ["SONE-205", "ABW-001"])

        Returns:
            dict: {番號: [Video, ...]} - 同番號可能有多個檔案
                  番號 key 使用原始輸入的大小寫形式
        """
        if not numbers:
            return {}

        conn = self._get_connection()
        cursor = conn.cursor()

        try:
            # 建立大寫番號 → 原始輸入的映射
            upper_to_original = {n.upper(): n for n in numbers}
            upper_numbers = list(upper_to_original.keys())

            # 使用 UPPER() 進行大小寫不敏感比對（分塊避免超過 SQLite 變數上限）
            rows = []
            for start in range(0, len(upper_numbers), _SQLITE_IN_CHUNK):
                chunk = upper_numbers[start:start + _SQLITE_IN_CHUNK]
                placeholders = ', '.join(['?'] * len(chunk))
                cursor.execute(
                    f"SELECT * FROM videos WHERE UPPER(number) IN ({placeholders})",
                    chunk,
                )
                rows.extend(cursor.fetchall())

            # 建立結果字典（使用原始輸入的 key）
            result = {}
            columns = self._get_columns(conn)
            for row in rows:
                video = Video.from_row(row, columns)
                if video.number:
                    # 找到原始輸入的 key
                    original_key = upper_to_original.get(video.number.upper())
                    if original_key:
                        if original_key not in result:
                            result[original_key] = []
                        result[original_key].append(video)

            return result
        finally:
            conn.close()

    def count_by_actress(self, actress_name: str) -> int:
        """查詢某女優名字的片數

        Uses json_each to expand the actresses JSON array and match exactly,
        replacing the previous 4-LIKE-OR pattern to prevent prefix/suffix false matches.

        Args:
            actress_name: 女優名稱

        Returns:
            int: 包含該女優的影片數量
        """
        conn = self._get_connection()
        try:
            cursor = conn.execute(
                """SELECT COUNT(DISTINCT videos.rowid) FROM videos, json_each(videos.actresses)
                   WHERE json_valid(videos.actresses) AND json_each.value = ?""",
                (actress_name,)
            )
            row = cursor.fetchone()
            return row[0] if row else 0
        except sqlite3.OperationalError:
            logger.exception(
                "count_by_actress json_each failed for %r (returning 0)",
                actress_name
            )
            return 0
        finally:
            conn.close()

    def get_videos_by_actress(self, actress_name: str) -> List['Video']:
        """取得包含某女優的所有影片

        Uses json_each to expand the actresses JSON array and match exactly,
        replacing the previous 4-LIKE-OR pattern to prevent prefix/suffix false matches.

        Args:
            actress_name: 女優名稱

        Returns:
            List[Video]: 包含該女優的影片列表
        """
        conn = self._get_connection()
        try:
            cursor = conn.execute(
                """SELECT DISTINCT videos.* FROM videos, json_each(videos.actresses)
                   WHERE json_valid(videos.actresses) AND json_each.value = ?
                   ORDER BY videos.id""",
                (actress_name,)
            )
            rows = cursor.fetchall()
            columns = self._get_columns(conn)
            return [Video.from_row(row, columns) for row in rows]
        except sqlite3.OperationalError:
            logger.exception(
                "get_videos_by_actress json_each failed for %r (returning [])",
                actress_name
            )
            return []
        finally:
            conn.close()

    def get_videos_by_actress_names(self, names: list) -> List['Video']:
        """多名 OR 查詢（用於 alias 展開後的本地封面候選）

        Uses json_each with IN (placeholders) and SELECT DISTINCT to match any of the
        given names exactly, replacing the previous per-name UNION-of-LIKE pattern.
        DISTINCT prevents duplicate rows when a video's actresses list contains
        multiple names from the query set.

        Args:
            names: 女優名稱 list（alias 展開後的所有名稱）

        Returns:
            List[Video]: 包含任一名稱的影片列表（去重）
        """
        if not names:
            return []

        conn = self._get_connection()
        try:
            columns = self._get_columns(conn)
            by_path: dict[str, 'Video'] = {}
            for start in range(0, len(names), _SQLITE_IN_CHUNK):
                chunk = names[start:start + _SQLITE_IN_CHUNK]
                placeholders = ",".join("?" * len(chunk))
                cursor = conn.execute(
                    f"""SELECT DISTINCT videos.* FROM videos, json_each(videos.actresses)
                       WHERE json_valid(videos.actresses) AND json_each.value IN ({placeholders})
                       ORDER BY videos.id""",
                    tuple(chunk),
                )
                for row in cursor.fetchall():
                    video = Video.from_row(row, columns)
                    by_path.setdefault(video.path, video)
            return sorted(by_path.values(), key=lambda v: v.id or 0)
        except sqlite3.OperationalError:
            logger.exception(
                "get_videos_by_actress_names json_each failed for %d names (returning [])",
                len(names)
            )
            return []
        finally:
            conn.close()

    def update_user_tags(
        self,
        path: str,
        user_tags: List[str],
        *,
        ai_tagged: bool = False,
        nfo_user_tags_mtime: Optional[float] = None,
    ) -> bool:
        """Update tags and optionally record the NFO version the edit observed.

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            user_tags: 新的 user_tags 列表
            ai_tagged: 同一條 UPDATE 記「AI 跑過」
            nfo_user_tags_mtime: The observed version, or None to keep the prior one.

        Returns:
            bool: 是否成功更新
        """
        ai_stamp = "ai_tagged_at = CURRENT_TIMESTAMP, " if ai_tagged else ""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET user_tags = ?, "
                "nfo_user_tags_mtime = COALESCE(?, nfo_user_tags_mtime), "
                f"{ai_stamp}updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (json.dumps(user_tags, ensure_ascii=False), nfo_user_tags_mtime, path),
            )
            conn.commit()
            updated = cursor.rowcount > 0
            if updated:
                try:
                    from core.similar.ranker_cache import SimilarRankerCache
                    SimilarRankerCache.invalidate()
                except Exception:
                    logger.exception(
                        "SimilarRankerCache invalidate failed (non-fatal)"
                    )
            return updated
        finally:
            conn.close()

    def record_nfo_user_tags_mtime(self, path: str, mtime: float) -> None:
        """Record a successful tag write without advancing the metadata cache."""
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE videos SET nfo_user_tags_mtime = ? WHERE path = ?",
                (mtime, path),
            )
            conn.commit()
        finally:
            conn.close()

    def get_ai_tagged_at(self, path: str) -> Optional[str]:
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT ai_tagged_at FROM videos WHERE path = ?", (path,)
            ).fetchone()
            return row[0] if row is not None else None
        finally:
            conn.close()

    def mark_ai_tagged(self, path: str) -> bool:
        """Mark one physical row without changing user tags or updated_at."""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET ai_tagged_at = CURRENT_TIMESTAMP "
                "WHERE path = ? AND ai_tagged_at IS NULL",
                (path,),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def _ai_tagged_map(self) -> dict[str, Optional[str]]:
        conn = self._get_connection()
        try:
            return {
                path: stamped
                for path, stamped in conn.execute(
                    "SELECT path, ai_tagged_at FROM videos"
                ).fetchall()
            }
        finally:
            conn.close()

    def count_ai_tag_progress(self) -> Tuple[int, int]:
        """Count logical videos with a usable cover and their pending groups.

        A complete multipart group is one user-facing video. It is pending when
        any physical member has not been processed, so a partially tagged group
        is retried and every member is stamped on the next successful run.
        """
        from core.multipart_group import logical_video_groups

        rows = self.get_all()
        stamped = self._ai_tagged_map()
        groups = logical_video_groups(rows, {})
        eligible = [
            group for group in groups
            if any(member.cover_path for member in group.members)
        ]
        pending = sum(
            1
            for group in eligible
            if any(stamped.get(member.path) is None for member in group.members)
        )
        return len(eligible), pending

    def list_ai_pending_paths(self) -> List[str]:
        """Return one representative path for every pending logical video."""
        from core.multipart_group import logical_video_groups

        rows = self.get_all()
        stamped = self._ai_tagged_map()
        result: List[str] = []
        for group in logical_video_groups(rows, {}):
            members = list(group.members)
            if not any(member.cover_path for member in members):
                continue
            if not any(stamped.get(member.path) is None for member in members):
                continue
            rep = next(
                (member for member in members if member.cover_path),
                members[0],
            )
            result.append(rep.path)
        return result

    def reset_all_ai_tagged(self) -> int:
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET ai_tagged_at = NULL "
                "WHERE ai_tagged_at IS NOT NULL"
            )
            conn.commit()
            return cursor.rowcount
        finally:
            conn.close()

    def update_titles(self, path: str, title: str, original_title: str, nfo_mtime: float, *, expected=None) -> bool:
        """安全更新 title / original_title / nfo_mtime（不碰其他欄位，鏡射 update_user_tags）。

        original_title 原樣寫入，空字串就寫空字串（復原＝改回空原文）；三態判斷是呼叫端的事。
        不做相似排序快取失效——標題不是相似排序語料欄位。

        Returns:
            bool: path 是否命中（rowcount > 0）。path 不存在時回 False，不拋例外。
        """
        return self.update_title_group([(path, title, original_title, nfo_mtime, expected)])

    def update_title_group(self, updates) -> bool:
        """Publish all members of one translated work in the same transaction."""
        conn = self._get_connection()
        try:
            for path, title, original, mtime, expected in updates:
                sql = ("UPDATE videos SET title = ?, original_title = ?, nfo_mtime = ?, "
                       "updated_at = CURRENT_TIMESTAMP WHERE path = ?")
                args = [title, original, mtime, path]
                if expected is not None:
                    sql += " AND id = ? AND number IS ? AND title IS ? AND original_title IS ?"
                    args.extend([expected.id, expected.number, expected.title, expected.original_title])
                if conn.execute(sql, args).rowcount != 1:
                    conn.rollback()
                    return False
            conn.commit()
            return True
        finally:
            conn.close()

    def update_nfo_mtime(self, path: str, nfo_mtime: float) -> bool:
        """Refresh only the cached sidecar mtime after a non-title NFO write."""
        return self.update_nfo_mtimes([(path, nfo_mtime)])

    def update_nfo_mtimes(self, updates) -> bool:
        """Refresh every owner of a shared sidecar or leave the cache untouched."""
        conn = self._get_connection()
        try:
            for path, mtime in updates:
                if conn.execute(
                    "UPDATE videos SET nfo_mtime = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                    (mtime, path),
                ).rowcount != 1:
                    conn.rollback()
                    return False
            conn.commit()
            return True
        finally:
            conn.close()

    def set_user_rating(self, path: str, value: int) -> bool:
        """安全更新 user_rating 欄位（不碰其他欄位，鏡射 update_user_tags）。

        不呼叫 SimilarRankerCache.invalidate()——精選不是排序特徵欄位（spec-123 §4.8）。

        Returns:
            bool: path 是否命中（rowcount > 0）。path 不存在時回 False，不拋例外。
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET user_rating = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (value, path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def set_user_rating_bulk(self, paths: list[str], value: int) -> dict[str, bool]:
        """批次版，逐路徑回報命中與否（供 T2 §4.12 逐路徑回報）。

        空 paths → 直接回 {}，不查詢。單一連線、逐路徑 execute、最後一次 commit。
        不呼叫 SimilarRankerCache.invalidate()（同 set_user_rating）。
        """
        if not paths:
            return {}
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            results: dict[str, bool] = {}
            for path in paths:
                cursor.execute(
                    "UPDATE videos SET user_rating = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                    (value, path)
                )
                results[path] = cursor.rowcount > 0
            conn.commit()
            return results
        finally:
            conn.close()

    def update_tags_if_changed(self, path: str, tags: List[str]) -> bool:
        """只在值真的不同時才更新 tags 欄位（不碰其他欄位）。

        `tags` 是相似排序 IDF 的語料（見 tests/unit/test_similar_invalidate_completeness.py
        的 AST 守衛），寫入成功才 invalidate SimilarRankerCache；值沒變則直接
        return False，不執行 UPDATE、不 invalidate（TASK-121a-T4 / CD-9 延伸要求，
        避免補完/重刮批次跑一輪就對每支片都無謂寫一次 DB 並清掉 ranker cache）。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            tags: 新的 tags 列表

        Returns:
            bool: 是否真的寫入（值不同且該 path 存在對應 row）
        """
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT tags FROM videos WHERE path = ?", (path,))
            row = cursor.fetchone()
            if row is None:
                return False

            try:
                existing_tags = json.loads(row[0]) if row[0] else []
            except (json.JSONDecodeError, TypeError):
                existing_tags = []

            if existing_tags == tags:
                return False

            cursor.execute(
                "UPDATE videos SET tags = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (json.dumps(tags, ensure_ascii=False), path)
            )
            conn.commit()

            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception("SimilarRankerCache invalidate failed (non-fatal)")

            return cursor.rowcount > 0
        finally:
            conn.close()

    def other_video_uses_cover(self, path: str, cover_uri: str, cover_fs: str) -> bool:
        """Check canonical and legacy cover references before replacing bytes."""
        conn = self._get_connection()
        try:
            return conn.execute(
                'SELECT 1 FROM videos WHERE cover_path IN (?, ?) AND path != ? LIMIT 1',
                (cover_uri, cover_fs, path),
            ).fetchone() is not None
        finally:
            conn.close()

    def paths_in_managed_output(self, output_dir: str, *, aliases: tuple[str, ...] = ()) -> List[str]:
        """Read output owners. Callers using aliases must verify the physical match."""
        sql = "SELECT path FROM videos WHERE output_dir = ?"
        params = (output_dir,)
        if aliases:
            params = tuple(dict.fromkeys((output_dir, *aliases)))
            placeholders = ", ".join("?" for _ in params)
            sql = f"SELECT path FROM videos WHERE output_dir COLLATE NOCASE IN ({placeholders})"
        conn = self._get_connection()
        try:
            return [row[0] for row in conn.execute(sql, params)]
        finally:
            conn.close()

    def replace_detail_element(self, path, element, value, nfo_mtime, new_output=None, *, details=None, expected=None):
        """Index the selected field and its output binding in one transaction."""
        assignments = {
            'plot': ('nfo_mtime = ?', [nfo_mtime]),
            'tags': ('tags = ?, nfo_mtime = ?', [json.dumps(value, ensure_ascii=False), nfo_mtime]),
            'samples': ('sample_images = ?', [json.dumps(value, ensure_ascii=False)]),
            'cover': ("cover_path = ?, auto_focal = '', crop_mode = 'auto', focal_attempted_at = NULL", [value]),
        }
        columns, values = assignments[element]
        conn = self._get_connection()
        try:
            with conn:
                guard = ''
                if new_output:
                    columns += ', output_dir = ?'
                    values.append(new_output)
                    guard = " AND coalesce(output_dir, '') = ''"
                # A user edit can race an in-flight synopsis request. Abort the
                # staged NFO as well if any destination stopped being empty.
                if details:
                    if element != 'plot':
                        raise ValueError('Credits require a synopsis selection')
                    for field in ('maker', 'director', 'series', 'label', 'release_date', 'duration'):
                        if field in details:
                            columns += f', {field} = ?'
                            values.append(details[field])
                            guard += (" AND coalesce(duration, 0) = 0" if field == 'duration'
                                      else f" AND trim(coalesce({field}, '')) = ''")
                    if 'actresses' in details:
                        columns += ', actresses = ?, cast_source = ?'
                        values.extend([json.dumps(details['actresses'], ensure_ascii=False), details['cast_source']])
                        guard += " AND cast_original IS NULL AND coalesce(actresses, '') IN ('', '[]', 'null')"
                params = [*values, path]
                if expected is not None:
                    guard += " AND id = ? AND coalesce(number, '') = ?"
                    params.extend([expected.id, expected.number or ''])
                sql = f'UPDATE videos SET {columns}, updated_at = CURRENT_TIMESTAMP WHERE path = ?{guard}'
                if conn.execute(sql, params).rowcount != 1:
                    raise RuntimeError('Selected video changed during rescrape')
        finally:
            conn.close()
        if element == 'tags' or details:
            try:
                from core.similar.ranker_cache import SimilarRankerCache
                SimilarRankerCache.invalidate()
            except Exception:
                logger.exception('SimilarRankerCache invalidate failed (non-fatal)')

    def set_output_dir_if_empty(self, path: str, output_dir: str) -> bool:
        """安全設定 output_dir 欄位，僅在既有值為空時寫入（P2-B parity closeout）。

        鏡射 update_scrape_attempted_at() 的單欄安全更新範本。用途：samples_only
        補劇照這類「不建構完整 Video row」的呼叫路徑，仍需要讓一個尚未被完整 ingest
        過的 row 記到 output_dir（供後續完整 ingest 依賴），但絕不能覆蓋掉已經存在
        的真實 output_dir（idempotent — 重跑 samples-only 不可清掉既有值）。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            output_dir: 新的 output_dir 值（file:/// URI 格式）

        Returns:
            bool: 是否成功寫入（path 不存在，或既有 output_dir 已非空 → False，
                  不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET output_dir = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE path = ? AND (output_dir IS NULL OR output_dir = '')",
                (output_dir, path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_scrape_attempted_at(self, path: str, ts: float) -> bool:
        """安全更新 scrape_attempted_at 欄位（不碰其他欄位）（TASK-89b-T1）。

        鏡射 update_user_tags() 的單欄安全更新範本。ts 由呼叫端（T2 producer/enricher）
        傳入 time.time()，本方法不自行取時間（保持純寫入語意，供單元測試可控時間值）。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            ts: 新的 scrape_attempted_at 值（Unix float 時間戳）

        Returns:
            bool: 是否成功更新（path 不存在 → False，不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET scrape_attempted_at = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (ts, path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_auto_focal(
        self,
        path: str,
        focal: str,
        expected_cover_path: str,
        model: str = "local-pigo",
    ) -> bool:
        """安全更新 auto_focal 欄位（不碰其他欄位，CD-98a-6 mutator，鏡射 update_user_tags）。

        同時蓋章 focal_attempted_at = CURRENT_TIMESTAMP（單條 UPDATE 原子寫，Codex PR#105
        P2 修復）：背景 worker 與 force-detect endpoint 都經此方法 commit 偵測結果——不論
        找到臉（focal='x,y'）或無臉（focal=''），都代表「偵測跑過了」，須排除於後續
        get_empty_focal_candidates 的重掃 backfill 之外，否則無臉封面每次重掃都被當
        「沒偵測過」無限重排。

        `AND crop_mode != 'manual'`（CD-9/99a-T1b）：本方法現為 update_auto_focal
        唯一 production caller（core/focal_trigger.py 的 worker commit lambda）——
        擋掉 in-flight stale worker（開跑後使用者才手存 manual）commit 時偷換剛存的
        手動座標。manual row 被擋下時 rowcount 為 0，focal_attempted_at 不蓋章，但
        安全：manual row 的 auto_focal 恆非空字串，天然被 get_empty_focal_candidates
        的 `auto_focal = ''` 篩選排除，不會被誤重排。

        `AND cover_path = ?`（99b-T2 CD-99b-3/4/5/9，換封面 compare-and-store）：
        row 若在 in-flight worker 分析當下之後又被換了封面（scanner upsert / 重刮 /
        repath 落既有 row），舊 job commit 時 `expected_cover_path` 對不上目前
        `cover_path` → rowcount 0，不寫入 stale 焦點、不蓋 focal_attempted_at 章。
        `expected_cover_path` 為必填、不可傳 `None`——`cover_path=''` 是真實存在的
        合法值（封面下載失敗時 `_db_upsert` 會寫 `''`），必須由呼叫端顯式帶入「被
        分析的那張封面」的 DB-key URI，不可省略。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            focal: 新的 auto_focal 值（背景 focal 演算法算出的座標字串，如 '0.5,0.4'，
                無臉時為 format_focal(None) == ''）
            expected_cover_path: 被分析的那張封面的 DB-key `cover_path`（file:/// URI
                或空字串）。必須與呼叫端分析封面時使用的值同源（CD-99b-4），不可用
                反解後的 FS path。

        Returns:
            bool: 是否成功更新（path 不存在、crop_mode='manual'、或 cover_path 已不
                符 expected_cover_path → False，不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET auto_focal = ?, focal_model = ?, "
                "focal_attempted_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP WHERE path = ? AND crop_mode != 'manual' "
                "AND cover_path = ?",
                (focal, model, path, expected_cover_path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def list_focal_recompute_rows(
        self,
    ) -> List[Tuple[str, Optional[str], str, str, str, bool]]:
        """Return non-manual rows with covers for external-face recomputation."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT path, number, maker, cover_path, focal_model, "
                "(auto_focal != '' OR focal_attempted_at IS NOT NULL) AS has_result "
                "FROM videos WHERE crop_mode != 'manual' AND cover_path != '' "
                "ORDER BY path"
            ).fetchall()
            return [
                (path, number, maker or "", cover or "",
                 focal_model or "local-pigo", bool(has_result))
                for path, number, maker, cover, focal_model, has_result in rows
            ]
        finally:
            conn.close()

    def clear_auto_focal_for_paths(self, paths: List[str]) -> int:
        """Clear auto focal results while preserving manually adjusted crops."""
        if not paths:
            return 0
        conn = self._get_connection()
        cursor = conn.cursor()
        total = 0
        try:
            for start in range(0, len(paths), 900):
                chunk = paths[start:start + 900]
                placeholders = ",".join("?" for _ in chunk)
                cursor.execute(
                    "UPDATE videos SET auto_focal = '', focal_attempted_at = NULL, "
                    "focal_model = 'local-pigo', updated_at = CURRENT_TIMESTAMP "
                    f"WHERE crop_mode != 'manual' AND path IN ({placeholders})",
                    chunk,
                )
                total += cursor.rowcount
            conn.commit()
            return total
        finally:
            conn.close()

    def update_manual_focal(self, path: str, focal: str, expected_cover_path: str) -> bool:
        """原子寫入使用者手動指定的焦點座標（99a-T1a mutator，CD-2；99b Codex P2
        補 cover_path compare-and-store，鏡射 update_auto_focal 的 99b-T2 修法）。

        同一 UPDATE 內把 crop_mode 蓋為 'manual'，代表「使用者手動存過」——與
        update_auto_focal（背景/預覽偵測寫入，不動 crop_mode）語意分離。刻意不碰
        focal_attempted_at：手動存入的 auto_focal 恆非空字串（mutator 呼叫方已用
        parse_focal 擋掉空字串/非法輸入），get_empty_focal_candidates 的
        `auto_focal = ''` 篩選天然排除 manual row，不需要額外蓋章。

        `AND cover_path = ?`（Codex PR#107 第二輪 P2）：使用者開遮罩觀察的是某張
        封面，若期間 rescan/rescrape 換了封面（row.cover_path 變了），這支 UPDATE
        必須拒絕把舊封面算出的座標蓋進新封面、且標成 manual——一旦寫入，
        update_auto_focal 的 `AND crop_mode != 'manual'` 守衛會永久擋住背景 worker
        重新分析新封面，`get_empty_focal_candidates` 的 `auto_focal = ''` 篩選也
        因 row 已有非空值而永不重排，新封面座標會卡死。expected_cover_path 為
        必填、不可傳 None——`cover_path=''` 是真實存在的合法值（封面下載失敗時
        `_db_upsert` 會寫 `''`），把 None 解釋成「比對空字串」會命中錯的 row。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            focal: 正規化後的焦點座標字串（如 '0.5000,0.4000'）
            expected_cover_path: 使用者編輯遮罩當下觀察到的 `cover_path`（DB-key
                file:/// URI 或空字串），必須是 server 端當時回傳給前端的原始值，
                不可用反解後的 FS path（namespace 對不上會讓 UPDATE 恆命中 0 列）。

        Returns:
            bool: 是否成功更新（path 不存在、或 cover_path 已不符
                expected_cover_path → False，不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET auto_focal = ?, crop_mode = 'manual', "
                "updated_at = CURRENT_TIMESTAMP WHERE path = ? AND cover_path = ?",
                (focal, path, expected_cover_path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_cover_path_preserve_focal(
        self, path: str, new_cover_path: str, expected_old_cover_path: str
    ) -> bool:
        """CD-151b-2 mutator：改名同步 cover_path，繞過 upsert() 的 CASE WHEN，
        完全不碰 auto_focal/crop_mode/focal_attempted_at。本身不 catch 任何例外，
        由呼叫端（core/readonly_producer.py，T4）接住 sqlite3 例外與 False 兩種
        失敗形狀。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）
            new_cover_path: 改名後的新 cover_path（DB-key file:/// URI）
            expected_old_cover_path: 呼叫端觀察到的改名前 cover_path，必須同源
                （不可用反解後的 FS path），compare-and-store 防 in-flight 併發改寫

        Returns:
            bool: 是否成功更新（path 不存在、或 cover_path 已不符
                expected_old_cover_path → False，不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET cover_path = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE path = ? AND cover_path IS ?",
                (new_cover_path, path, expected_old_cover_path)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_cover_path_and_reset_focal(
        self, path: str, new_cover_path: str, expected_old_cover_path: str
    ) -> bool:
        """Replace cover_path on cover backfill and reset auto-focal state."""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET cover_path = ?, auto_focal = '', crop_mode = 'auto', "
                "focal_attempted_at = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE path = ? AND COALESCE(cover_path, '') = ?",
                (new_cover_path, path, expected_old_cover_path or ""),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def reset_focal_to_auto(self, path: str) -> bool:
        """作廢手動焦點、降回未偵測狀態（99a-T1b mutator，CD-4）。

        單一 UPDATE 原子清空 auto_focal、降回 crop_mode='auto'、且把
        focal_attempted_at 清 NULL（比照 upsert() 的 _FOCAL_ATTEMPTED_AT_CASE_SQL：
        換封面視同「從未偵測過」，Codex review 補修）。呼叫端（enricher 重刮流程）
        於確認 cover_written=True（實際寫入新封面內容）時呼叫，且必須在排入新的
        背景 focal 偵測（maybe_submit_video_focal）之前——先清舊值、再讓 gate
        判斷是否排 worker，避免有碼片在極端時序下短暫殘留 manual。

        若不清 focal_attempted_at：worker 若在 submit 後失敗/未 commit（未呼叫
        update_auto_focal 蓋章），row 停在 auto_focal='' + focal_attempted_at 仍是
        舊封面留下的非 NULL 值——get_empty_focal_candidates 的
        `auto_focal='' AND focal_attempted_at IS NULL` gate 會判定「已偵測過」而
        永遠跳過，新封面就再也不會被排入偵測（除非手動 force-detect）。

        Args:
            path: 影片路徑（DB key，file:/// URI 格式）

        Returns:
            bool: 是否成功更新（path 不存在 → False，不拋例外、不新建 row）
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET auto_focal = '', crop_mode = 'auto', "
                "focal_attempted_at = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (path,)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_sample_images(self, path: str, sample_images: List[str]) -> bool:
        """只更新 sample_images 欄位（§b1 scanner cleanup + §b3 fetch-samples 使用）"""
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE videos SET sample_images = ?, updated_at = CURRENT_TIMESTAMP WHERE path = ?",
                (json.dumps(sample_images, ensure_ascii=False), path),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    @staticmethod
    def _escape_like(s: str) -> str:
        """Python 側先 escape LIKE wildcards，順序：\\ → % → _。
        ESCAPE '\\' 子句只定義 escape 字元，不會自動處理參數——`count_videos_in_folder()`
        與 `get_by_folder_uri_prefix()` 共用同一份跳脫規則，不重複寫一次。
        """
        return (s
                .replace('\\', '\\\\')
                .replace('%', '\\%')
                .replace('_', '\\_'))

    def count_videos_in_folder(self, folder_uri_prefix: str) -> int:
        """計算「直接在此目錄下」的影片數（不含子目錄）。
        folder_uri_prefix 必須以 '/' 結尾，例如 'file:///A/'。
        """
        assert folder_uri_prefix.endswith('/'), "prefix 必須以 '/' 結尾"
        upper = folder_uri_prefix[:-1] + chr(ord('/') + 1)
        prefix_len = len(folder_uri_prefix)
        conn = self._get_connection()
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM videos
                WHERE path >= ? AND path < ?
                  AND length(path) > ?
                  AND instr(substr(path, ?), '/') = 0
                """,
                (folder_uri_prefix, upper, prefix_len, prefix_len + 1),
            ).fetchone()
            return row[0] if row else 0
        finally:
            conn.close()

    def get_by_folder_uri_prefix(self, folder_uri_prefix: str) -> List['Video']:
        """取得「直接在此目錄下」的全部影片列（不含子目錄），供 feature/122
        分集片分組使用（同資料夾候選列）。folder_uri_prefix 必須以 '/' 結尾，
        例如 'file:///A/'。與 `count_videos_in_folder()` 同構，但回傳 Video 列表
        而非 count，並確保大小寫精確比對。
        """
        assert folder_uri_prefix.endswith('/'), "prefix 必須以 '/' 結尾"
        upper = folder_uri_prefix[:-1] + chr(ord('/') + 1)
        prefix_len = len(folder_uri_prefix)
        conn = self._get_connection()
        try:
            cursor = conn.execute(
                """
                SELECT * FROM videos
                WHERE path >= ? AND path < ?
                  AND length(path) > ?
                  AND instr(substr(path, ?), '/') = 0
                """,
                (folder_uri_prefix, upper, prefix_len, prefix_len + 1),
            )
            columns = self._get_columns(conn)
            return [Video.from_row(row, columns) for row in cursor.fetchall()]
        finally:
            conn.close()

    def is_known_cover_path(self, fs_path: str) -> bool:
        """
        驗證 fs_path 是否為 DB 中某個 video 的 cover_path（防任意檔案讀取）。

        DB 主要存 file:/// URI（gallery_scanner / enricher 寫入），但 legacy migrate 路徑
        可能保留裸 FS 路徑（migrate_json_to_sqlite 未正規化）。為保留相容性，同時查兩種 key。
        走 idx_videos_cover_path index（O(log N)）。
        """
        from core.path_utils import to_file_uri
        if not fs_path:
            return False
        try:
            uri = to_file_uri(fs_path)
        except Exception:
            uri = None
        conn = self._get_connection()
        try:
            if uri is not None:
                row = conn.execute(
                    "SELECT 1 FROM videos WHERE cover_path IN (?, ?) LIMIT 1",
                    (uri, fs_path)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT 1 FROM videos WHERE cover_path = ? LIMIT 1",
                    (fs_path,)
                ).fetchone()
        finally:
            conn.close()
        return row is not None

    def is_output_dir_taken(self, output_dir: str, exclude_path: str) -> bool:
        """查詢 output_dir 是否已被別筆 source_uri（videos.path）佔用（TASK-89a-T1）。

        供 T3 判斷候選輸出夾是否需要 increment 另尋。純 SELECT，唯讀 connection
        pattern（鏡射 is_known_cover_path() / get_by_path()），不需 commit。

        Args:
            output_dir: 候選輸出夾（file:/// URI）。呼叫端須保證候選為非空路徑
                （一般 enrich/scan row 的 output_dir 恆為 ''，若誤傳空字串會匹配
                到大量一般 row，本 method 不做防呆）。
            exclude_path: 排除的 source_uri（自己那筆的 videos.path），避免跟自己比對
                （CD-89a-3「讀存原地覆蓋」情境：候選 = 自己既有值時不應誤判為佔用）。

        Returns:
            True 表示已被別筆佔用；False 表示可用（含無人持有 / 只被自己持有兩種情況）。
        """
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT 1 FROM videos WHERE output_dir = ? AND path != ? LIMIT 1",
                (output_dir, exclude_path)
            ).fetchone()
        finally:
            conn.close()
        return row is not None

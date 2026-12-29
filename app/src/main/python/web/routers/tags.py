"""
Tags API Router — /api/tags

端點：
    GET /api/tags/top — NFO tag 頻次排序（不含 user_tags），AI agent 用於跨語言同義詞候選分析
"""

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, StrictStr

from core.mobile_tags import hidden_tags, tag_key, tag_preferences
from fastapi.responses import JSONResponse

from core.database import get_connection, get_db_path, init_db
from core.i18n import get_config_locale, t as i18n_t
from core.logger import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/tags", tags=["tags"])


class HiddenTagChange(BaseModel):
    add: list[StrictStr] = Field(default_factory=list)
    remove: list[StrictStr] = Field(default_factory=list)


@router.get("/hidden")
def get_hidden():
    return tag_preferences(get_db_path())


@router.post("/hidden")
def change_hidden(change: HiddenTagChange):
    try:
        return tag_preferences(get_db_path(), change.add, change.remove)
    except ValueError:
        return JSONResponse({'success': False, 'error': 'invalid_tag'}, status_code=400)


@router.get("/top")
def get_top_tags(
    limit: int = Query(100, ge=1, le=500),
    min_count: int = Query(2, ge=1),
):
    """頻次排序 NFO tags（不含 user_tags），AI agent 可用於跨語言同義詞候選分析。"""
    try:
        db_path = get_db_path()
        # Codex P2-1: AI agent 可能在 first-run（用戶尚未跑過 scan/search）直接呼叫此端點，
        # 此時 DB 檔尚未建立 → sqlite3.connect 會新建空檔但 videos 表不存在 → OperationalError。
        # init_db() idempotent，已存在 schema 時為 no-op。
        init_db(db_path)
        hidden = hidden_tags(db_path)
        with get_connection(db_path) as conn:
            conn.create_function('show_tag', 1,
                                 lambda t: int(not hidden or tag_key(str(t)) not in hidden))
            cur = conn.cursor()

            # top N tags（套 min_count + limit）
            cur.execute(
                """
                SELECT je.value AS tag, COUNT(*) AS cnt
                FROM videos, json_each(videos.tags) AS je
                WHERE je.value IS NOT NULL AND je.value != '' AND show_tag(je.value)
                GROUP BY je.value
                HAVING cnt >= ?
                ORDER BY cnt DESC, je.value ASC
                LIMIT ?
                """,
                (min_count, limit),
            )
            items = [{"tag": row[0], "count": row[1]} for row in cur.fetchall()]

            # total unique（不套 min_count）
            cur.execute(
                """
                SELECT COUNT(DISTINCT je.value) AS total
                FROM videos, json_each(videos.tags) AS je
                WHERE je.value IS NOT NULL AND je.value != '' AND show_tag(je.value)
                """
            )
            total = cur.fetchone()[0]

        return {
            "success": True,
            "items": items,
            "total_unique_tags": total,
            "applied_min_count": min_count,
        }
    except Exception:
        logger.exception("[tags] top 查詢失敗")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "items": [],
                "total_unique_tags": 0,
                "applied_min_count": min_count,
                "error": i18n_t(
                    "runtime.api.operation_failed",
                    locale=get_config_locale(),
                ),
            },
        )

"""JavDB App 資料介面的傳輸層：簽名、網域備援、逾時、例外映射。"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any, Optional

import requests

from core.image_host_policy import proxy_verdict
from core.logger import get_logger
from core.scrapers.errors import SourceBlocked, SourceUnreachable
from core.scrapers.models import Actress, Video
from core.scrapers.utils import leading_catalogue_number, same_catalogue_number, strip_number_prefix
from . import source_health

logger = get_logger(__name__)
CHANNEL = 'javdb:api'

# JavDB App 資料介面的請求簽名參數。這組值失效時（例如站方輪替簽章），
# API 路徑會整條失敗 → search() 自動降級回 HTML，使用者無感，
# 我們靠金絲雀 A 轉紅知道。
_API_HOSTS = ("https://jdforrepam.com", "https://javdb.com")

_SIGN_PREFIX = (
    "71cf27bb3c0bcdf207b64abecddc970098c7421ee7203b9cdae54478478a199e"
    "7d5a6e1a57691123c1a931c057842fb73ba3b3c83bcd69c17ccf174081e3d8aa"
)
_SIGN_SUFFIX = "lpw6vgqzsp"

_USER_AGENT = "Dart/3.4 (dart:io)"

_SEARCH_PATH = "/api/v2/search"
_DETAIL_PATH = "/api/v4/movies/{movie_id}"
_TAGS_PATH = "/api/v1/movies/tags"

# 站方列表頁大小上限與可翻頁數上限（probe-175a (c)：page=100 回空頁）
PAGE_SIZE = 50
MAX_PAGE = 99

_TYPED_KEYS = {
    "actor": "actors",
    "series": "series",
    "director": "directors",
    "maker": "makers",
    "code": "codes",
}

_TIMEOUT = 20

_PUBLIC_PARAMS = {
    "app_channel": "official",
    "app_version": "1.9.28",
    "app_version_number": "10928",
    "platform": "android",
    "system_version": "13",
    "device_model": "Pixel 6",
    "device_name": "Pixel",
}

# 一個 process 共用一個裝置 id；寫死會讓所有安裝撞同一個 id，每次請求都換又像洗裝置。
_DEVICE_UUID = str(uuid.uuid4())


def sign(ts: int | None = None) -> str:
    """回傳 jdsignature；ts 為 None 或 <=0 時用當下 unix 時間。"""
    if ts is None or ts <= 0:
        ts = int(time.time())
    digest = hashlib.md5(f"{ts}{_SIGN_PREFIX}".encode("utf-8")).hexdigest()
    return f"{ts}.{_SIGN_SUFFIX}.{digest}"


def _success_truthy(value: Any) -> bool:
    """寬鬆判斷信封 success 為真（實測常見 int 1；也可能是 true / \"1\"）。"""
    return bool(value) and value not in (0, "0", "false", "False")


def _signed_get(host: str, path: str, params: dict, *, timeout, stream: bool = False, **proxy_kw):
    """對單一 host 發一次簽章 GET（真搜尋與「測試連線」共用同一條請求形狀）。"""
    # 每次嘗試重新簽名：簽名帶時間戳且有效期有限，主網域吃滿逾時後
    # 沿用同一份簽名，鏡像那一趟可能拿到一個已經過期的簽名。
    headers = {
        "jdsignature": sign(),
        "user-agent": _USER_AGENT,
        "accept-language": "zh-TW",
        "connection": "keep-alive",
    }
    # proxy_kw 為空時不傳 proxies（傳了會把系統代理靜默關掉）
    return requests.get(
        host + path,
        params=params,
        headers=headers,
        timeout=timeout,
        stream=stream,
        **proxy_kw,
    )


def probe_query(number: str) -> dict:
    """測試連線用的查詢參數：與真搜尋同一組公開參數。"""
    query = dict(_PUBLIC_PARAMS)
    query["device_uuid"] = _DEVICE_UUID
    query.update({"q": number, "page": "1"})
    return query


def envelope_ok(pr) -> bool:
    """Validate a complete search envelope, including the data object consumed by api_get."""
    if pr.status != 200 or not pr.body_complete:
        return False
    try:
        envelope = json.loads(pr.head)
    except (ValueError, RecursionError):
        return False
    if not isinstance(envelope, dict) or not isinstance(envelope.get('data'), dict):
        return False
    return envelope.get('success') in (True, '1', 'true', 'True')


@source_health.guarded(CHANNEL)
def api_get(path: str, params: Optional[dict] = None, proxies: Optional[dict] = None) -> dict:
    """對 javdb App API 發 GET，回傳信封裡的 data（dict）；失敗一律 raise。"""
    query = dict(_PUBLIC_PARAMS)
    query["device_uuid"] = _DEVICE_UUID
    if params:
        query.update(params)

    last_error: Optional[BaseException] = None

    for host in _API_HOSTS:
        source_health.require(CHANNEL)
        url = host + path
        try:
            # 未被 proxy policy 選中時不傳 proxies kwarg；選中才帶。
            resp = _signed_get(
                host, path, query, timeout=_TIMEOUT,
                **({"proxies": proxies} if proxies else {}),
            )
        except requests.exceptions.RequestException as e:
            last_error = SourceUnreachable(str(e))
            continue

        status = resp.status_code
        if status != 200:
            source_health.observe_response(CHANNEL, resp)
        if status in (403, 429, 503):
            logger.warning("JavDB API blocked (%s) for %s", status, url)
            raise SourceBlocked(f"JavDB API HTTP {status}", status_code=status)

        if status != 200:
            logger.warning("JavDB API non-200 for %s: %s", url, status)
            last_error = SourceUnreachable(f"non-200 {status} for {url}")
            continue

        try:
            envelope = resp.json()
        except (ValueError, requests.exceptions.JSONDecodeError):
            last_error = SourceUnreachable(f"non-json for {url}")
            continue

        source_health.observe(CHANNEL, status, envelope)
        if not isinstance(envelope, dict) or not _success_truthy(envelope.get("success")):
            action = envelope.get("action") if isinstance(envelope, dict) else None
            logger.warning("JavDB API rejected (%s) for %s", action, url)
            last_error = SourceUnreachable(f"rejected {action} for {url}")
            continue

        data = envelope.get("data")
        if not isinstance(data, dict):
            last_error = SourceUnreachable(f"data not dict for {url}")
            continue

        return data

    if last_error is not None:
        raise last_error
    raise SourceUnreachable("JavDB API unreachable")


def api_search(keyword: str, proxies: Optional[dict] = None) -> list[dict]:
    """回搜尋結果清單；查無回 []（不是錯誤，不 raise）。"""
    data = api_get(_SEARCH_PATH, {"q": keyword, "page": "1"}, **({"proxies": proxies} if proxies else {}))
    movies = data.get("movies")
    return movies if isinstance(movies, list) else []


def api_search_page(
    q: str, page: int, limit: int = PAGE_SIZE, proxies: Optional[dict] = None
) -> list[dict]:
    """無 type 的分頁關鍵字搜尋；page>MAX_PAGE 不發請求回 []；傳輸例外原樣往外丟。"""
    if page > MAX_PAGE:
        return []
    limit = max(1, min(limit, PAGE_SIZE))
    data = api_get(_SEARCH_PATH, {"q": q, "page": str(page), "limit": str(limit)}, proxies)
    movies = data.get("movies")
    return movies if isinstance(movies, list) else []


def api_search_typed(search_type: str, q: str, proxies: Optional[dict] = None) -> list[dict]:
    """依實體類型搜尋候選（只取第 1 頁）；查無回 []，傳輸例外原樣往外丟（BE-PY-03）。"""
    key = _TYPED_KEYS.get(search_type)
    if key is None:
        raise ValueError(f"unsupported search_type: {search_type!r}")
    data = api_get(_SEARCH_PATH, {"q": q, "page": "1", "type": search_type}, proxies)
    rows = data.get(key)
    return rows if isinstance(rows, list) else []


def api_list_tags(
    filter_by: str, page: int, limit: int = PAGE_SIZE, proxies: Optional[dict] = None
) -> list[dict]:
    """依 filter_by（如 ``0:a:Av2e``）取一頁作品；page>MAX_PAGE 不發請求回 []；空頁＝結束。"""
    if page > MAX_PAGE:
        return []
    limit = max(1, min(limit, PAGE_SIZE))
    data = api_get(_TAGS_PATH, {"filter_by": filter_by, "page": str(page), "limit": str(limit)}, proxies)
    movies = data.get("movies")
    return movies if isinstance(movies, list) else []


def api_movie_detail(movie_id: str, proxies: Optional[dict] = None) -> dict:
    """回詳情 movie 物件；形狀不對就 raise SourceUnreachable。"""
    data = api_get(_DETAIL_PATH.format(movie_id=movie_id), **({"proxies": proxies} if proxies else {}))
    movie = data.get("movie")
    if not isinstance(movie, dict):
        raise SourceUnreachable(f"movie detail missing for id={movie_id}")
    return movie


def _s(v: Any) -> str:
    return str(v).strip() if v is not None else ""


def _parse_rating(score: Any) -> Optional[float]:
    if score is None:
        return None
    try:
        value = float(str(score).strip())
        return value if 0 <= value <= 5 else None
    except (ValueError, TypeError):
        return None


def _parse_count(value: Any, *, minimum: int) -> Optional[int]:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        return None
    try:
        count = int(value)
        return count if count >= minimum else None
    except (ValueError, TypeError, OverflowError):
        return None


def _map_actresses(actors: Any) -> list[Actress]:
    actresses: list[Actress] = []
    for actor in actors or []:
        if not isinstance(actor, dict):
            continue
        if actor.get("gender") != 0:
            continue
        name = (actor.get("name") or "").strip()
        if name:
            actresses.append(Actress(name=name))
    return actresses


def _map_sample_images(preview_images: Any) -> list[str]:
    if not isinstance(preview_images, list):
        return []
    # 只收字串：站方若哪天在這裡塞 dict／list，Video 會拋 ValidationError 而
    # 逃出 fetch_video，破壞「只有 Video 或 None」的契約（review P3）。
    return [
        u for u in (p.get("large_url") for p in preview_images if isinstance(p, dict))
        if u and isinstance(u, str)
    ]


def to_video(detail: dict, number: str) -> Video:
    detail_id = detail.get("id")
    detail_url = f"https://javdb.com/v/{detail_id}" if detail_id else ""

    actresses = _map_actresses(detail.get("actors"))
    sample_images = _map_sample_images(detail.get("preview_images"))

    raw_tags = detail.get("tags")
    tags = [
        name
        for name in (
            str(t.get("name")).strip()
            for t in (raw_tags if isinstance(raw_tags, list) else [])
            if isinstance(t, dict) and t.get("name") is not None
        )
        if name  # strip 之後才判斷：純空白的 name 不得變成一顆空的標籤 pill（review P3）
    ]

    return Video(
        number=number,
        # 與 HTML 那條走同一支正規化（javdb.py:210）：兩條路的標題處理必須逐字相同，
        # 否則站方哪天在 title 前加上番號，只有其中一條會清掉（F4 破口，review P3）。
        title=strip_number_prefix(_s(detail.get("origin_title")) or _s(detail.get("title")), number),
        title_is_original=bool(_s(detail.get("origin_title"))),
        actresses=actresses,
        date=_s(detail.get("release_date")),
        maker=_s(detail.get("maker_name")),
        cover_url=_s(detail.get("cover_url")),
        preview_cover_url="",
        tags=tags,
        source="javdb",
        detail_url=detail_url,
        director=_s(detail.get("director_name")),
        duration=_parse_count(detail.get("duration"), minimum=1),
        label=_s(detail.get("publisher_name")),
        series=_s(detail.get("series_name")),
        sample_images=sample_images,
        preview_sample_images=[],
        rating=_parse_rating(detail.get("score")),
        votes=_parse_count(detail.get("reviews_count"), minimum=0),
        summary="",
    )


def _match_movie(movie: dict, number: str) -> bool:
    return same_catalogue_number(number, movie.get("number"))


def _assert_image_urls_proxyable(video: Video, *, resolve_dns: bool = True) -> None:
    """CD-132b-7：cover / sample 的網址必須是**圖片代理收得下**的形狀。

    問的不是「host 有沒有登記」而是 `proxy_verdict()`（review round-2 P2）。
    現況（公網規則）下會被代理拒絕的形狀：私網／本機位址的網址、非 http(s) scheme、
    非預設埠、以及 host 根本 parse 不出來的網址。公網 `http://` 與任意公網 host 現在都放行。
    放行會被拒的網址，下場是閘門過了 ⇒ **不降級**，而瀏覽器那頭是破圖；擋下來則降級 HTML，
    使用者拿到有浮水印但看得見的封面。

    空字串／None 的 cover_url 不算違規。不可代理 → ValueError（search 會降級 HTML）。
    """
    urls: list[str] = []
    if video.cover_url:
        urls.append(video.cover_url)
    urls.extend(u for u in (video.sample_images or []) if u)

    for url in urls:
        verdict = proxy_verdict(url) if resolve_dns else proxy_verdict(url, resolve_dns=False)
        if not verdict.allowed:
            raise ValueError(
                f"javdb: 圖片網址不可代理（{verdict.reason}）: "
                f"host={verdict.host or '?'} scheme={verdict.scheme or '?'}"
            )


def fetch_video(number: str, proxies: Optional[dict] = None, *, title_only: bool = False) -> Optional[Video]:
    """依番號查詢影片並映射成 Video 物件；查無或無效回傳 None。"""
    # 未選中時上游不多帶 proxies kwarg（保住既有呼叫簽名）
    _pk = {"proxies": proxies} if proxies else {}
    movies = api_search(number, **_pk)
    movie = None
    for m in movies or []:
        if isinstance(m, dict) and m.get("id") and _match_movie(m, number):
            movie = m
            break

    if not movie:
        return None

    key = str(movie["id"])
    detail = api_movie_detail(key, **_pk)
    if not isinstance(detail, dict) or not (detail.get('number') or detail.get('id')):
        return None
    if detail.get('id') and str(detail['id']) != key:
        return None
    if detail.get('number') and not _match_movie(detail, number):
        return None
    for field in ('title', 'origin_title'):
        prefix = leading_catalogue_number(_s(detail.get(field)))
        if prefix and not same_catalogue_number(number, prefix):
            return None
    if title_only:
        # Do not resolve artwork hosts, or discard the origin_title provenance.
        original = _s(detail.get("origin_title")).strip()
        return Video(
            number=number, source="javdb", title_is_original=bool(original),
            title=strip_number_prefix(original or _s(detail.get("title")), number),
        )
    video = to_video(detail, number)
    if video.title or video.cover_url:
        _assert_image_urls_proxyable(video, resolve_dns=not bool(proxies))
        return video
    return None

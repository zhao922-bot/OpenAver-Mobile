"""Public portrait collections. Only their indexes or matched profiles are read.

Image bytes are loaded lazily by the picker, and only the user's selection is
saved. The process cache stores short lists of URLs, not pages or user files.
"""
from functools import lru_cache
import json
import re
import time
import unicodedata
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from core.image_host_policy import valid_album_image
from core.proxy_policy import proxy_kwargs
from core.scrapers.actress import diagnostics


ALBUMS = {
    "life": ("cover_model", "kimino_ondo", "favorite_photos"),
    "events": ("commons",),
    "official": ("tpowers", "capsule", "cmore"),
}
FEMPASS = "https://fempass.today"
_OFFICES = {
    "tpowers": ("https://www.t-powers.co.jp/talent/", r"/talent/[^/]+/",
                ".p-talent__list-item a[href]", ".p-talent__list-name"),
    "capsule": ("https://capsule.bz/model/", r"/model/[^/]+/",
                "p.title a[href]", None),
    "cmore": ("https://www.cmore.jp/official/model.html", r"/official/model-[\w-]+\.html",
              "a.box[href]", "img[alt]"),
}
_AGENT = "OpenAver-Mobile (https://github.com/zhao922-bot/OpenAver-Mobile)"


def _get(url, *, params=None):
    with requests.get(url, params=params, headers={"User-Agent": _AGENT},
                      timeout=(5, 7), stream=True, allow_redirects=False,
                      **proxy_kwargs("actress")) as response:
        if response.status_code != 200:
            raise requests.HTTPError(response=response)
        data = bytearray()
        for part in response.iter_content(32768):
            data.extend(part)
            if len(data) > 1_500_000:
                raise ValueError("oversized index")
        return data.decode("utf-8", errors="replace")


def _name(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _subject(title):
    # Match the byline, not a substring in the article or its related links.
    title = _name(title)
    for pattern in (r"covermodelvol\.\d+(.+?)「.*", r"君の温度第\d+回(.+)",
                    r"スマホの中身を覗き見!【(.+?)編】"):
        match = re.fullmatch(pattern, title)
        if match:
            return match[1]
    return ""


def _photo(source, url, page, thumb=None):
    full = url.split("?", 1)[0]
    small = (thumb or full).split("?", 1)[0]
    if not valid_album_image(full, source):
        return None
    return {"source": source, "full_url": full, "page_url": page,
            "thumb_url": small if valid_album_image(small, source) else full}


def _unique(rows):
    return list({row["full_url"]: row for row in rows if row}.values())


def _is_landscape(row):
    match = re.search(r"-(\d+)x(\d+)\.\w+$", row["full_url"])
    return bool(match and int(match[1]) > int(match[2]))


def magazine_photos(html, article, names):
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("article h1.article__heading")
    if not heading or _subject(heading.get_text(strip=True)) not in {_name(n) for n in names}:
        return []
    page = f"{FEMPASS}/article/{article}"
    rows = []
    for link in soup.select("article a[href]"):
        if not re.fullmatch(re.escape(page) + r"/photo/\d+/?", urljoin(page, link["href"])):
            continue
        image = link.select_one("img[src]")
        if image:
            rows.append(_photo("fempass", urljoin(page, image["src"]), page))
    return sorted(_unique(rows), key=_is_landscape)


def _profile_link(index, href, pattern):
    url = urljoin(index, href)
    parsed = urlsplit(url)
    if (parsed.scheme == "https" and parsed.netloc == urlsplit(index).netloc
            and not parsed.query and not parsed.fragment and re.fullmatch(pattern, parsed.path)
            and not re.search(r"[%]2[fFeE]|\\|\.\.", parsed.path, re.I)):
        return url
    return None


@lru_cache(maxsize=16)
def _index(source, epoch):
    magazine = source in ALBUMS["life"]
    if magazine:
        page = f"{FEMPASS}/series/{source}"
        pattern, selector, label = r"/article/\d+", "a.c-card[href]", ".c-card__heading"
    else:
        page, pattern, selector, label = _OFFICES[source]
    html = _get(page)
    soup = BeautifulSoup(html, "html.parser")
    profiles = []
    for link in soup.select(selector):
        match = link.select_one(label) if label else link
        if not match:
            continue
        title = match.get("alt") or match.get_text(strip=True)
        name = _subject(title) if magazine else _name(title)
        profile = _profile_link(page, link["href"], pattern)
        if name and profile:
            profiles.append((name, profile))
    if not profiles:
        diagnostics.page(html)
        raise ValueError("no profile cards")
    return tuple(dict.fromkeys(profiles))


def _office_photos(source, page, names):
    soup = BeautifulSoup(_get(page), "html.parser")
    header, selector = {
        "tpowers": ("h1.p-talent-detail__name-pc", ".p-talent-detail__vis-slider-img[style]"),
        "capsule": ("h1.model-name .name", ".model-image.pc-elem img[src]"),
        "cmore": ("main h1", "main .block-item_media-large img[src], main .eyecatch-page img[src]"),
    }[source]
    if not any(_name(h.get_text(strip=True)) in names for h in soup.select(header)):
        return []
    rows = []
    for node in soup.select(selector):
        if source == "tpowers":
            match = re.search(r"""url\(\s*['"]?([^'")]+)['"]?\s*\)""", node["style"])
            if not match:
                continue
            src = match[1]
        else:
            src = node["src"]
        rows.append(_photo(source, urljoin(page, src), page))
    return _unique(rows)


def _claims(item, key):
    for claim in item.get("claims", {}).get(key, []):
        if claim.get("rank") != "deprecated":
            yield claim.get("mainsnak", {}).get("datavalue", {}).get("value")


def _wiki_api(host, **params):
    data = json.loads(_get(f"https://{host}/w/api.php", params={"format": "json", **params}))
    if "error" in data:
        raise ValueError("wiki API error")
    return data


def _commons_category(name):
    if not name or len(name) > 120 or "|" in name:
        return None
    data = _wiki_api("ja.wikipedia.org", action="query", formatversion=2,
                     prop="pageprops", titles=name, redirects=1)
    page, = data.get("query", {}).get("pages") or [{}]
    props = page.get("pageprops", {})
    qid = props.get("wikibase_item", "")
    if "disambiguation" in props or not re.fullmatch(r"Q[0-9]+", qid):
        return None
    item = _wiki_api("www.wikidata.org", action="wbgetentities", ids=qid,
                     props="claims|sitelinks", sitefilter="commonswiki").get("entities", {}).get(qid, {})
    if not any(isinstance(v, dict) and v.get("id") == "Q5" for v in _claims(item, "P31")):
        return None
    title = item.get("sitelinks", {}).get("commonswiki", {}).get("title", "")
    if title.startswith("Category:"):
        return title
    category = next((v for v in _claims(item, "P373") if isinstance(v, str) and v), None)
    return f"Category:{category}" if category else None


def _commons_photos(names):
    category = next((category for name in names[:2] if (category := _commons_category(name))), None)
    if not category:
        return []
    data = _wiki_api("commons.wikimedia.org", action="query", formatversion=2,
                     generator="categorymembers", gcmtitle=category, gcmtype="file",
                     gcmlimit=50, prop="imageinfo", iiprop="url|size|mime", iiurlwidth=330)
    rows = []
    for page in data.get("query", {}).get("pages", []):
        title = page.get("title", "").replace("_", " ")
        if re.search(r"\b(?:and|with|group|logo|signature|fans?)\b|[&＆]|集合写真|サイン", title, re.I):
            continue
        info = (page.get("imageinfo") or [{}])[0]
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        w, h = info.get("width", 0), info.get("height", 0)
        if min(w, h) < 250 or w > 1.8 * h:
            continue
        thumb = info.get("thumburl", "")
        full = info.get("responsiveUrls", {}).get("2")
        if not full:
            full = info.get("url") if info.get("size", 0) <= 8_000_000 else thumb
        page_url = info.get("descriptionurl", "")
        if not page_url.startswith("https://commons.wikimedia.org/wiki/File:") or not full:
            continue
        photo = _photo("commons", full, page_url, thumb)
        if photo:
            rows.append((w > h, photo))
    return _unique(row for _, row in sorted(rows, key=lambda pair: pair[0]))


@lru_cache(maxsize=96)
def _fetch(source, names, epoch):
    if source == "commons":
        return _commons_photos(names)
    normalized = {_name(n) for n in names}
    rows = []
    for subject, page in _index(source, epoch):
        if subject not in normalized:
            continue
        if source in ALBUMS["life"]:
            rows.extend(magazine_photos(_get(page), page.rsplit("/", 1)[1], names))
        else:
            rows.extend(_office_photos(source, page, normalized))
        if len(rows) >= 48:
            break
    return _unique(rows)


def fetch(source, names):
    """Only active selections trigger a lookup. Failed requests are not cached."""
    if source not in ALBUMS["life"] and source not in ALBUMS["official"] and source != "commons":
        raise ValueError("unknown album")
    return _fetch(source, tuple(names), int(time.monotonic() // 1800))


@lru_cache(maxsize=16)
def _article(article, names, epoch):
    page = f"{FEMPASS}/article/{article}"
    return magazine_photos(_get(page), article, names)


def fetch_article(article, names):
    if not re.fullmatch(r"[0-9]{1,9}", article):
        raise ValueError("invalid article")
    return _article(article, tuple(names), int(time.monotonic() // 1800))


def clear_cache():
    _article.cache_clear()
    _index.cache_clear()
    _fetch.cache_clear()

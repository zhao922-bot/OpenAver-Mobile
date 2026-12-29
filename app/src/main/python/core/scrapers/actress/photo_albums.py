"""Public portrait collections. Only their indexes or matched profiles are read.

Image bytes are loaded lazily by the picker, and only the user's selection is
saved. The process cache stores short lists of URLs, not pages or user files.
"""
from functools import lru_cache
import json
import re
import time
from threading import Lock
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

from core.image_host_policy import PORTRAIT_FOLDERS, valid_album_image
from core.scrapers.actress.fempass_archive import ARCHIVE
from core.proxy_policy import proxy_kwargs
from core.scrapers.actress import diagnostics


ALBUMS = {
    "life": (*ARCHIVE, "studio"),
    "events": ("commons",),
    "official": ("tpowers", "capsule", "cmore", "mines", "light", "linx", "so", "agency"),
}
FEMPASS = "https://fempass.today"
_CATALOG = "https://raw.githubusercontent.com/gfriends/gfriends/master/Filetree.json"
_catalog_lock = Lock()
_OFFICES = {
    "mines": ("https://mines-pro.jp/model/", r"/model/\d+",
              'a[href^="/model/"]', "h4.name"),
    "light": ("https://lightpro.jp/talent/", r"/talent/[\w-]+\.html",
              'a[href*="talent/"]', ".name .main"),
    "linx": ("https://linx.live/model/", r"/model/[\w-]+/",
             'a[href^="/model/"]', ".name"),
    "so": ("https://so-agent.jp/", r"/model/[\w-]+/",
           'a[href*="model/"]', ".sec_top_model_name"),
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
                      timeout=(7, 12) if url == _CATALOG else (5, 7), stream=True, allow_redirects=False,
                      **proxy_kwargs("actress")) as response:
        if response.status_code != 200:
            raise requests.HTTPError(response=response)
        data = bytearray()
        for part in response.iter_content(32768):
            data.extend(part)
            if len(data) > (10_000_000 if url == _CATALOG else 1_500_000):
                raise ValueError("oversized index")
        return data.decode("utf-8", errors="replace")


def _name(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _subject(title):
    # Match the byline, not a substring in the article or its related links.
    title = _name(title)
    for pattern in (r"covermodelvol\.\d+(.+?)「.*", r"君の温度第\d+回(.+)",
                    r"スマホの中身を覗き見!【(.+?)編】",
                    r"#古着女子vol\.\d+(.+?)【[^】]+】", r"makemeup!vol\.\d+(.+)",
                    r"mybestcoordinates#\d+(.+?)\((?:前|後)編\)", r"とられち(.+)"):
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


_UNRELATED = re.compile(
    r"(?:^|[\W_])(?:staff|press|hostess|security|photographer|interviewer|crew|manager|"
    r"logo|autograph|sign(?:ature)?|poster|banner|badge|bus|product|merchandise|"
    r"goods|ticket|microphones?|equipment|mascot|venue|cosplay|fans?|group)(?:[\W_]|$)"
    r"|スタッフ|司会者|カメラマン|集合写真|サイン(?:会以外)?色紙|グッズ|ロゴ|ポスター|"
    r"工作人員|工作人员|主持人|工作證|海報|签名|簽名|立牌|バス広告|周邊商品", re.I,
)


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
            label = " ".join((image.get("alt", ""), image.get("title", ""),
                              unquote(urlsplit(image["src"]).path.rsplit("/", 1)[-1])))
            if not _UNRELATED.search(label):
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
    magazine = source in ARCHIVE
    if magazine:
        page = f"{FEMPASS}/tag/gallery" if source == "style" else f"{FEMPASS}/series/{source}"
        pattern, selector, label = r"/article/\d+", "a.c-card[href]", ".c-card__heading"
    else:
        page, pattern, selector, label = _OFFICES[source]
    html = _get(page)
    soup = BeautifulSoup(html, "html.parser")
    profiles = []
    if source == "capsule":
        # Follow only successive directory pages at the original origin.
        # Never request an arbitrary link found on a remote profile.
        current = soup
        for number in range(2, 6):
            target = f"{page}page/{number}/"
            if not any(urljoin(page, a["href"]) == target for a in current.select("a[href], link[rel=next][href]")):
                break
            try:
                current = BeautifulSoup(_get(target), "html.parser")
            except requests.RequestException as exc:
                diagnostics.network(exc)
                break
            for card in current.select("p.title"):
                soup.append(card)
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
        "mines": ("h1.profileName_name", ".profilePhoto img[src]"),
        "light": ("h2.name_main", ".photo img[src]"),
        "linx": (".model_prof h1.lv01 p", ".model_prof figure img[src]"),
        "so": (".sec_prf_txt_name", ".sec_prf_imgbox_img img[src]"),
        "tpowers": ("h1.p-talent-detail__name-pc", ".p-talent-detail__vis-slider-img[style]"),
        "capsule": ("h1.model-name .name", ".model-image.pc-elem img[src]"),
        "cmore": ("main h1", "main .block-item_media-large img[src], main .eyecatch-page img[src]"),
    }[source]
    if source == "linx":
        for english in soup.select(".model_prof h1.lv01 p span.en"):
            english.decompose()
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


def _commons_person(name):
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
                     props="claims|sitelinks|labels", languages="en|ja",
                     sitefilter="commonswiki").get("entities", {}).get(qid, {})
    if not any(isinstance(v, dict) and v.get("id") == "Q5" for v in _claims(item, "P31")):
        return None
    title = item.get("sitelinks", {}).get("commonswiki", {}).get("title", "")
    if not title.startswith("Category:"):
        category = next((v for v in _claims(item, "P373") if isinstance(v, str) and v), None)
        title = f"Category:{category}" if category else ""
    labels = [v["value"] for v in item.get("labels", {}).values() if v.get("value")]
    return qid, title, labels


def _mentions(text, spellings):
    folded = unicodedata.normalize("NFKC", text).casefold().replace("_", " ")
    for raw in spellings:
        words = unicodedata.normalize("NFKC", raw).casefold().split()
        if not words:
            continue
        if all(word.isascii() for word in words):
            if len("".join(words)) < 4:
                continue
            for order in (words, words[::-1]):
                pattern = r"[ .-]*".join(map(re.escape, order))
                if re.search(r"(?<![a-z])" + pattern + r"(?![a-z])", folded):
                    return True
        elif len("".join(words)) >= 2 and "".join(words) in _name(folded):
            return True
    return False


def _depictions(pages):
    ids = ["M" + str(p["pageid"]) for p in pages if isinstance(p.get("pageid"), int)]
    if not ids:
        return {}
    try:
        entities = _wiki_api("commons.wikimedia.org", action="wbgetentities",
                             ids="|".join(ids[:50]), props="claims").get("entities", {})
    except (ValueError, requests.RequestException):
        return {}
    return {mid: {v["id"] for v in _claims({"claims": entity.get("statements", {})}, "P180")
                  if isinstance(v, dict) and v.get("id")}
            for mid, entity in entities.items()}


def _event_photo(page, depicted, person, spellings):
    title = page.get("title", "").replace("_", " ")
    if (_UNRELATED.search(title) or re.search(
            r"\b(?:and|with|group|hosts?|mc)\b|[&＆]|集合写真|サイン|合照|合影", title, re.I)):
        return None
    if depicted and person not in depicted:
        return None
    info = (page.get("imageinfo") or [{}])[0]
    if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
        return None
    w, h = info.get("width", 0), info.get("height", 0)
    if min(w, h) < 250 or w > 1.8 * h:
        return None
    thumb = info.get("thumburl", "")
    full = info.get("responsiveUrls", {}).get("2")
    if not full:
        full = info.get("url") if info.get("size", 0) <= 8_000_000 else thumb
    link = info.get("descriptionurl", "")
    if not link.startswith("https://commons.wikimedia.org/wiki/File:") or not full:
        return None
    photo = _photo("commons", full, link, thumb)
    if not photo:
        return None
    # A category can also contain venue staff, props or audience members.
    confirmed = person in depicted
    if len(depicted) > 1 or (not confirmed and not _mentions(title, spellings)):
        photo["uncertain"] = True
    return (bool(photo.get("uncertain")), not confirmed, w > h), photo


def _commons_photos(names):
    found = next((info for n in names[:5] if (info := _commons_person(n))), None)
    if not found:
        return []
    person, category, labels = found
    spellings = [*names, *labels, category.removeprefix("Category:")]
    rows = []
    seen = set()
    # Read only single-person subcategories. Never follow a general event.
    queue = [(category, {})]
    start = time.monotonic()
    while queue and len(seen) < 5 and time.monotonic() - start < 17:
        title, cursor = queue.pop(0)
        key = title, cursor.get("gcmcontinue", "")
        if key in seen:
            continue
        seen.add(key)
        if title:
            query = dict(generator="categorymembers", gcmtitle=title, gcmtype="file|subcat",
                         gcmlimit=50, **cursor)
        else:
            query = dict(generator="search", gsrnamespace=6, gsrlimit=50,
                         gsrsearch=f"haswbstatement:P180={person}")
        try:
            data = _wiki_api("commons.wikimedia.org", action="query", formatversion=2,
                             prop="imageinfo", iiprop="url|size|mime", iiurlwidth=330, **query)
        except (ValueError, requests.RequestException):
            if rows:
                break
            raise
        pages = data.get("query", {}).get("pages", [])
        if title == category and title:
            cursor = data.get("continue", {})
            if "gcmcontinue" in cursor:
                queue.append((title, {k: cursor[k] for k in ("gcmcontinue", "continue") if k in cursor}))
            for page in pages:
                sub = page.get("title", "")
                if (page.get("ns") == 14 and sub.startswith("Category:") and sub != category
                        and _mentions(sub, spellings) and not _UNRELATED.search(sub)
                        and not re.search(r"\b(?:and|with)\b|[＆&]", sub, re.I)):
                    queue.append((sub, {}))
        files = [p for p in pages if p.get("imageinfo")]
        info = _depictions(files)
        for page in files:
            depicted = info.get("M" + str(page.get("pageid")), set())
            result = _event_photo(page, depicted, person, spellings)
            if result:
                rows.append(result)
    return _unique(row for _, row in sorted(rows, key=lambda pair: pair[0]))


@lru_cache(maxsize=1)
def _catalog(day):
    # Keep only the approved subsets of the public filename index. Never
    # request individual files to guess whether an actress has a portrait.
    folders = json.loads(_get(_CATALOG))["Content"]
    by_name = {}
    for source, allowed in PORTRAIT_FOLDERS.items():
        for folder in allowed:
            for original, path in folders.get(folder, {}).items():
                if not isinstance(path, str) or not re.fullmatch(r"[^/\\?#%]{1,180}\.jpg", original):
                    continue
                filename = path.split("?", 1)[0]
                if filename not in (original, "AI-Fix-" + original):
                    continue
                key = (source, _name(original[:-4]))
                by_name.setdefault(key, []).append((folder, filename))
    if not by_name:
        raise ValueError("unrecognized portrait index")
    return by_name


def _catalog_photos(source, names):
    with _catalog_lock:
        index = _catalog(int(time.monotonic() // 86400))
    rows = []
    for name in names:
        for folder, filename in index.get((source, _name(name)), ()):
            url = _CATALOG.rsplit("/", 1)[0] + "/Content/" + folder + "/" + quote(filename, safe="")
            image = _photo(source, url, "https://github.com/gfriends/gfriends")
            if image:
                image["collection"] = folder.split("-", 1)[1]
                rows.append(image)
    return _unique(rows)


def _magazine(source, names, epoch):
    normalized = {_name(n) for n in names}
    # Known article numbers work when old page links disappear or an index
    # goes offline. They never override the independently verified headline.
    ids = [str(i) for n, entries in ARCHIVE[source].items() if _name(n) in normalized for i in entries]
    error = None
    try:
        ids.extend(url.rsplit("/", 1)[1] for n, url in _index(source, epoch) if n in normalized)
    except (requests.RequestException, ValueError) as exc:
        error = exc
        if not ids:
            raise
    rows = []
    for article in list(dict.fromkeys(ids))[:4]:
        try:
            rows.extend(_article(article, names, epoch))
        except (requests.RequestException, ValueError) as exc:
            error = exc
            if getattr(getattr(exc, "response", None), "status_code", 0) in (403, 429):
                break
        if len(rows) >= 48:
            break
    if not rows and error:
        raise error
    return _unique(rows)


@lru_cache(maxsize=128)
def _fetch(source, names, epoch):
    if source == "commons":
        return _commons_photos(names)
    if source in PORTRAIT_FOLDERS:
        return _catalog_photos(source, names)
    if source in ARCHIVE:
        return _magazine(source, names, epoch)
    normalized = {_name(n) for n in names}
    rows = []
    for subject, page in _index(source, epoch):
        if subject in normalized:
            rows.extend(_office_photos(source, page, normalized))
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
    _catalog.cache_clear()
    _article.cache_clear()
    _index.cache_clear()
    _fetch.cache_clear()

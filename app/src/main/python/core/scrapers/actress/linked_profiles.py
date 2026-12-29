"""Cross-language lookups only for the card opened by the user.

The page, profession and language links must belong to the same person.
Suggestions are not instructions to regroup or rename anyone in the library.
"""
from datetime import date
import re
import unicodedata
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

from bs4 import BeautifulSoup

from core.scrapers.actress import photo_albums as wiki


def _ids(item, key):
    return {v.get("id") for v in wiki._claims(item, key) if isinstance(v, dict)}


def _title(value):
    title = re.sub(r"\s*[（(][^()（）]+[)）]$", "", value or "").strip()
    if 1 <= len(title) <= 80 and not re.search(r"[/\\|:#?@\x00-\x1f]", title):
        return title
    return ""


def resolve(name):
    """Use title conversion and exact redirects, never fuzzy name search."""
    title = _title(unicodedata.normalize("NFKC", name))
    if re.search(r"[\u3040-\u30ff]", title):
        lang = "ja"
    elif re.search(r"[\u3400-\u9fff]", title):
        lang = "zh"
    elif re.fullmatch(r"[A-Za-z'-]+(?: [A-Za-z'-]+){1,3}", title):
        lang = "en"
    else:
        return None
    params = {"prop": "pageprops"}
    if lang == "zh":
        params.update(prop="pageprops|langlinks", lllang="ja", lllimit=1)
    try:
        data = wiki._wiki_api(f"{lang}.wikipedia.org", action="query", formatversion=2,
                              titles=title, redirects=1, converttitles=1, **params)
    except (requests.RequestException, TimeoutError, ValueError):
        if lang == "zh":
            fallback = _linked_article(title, name)
            if fallback:
                return fallback
        raise
    pages = data.get("query", {}).get("pages", [])
    if len(pages) != 1 or pages[0].get("ns", 0) != 0:
        return None
    props = pages[0].get("pageprops", {})
    qid = props.get("wikibase_item", "")
    if "disambiguation" in props or not re.fullmatch(r"Q[0-9]+", qid):
        return None
    try:
        item = wiki._wiki_api("www.wikidata.org", action="wbgetentities", ids=qid,
                              props="claims|labels|sitelinks", languages="ja|zh|en",
                              sitefilter="jawiki|zhwiki").get("entities", {}).get(qid, {})
    except (requests.RequestException, TimeoutError, ValueError):
        if lang == "zh":
            page = pages[0]
            ja = next((_title(v.get("title")) for v in page.get("langlinks", [])
                       if v.get("lang") == "ja"), "")
            fallback = _linked_article(page.get("title", title), name, ja)
            if fallback:
                return fallback
        raise
    if "Q5" not in _ids(item, "P31") or not _ids(item, "P106") & {"Q1079215", "Q488111"}:
        return None

    sites = item.get("sitelinks", {})
    labels = item.get("labels", {})
    jp = _title(sites.get("jawiki", {}).get("title"))
    label = _title(labels.get("ja", {}).get("value"))
    zh = sites.get("zhwiki", {}).get("title", "")
    en = _title(labels.get("en", {}).get("value"))
    fields = {}
    if en and en.isascii():
        fields["name_en"] = en
    for stamp in wiki._claims(item, "P569"):
        if not isinstance(stamp, dict) or stamp.get("precision") != 11:
            continue
        try:
            birth = date.fromisoformat(stamp["time"][1:11])
        except (KeyError, TypeError, ValueError):
            continue
        if 1900 <= birth.year <= date.today().year:
            fields["birth"] = birth.isoformat()
            break
    names = list(dict.fromkeys(n for n in (jp, label, _title(zh)) if n and n != name))
    return {"query": jp or label or name, "names": names, "zh": zh, "fields": fields}


def _article(title):
    url = "https://zh.wikipedia.org/wiki/" + quote(title, safe="")
    try:
        return title, wiki._get(url)
    except requests.HTTPError as exc:
        # Chinese variant conversion can be a 301. Resolve a single same-wiki
        # title and rebuild its URL instead of following arbitrary redirects.
        if exc.response is None or exc.response.status_code not in (301, 302, 307, 308):
            raise
        dest = urlsplit(urljoin(url, exc.response.headers.get("location", "")))
        new_title = unquote(dest.path[6:]).replace("_", " ")
        if (dest.scheme != "https" or dest.netloc != "zh.wikipedia.org" or
                not dest.path.startswith("/wiki/") or dest.query or dest.fragment or
                not _title(new_title) or new_title == title):
            raise
        return new_title, wiki._get("https://zh.wikipedia.org/wiki/" + quote(new_title, safe=""))


def _linked_article(title, name, expected=""):
    """Only fall back on transport errors, never contradict a known occupation."""
    if not _title(title):
        return None
    title, html = _article(title)
    soup = BeautifulSoup(html, "html.parser")
    if not any(t.get_text(strip=True) in ("AV女優", "AV女优")
               for t in soup.select("table.infobox th.role")):
        return None
    for link in soup.select('link[hreflang="ja"][href], a.interlanguage-link-target[hreflang="ja"][href]'):
        url = urlsplit(link["href"])
        if url.scheme != "https" or url.netloc != "ja.wikipedia.org" or not url.path.startswith("/wiki/"):
            continue
        jp = _title(unquote(url.path[6:]).replace("_", " "))
        if not jp or (expected and expected != jp):
            continue
        names = list(dict.fromkeys(n for n in (jp, _title(title)) if n and n != name))
        return {"query": jp, "names": names, "zh": title, "fields": {},
                "article_fields": _metrics(soup) or {}}
    return None


def chinese_profile(title):
    """Read metric values from the linked article, ignoring imperial conversions."""
    if not _title(title):
        return None
    title, html = _article(title)
    return _metrics(BeautifulSoup(html, "html.parser"))


def _metrics(soup):
    fields = {}
    for row in soup.select("table.infobox tr"):
        header, cell = row.find("th", recursive=False), row.find("td", recursive=False)
        if not header or not cell or cell.find("table"):
            continue
        label = header.get_text(strip=True)
        value = unicodedata.normalize("NFKC", cell.get_text(" ", strip=True))
        if label.startswith("身高"):
            m = re.match(r"([12]\d\d)\s*(?:厘米|公分|cm)", value, re.I)
            if m and 100 <= int(m[1]) <= 220:
                fields.setdefault("height", m[1] + "cm")
        elif label in ("三圍", "三围"):
            m = re.match(r"(\d{2,3})\s*[-–/]\s*(\d{2,3})\s*[-–/]\s*(\d{2,3})\s*(?:厘米|公分|cm)", value, re.I)
            if m and all(40 <= int(n) <= 150 for n in m.groups()):
                for key, number in zip(("bust", "waist", "hip"), m.groups(), strict=True):
                    fields.setdefault(key, number + "cm")
        elif label == "罩杯" and re.fullmatch(r"[A-Z](?:杯)?", value):
            fields["cup"] = value[0]
    return fields or None

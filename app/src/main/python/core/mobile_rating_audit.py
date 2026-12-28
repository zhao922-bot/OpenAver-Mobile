"""Read-only inspection of historical OpenAver movie NFO ratings."""

from __future__ import annotations

import os
import re
import stat
import time
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from core.config import STEM_IMAGE_MODES, iter_gallery_sources
from core.data_root import get_data_root
from core.path_utils import file_uri_to_server_path, uri_to_local_fs_path
from core.scrapers.utils import SOURCE_NAMES

MAX_NFO_BYTES = 2 * 1024 * 1024
_NFO = re.compile(r"\.nfo(?:(?: \((?:[1-9]|[12][0-9]|3[0-2])\))?\.xml)?\Z", re.I)
_SCORE = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,12})?")
_FLAGS = (os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
          | getattr(os, "O_NONBLOCK", 0))


def _site(movie):
    # A website is evidence about the NFO's page, not proof of which scraper
    # filled a missing rating. A single-hit JavLibrary result may have no URL.
    websites = movie.findall("website")
    if len(websites) != 1 or len(websites[0]):
        return "unknown"
    raw = (websites[0].text or "").strip()
    if not raw or len(raw) > 2048 or re.search(r"[\s\\\x00-\x1f]", raw):
        return "unknown"
    try:
        url = urlsplit(raw)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.port not in (None, 80 if url.scheme == "http" else 443)):
            return "unknown"
    except ValueError:
        return "unknown"
    if url.hostname not in ("www.javlibrary.com", "javlibrary.com"):
        return "other_site"
    if (re.fullmatch(r"/(?:(?:ja|en|cn|tw|ko)/)?", url.path)
            and re.fullmatch(r"v=[a-zA-Z0-9_-]+", url.query)):
        return "javlibrary_site"
    return "unknown"


def _finding(raw):
    # Only the flat movie/rating field uses OpenAver's ten-point scale.
    # Never read userrating or infer a scale from third-party ratings tables.
    if b"\x00" in raw or b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("Unsupported XML")
    movie = ET.fromstring(raw)
    if movie.tag != "movie":
        return None
    ratings = movie.findall("rating")
    if not ratings:
        return None
    if len(ratings) != 1 or len(ratings[0]):
        raise ValueError("Ambiguous rating")
    rating = ratings[0]
    score = (rating.text or "").strip()
    if not _SCORE.fullmatch(score) or not re.fullmatch(r"10(?:\.0+)?", rating.get("max", "10")):
        raise ValueError("Unsupported rating or scale")
    labels = {rating.get(attr, "").strip().casefold() for attr in ("name", "source")} - {""}
    if len(labels) > 1 or set(rating.attrib) - {"name", "source", "max"}:
        raise ValueError("Ambiguous source")
    if labels == {"javlibrary"}:
        source = "javlibrary"
    elif labels:
        # A known site label takes precedence over the NFO's page. Unknown
        # labels may describe a personal rating and must stay out of the report.
        if not labels.issubset(SOURCE_NAMES):
            return None
        source = "other"
    else:
        source = _site(movie)
    if Decimal(score) > 10:
        kind = "over_limit"
    elif source in ("javlibrary", "javlibrary_site"):
        kind = "uncertain"
    else:
        return None
    return {"rating": score, "kind": kind, "source": source}


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _local_root(value, mappings):
    # Reject UNC paths before any filesystem calls, including encoded file URIs.
    raw = file_uri_to_server_path(value)
    if raw.replace("\\", "/").startswith("//") or ".." in Path(raw).parts:
        raise ValueError("Non-local path")
    path = Path(uri_to_local_fs_path(value, mappings))
    if (not path.is_absolute() or path == path.parent or ".." in path.parts
            or str(path).replace("\\", "/").startswith("//")):
        raise ValueError("Invalid library root")
    for folder in (*reversed(path.parents), path):
        if _linked(folder.lstat()):
            raise ValueError("Linked root")
    if not path.is_dir():
        raise ValueError("Missing root")
    return path


def _roots(config, counts, should_cancel):
    gallery = config.get("gallery") or {}
    mappings = gallery.get("path_mappings") or {}
    manager = (config.get("scraper") or {}).get("external_manager")
    roots = set()
    for source in iter_gallery_sources(gallery):
        if should_cancel():
            break
        try:
            roots.add(_local_root(source.path, mappings))
            if source.readonly:
                if manager in STEM_IMAGE_MODES:
                    if source.output_path:
                        roots.add(_local_root(source.output_path, mappings))
                else:
                    # resolve_output_root() calls get_db_path() which can mkdir.
                    from core.readonly_paths import _derive_source_name
                    output = get_data_root() / "lib" / _derive_source_name(source.path)
                    try:
                        roots.add(_local_root(str(output), mappings))
                    except FileNotFoundError:
                        pass
        except (OSError, ValueError, RuntimeError):
            counts["skipped"] += 1
    return [root for root in roots if roots.isdisjoint(root.parents)]


def _inspect(path):
    info = path.lstat()
    if (_linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or not 0 < info.st_size <= MAX_NFO_BYTES or path.resolve(strict=True) != path):
        raise ValueError("Unsafe NFO")
    with os.fdopen(os.open(path, _FLAGS), "rb") as stream:
        current = os.fstat(stream.fileno())
        if (not os.path.samestat(info, current) or current.st_size != info.st_size
                or current.st_nlink != 1 or current.st_mtime_ns != info.st_mtime_ns):
            raise ValueError("NFO changed")
        raw = stream.read(info.st_size + 1)
        if len(raw) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError("NFO changed during read")
    return _finding(raw)


def audit_ratings(config, should_cancel=lambda: False):
    """Stream batches without building an index, writing files or querying sites."""
    if should_cancel():
        return
    counts = {"checked": 0, "skipped": 0, "over_limit": 0, "uncertain": 0}
    roots = _roots(config, counts, should_cancel)
    counts["folders"] = len(roots)
    pending = []
    last = time.monotonic()
    for root in roots:
        stack = [root]
        while stack:
            if should_cancel():
                return
            folder = stack.pop()
            try:
                if _linked(folder.lstat()) or folder.resolve(strict=True) != folder:
                    raise ValueError("Linked directory")
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if should_cancel():
                            return
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif _NFO.search(entry.name):
                                path = Path(entry.path)
                                finding = _inspect(path)
                                counts["checked"] += 1
                                if finding:
                                    counts[finding["kind"]] += 1
                                    pending.append(dict(finding, path=path.relative_to(root.parent).as_posix()))
                        except (OSError, ValueError, RuntimeError, LookupError, ET.ParseError):
                            counts["skipped"] += 1
                        if len(pending) >= 64 or time.monotonic() - last >= 0.25:
                            yield {"type": "progress", **counts, "items": pending}
                            pending = []
                            last = time.monotonic()
            except (OSError, ValueError, RuntimeError):
                counts["skipped"] += 1
    if not should_cancel():
        yield {"type": "done", **counts, "items": pending}

"""Private download journal recovery and bounded checks of published files."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from core import mobile_remux
from core.mobile_transfer import DEFAULTS, DownloadError, settings
from core.video_extensions import SAFE_PROXY_EXTENSIONS

_SAMPLE = 16 * 1024


def file_stamp(path: Path) -> dict:
    """Detect stale retries without hashing a multi-GB movie on every resume."""
    if path.is_symlink() or not path.is_file():
        raise DownloadError("saved_changed")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        size = before.st_size
        if size <= 0:
            raise DownloadError("saved_changed")
        for offset in sorted({0, max(0, (size - _SAMPLE) // 2), max(0, size - _SAMPLE)}):
            stream.seek(offset)
            chunk = stream.read(_SAMPLE)
            if len(chunk) != min(_SAMPLE, size - offset):
                raise DownloadError("saved_changed")
            digest.update(chunk)
        after = path.stat(follow_symlinks=False)
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns):
            raise DownloadError("saved_changed")
    return {"size": size, "mtime_ns": before.st_mtime_ns, "sample": digest.hexdigest()}


def atomic_snapshot(target, data):
    stage = target.with_name(target.name + ".tmp")
    with stage.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stage, target)


def _valid_item(item):
    if not isinstance(item, dict) or not all(
        isinstance(item.get(k), str) for k in ("id", "name", "root", "state", "ext")
    ):
        return False
    if (not re.fullmatch(r"[a-f0-9]{32}", item["id"])
            or item["state"] not in {"queued", "running", "indexing", "pausing", "removing",
                                     "paused", "failed", "unindexed", "done"}
            or (item["ext"] and item["ext"] not in SAFE_PROXY_EXTENSIONS)
            or item.get("hls_ext") not in (None, "", ".ts", ".mp4")
            or item.get("hls_format", "auto") not in ("auto", "ts", "mp4", "mkv")):
        return False
    if item.get("mux_id") and not re.fullmatch("[0-9a-f]{32}", str(item["mux_id"])):
        return False
    for key in ("url", "error", "path", "validator", "folder_name", "network_reason", "cipher"):
        if not isinstance(item.get(key, ""), str):
            return False
    for key in ("received", "total", "hls_size", "retries", "space_required", "space_free",
                "segments_total", "segments_done"):
        if type(item.get(key, 0)) is not int or not 0 <= item.get(key, 0) < 2**63:
            return False
    try:
        urlsplit(item.get("url", ""))
    except ValueError:
        return False
    for key in ("pending_stamp", "file_stamp"):
        if key not in item:
            continue
        stamp = item[key]
        if (not isinstance(stamp, dict) or type(stamp.get("size")) is not int
                or not 0 < stamp["size"] < 2**63 or type(stamp.get("mtime_ns")) is not int
                or not isinstance(stamp.get("sample"), str)
                or not re.fullmatch("[0-9a-f]{64}", stamp["sample"])):
            return False
    if not all(isinstance(item.get(k, False), bool) for k in (
        "owned", "resumable", "private_stage", "publishing", "relocating", "ignore_nfo"
    )):
        return False
    ranges = item.get("ranges") or []
    if not isinstance(ranges, list) or not all(
        isinstance(r, list) and len(r) == 3 and all(type(n) is int and n >= 0 for n in r)
        for r in ranges
    ):
        return False
    if item["state"] in ("done", "indexing", "unindexed"):
        item.update(url="", validator="")
    elif not item.get("url") and not (item.get("publishing") and item.get("ext")):
        return False
    for key, default in (("received", 0), ("total", 0), ("resumable", False),
                         ("owned", False), ("error", ""), ("hls_size", 0), ("url", "")):
        item.setdefault(key, default)
    return True


class HistoryPages:
    """Immutable completed pages. Publish a new manifest only after all pages exist.

    A restart reads the previous all-in-one format as well. Small queues stay
    in that format. Numbered buckets avoid rewriting every page after a removal.
    """
    _PAGE = 128

    def __init__(self, folder):
        self.folder = folder
        self.sequence = 0
        self.cached = {}
        self.published = None
        self.owned = set()

    def order(self, row):
        pos = row.get("_order")
        if type(pos) is not int or not 0 < pos < 2**62:
            pos = row["_order"] = self.sequence + 1
        self.sequence = max(pos, self.sequence)
        return pos

    @staticmethod
    def signature(rows):
        # A finished record is immutable except for rename and reindex.
        return tuple((r["id"], r.get("path"), r["name"], r.get("folder_name"),
                      r.get("indexed_mtime")) for r in rows)

    def split(self, items, write):
        pending, buckets = [], {}
        for row in items.values():
            pos = row.get("_order") or self.order(row)
            if row["state"] == "done" and not row.get("url"):
                buckets.setdefault((pos - 1) // self._PAGE, []).append(row)
            else:
                pending.append(row)
        # Keep small, legacy-compatible queues in the journal.
        if not self.cached and len(items) <= 32:
            return list(items.values()), []
        pages = {}
        for bucket, rows in buckets.items():
            signature = self.signature(rows)
            cached = self.cached.get(bucket)
            if cached and cached[0] == signature:
                pages[bucket] = cached
                continue
            content = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
            name = "video-history-" + hashlib.sha256(content).hexdigest() + ".json"
            write(self.folder / name, content)
            self.owned.add(name)
            pages[bucket] = (signature, name)
        self.cached = pages
        return pending, [name for _, name in pages.values()]

    def committed(self, pages):
        # Both journal copies now reference this generation. Never prune on
        # a failed save or when a damaged manifest may need manual recovery.
        if self.published == pages:
            return
        self.published = pages
        try:
            if (self.folder / "video-downloads.damaged").exists():
                return
            # Only collect verified pages we read or wrote. Partial recovery
            # never authorizes deleting a corrupt or unrelated file.
            for name in self.owned.difference(pages):
                (self.folder / name).unlink(missing_ok=True)
                self.owned.discard(name)
        except OSError:
            pass


def _read_page(folder, name):
    if not isinstance(name, str) or not re.fullmatch(r"video-history-[a-f0-9]{64}\.json", name):
        raise ValueError("invalid history file")
    page = folder / name
    if page.is_symlink():
        raise ValueError("invalid history path")
    payload = page.read_bytes()
    if hashlib.sha256(payload).hexdigest() != name[14:-5]:
        raise ValueError("history changed")
    rows = json.loads(payload)
    if not isinstance(rows, list) or not 0 < len(rows) <= HistoryPages._PAGE:
        raise ValueError("invalid history page")
    previous = 0
    for row in rows:
        if (not _valid_item(row) or row["state"] != "done" or type(row.get("_order")) is not int
                or not previous < row["_order"] < 2**62):
            raise ValueError("invalid completed download")
        previous = row["_order"]
    return rows


def _read_doc(path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        doc = {"items": doc}
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise ValueError("missing queue")
    partial = False
    try:
        limits = settings(doc.get("settings", DEFAULTS))
        output = mobile_remux.preference(doc.get("preferred_format", "mp4"))
    except (TypeError, AttributeError, DownloadError):
        limits, output, partial = DEFAULTS.copy(), "mp4", True
    valid = {}
    archived = doc.get("history", [])
    if not isinstance(archived, list):
        raise ValueError("invalid history")
    pages = {}
    for name in archived:
        try:
            rows = _read_page(path.parent, name)
            keys = {row["id"] for row in rows}
            buckets = {(r["_order"] - 1) // HistoryPages._PAGE for r in rows}
            if len(keys) != len(rows) or not keys.isdisjoint(valid) or len(buckets) != 1:
                raise ValueError("overlapping history pages")
            bucket = buckets.pop()
            if bucket in pages:
                raise ValueError("repeated bucket")
            pages[bucket] = (HistoryPages.signature(rows), name)
            valid.update((row["id"], row) for row in rows)
        except (OSError, ValueError, RecursionError, OverflowError):
            # Both journal copies may reference the damaged page. Keep all
            # other pages and the separately committed in-progress jobs.
            partial = True
    for row in doc["items"]:
        if _valid_item(row) and row["id"] not in valid:
            valid[row["id"]] = row
        else:
            partial = True
    if (doc["items"] or archived) and not valid:
        raise ValueError("no valid records")
    if archived:
        if not all(type(r.get("_order")) is int and 0 < r["_order"] < 2**62 for r in valid.values()):
            raise ValueError("invalid history order")
        valid = dict(sorted(valid.items(), key=lambda pair: pair[1]["_order"]))
    return valid, limits, output, partial, pages


def restore_snapshot(queue):
    """Recover healthy entries independently. Never touch videos or partial files."""
    if not queue.journal.is_file() and not queue.backup.is_file():
        return
    for path in (queue.journal, queue.backup):
        try:
            rows, limits, output, partial, pages = _read_doc(path)
        except (ValueError, OSError, RecursionError, OverflowError):
            continue
        queue.settings = limits
        queue.preferred_format = output
        queue.items = rows
        queue._history.cached = pages
        queue._history.owned.update(name for _, name in pages.values())
        if partial or path != queue.journal:
            queue.notice = "partial" if partial else "recovered"
        return
    queue.notice = "rebuild"

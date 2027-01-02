"""Phone-only direct video queue. Called by the native bridge, never by HTTP.

Workers transfer into a non-scannable sibling or an app-private checkpoint
on a separate volume. Keep the source until verified publication.
The private journal keeps signed links only for unfinished transfers.
No app cookies, server token, response bodies or direct links cross into logs.
"""
from __future__ import annotations

from collections import deque
import errno
import json
import math
import os
import re
import shutil
import threading
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from itertools import chain
import unicodedata
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from core import android_storage, mobile_hls, mobile_http_diagnostics, mobile_remux
from core.config import iter_gallery_sources, load_config
from core.mobile_download_state import HistoryPages, atomic_snapshot, file_stamp, restore_snapshot
from core.video_extensions import SAFE_PROXY_EXTENSIONS
from core.mobile_transfer import (
    DEFAULTS, Bandwidth, DownloadError, RetryWindow, Suspended as _Suspend, TransferWriter,
    SPEED_IDLE_SECONDS, TransferEstimate, resumed_ranges, settings, split_ranges,
)

_CHUNK = 256 * 1024
_FINAL = {"done", "unindexed"}
_ACTIVE = {"queued", "running", "pausing", "removing", "indexing"}
_REDIRECTS = {301, 302, 303, 307, 308}
_MIB = 1024 * 1024
_HEADROOM = 32 * _MIB
_INTERNAL_RESERVE = 1024 * _MIB


def separate_storage(private, root):
    # /storage/emulated and /data can share physical blocks despite different st_dev.
    return (bool(re.match(r'^/storage/[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}(?:/|$)', str(root)))
            and private.stat().st_dev != root.stat().st_dev)


def _staging_claim(estimate, offset):
    # Leave extra room for variable bitrate estimates and unknown playlists.
    budget = estimate + estimate//10 + _HEADROOM if estimate else 2048 * _MIB
    return max(_HEADROOM, budget - offset)


def _space_plan(private, root, source, target, amount, reserved=0, *, split=None, offset=0):
    available = shutil.disk_usage(root).free
    remux = bool(source and source != target)
    claim = _staging_claim(amount, offset)
    amount = max(amount, offset)
    expected = max(0, amount - offset)
    if split is None:
        split = False
        if remux and source in ('.ts', '.mp4') and separate_storage(private, root):
            room = shutil.disk_usage(private).free - _INTERNAL_RESERVE - reserved
            split = room >= claim
    # A source on another volume never needs a second full allocation on the SD card.
    required = 0 if split else expected
    if remux or split:
        required += amount + amount//20
    required += _HEADROOM
    return dict(available=available, required=required, private_stage=bool(split),
                enough=available >= required, estimated=not amount or remux)


class _SingleOnly(Exception):
    """A server advertised ranges but did not honor them safely."""


# Reserve the longest supported legacy sidecar suffix (".nfo (32).xml").
# The UI offers a separate editable disk name, keeping the title intact.
MAX_DOWNLOAD_STEM_BYTES = 255 - len('.nfo (32).xml')


def safe_stem(raw: str) -> str:
    name = unicodedata.normalize("NFC", str(raw)).strip()
    if Path(name).suffix.lower() in (*SAFE_PROXY_EXTENSIONS, '.m3u8'):
        name = name[:-len(Path(name).suffix)]
    name = ''.join(' ' if unicodedata.category(c) in ('Cc', 'Cf', 'Cs') else c for c in name)
    name = re.sub(r'[\s<>:"/\\|?*]+', ' ', name).strip(' .')
    if len(name.encode('utf-8')) > MAX_DOWNLOAD_STEM_BYTES:
        raise DownloadError('name_length')
    if not name or re.match(r'^(?:nomedia|con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', name, re.I):
        raise DownloadError('name')
    return name


def extension_for(head: bytes, url: str) -> str:
    """Choose the format based on the container, not a server-provided path."""
    hint = Path(urlsplit(url).path).suffix.lower()
    if len(head) >= 12 and head[4:8] in (b'ftyp', b'moov', b'mdat', b'wide'):
        return hint if hint in ('.mov', '.m4v') else '.mp4'
    if head.startswith(b'\x1aE\xdf\xa3'):
        return '.webm' if hint == '.webm' or b'webm' in head[:128] else '.mkv'
    if head.startswith(b'RIFF') and head[8:12] == b'AVI ':
        return '.avi'
    if head.startswith(b'\x30\x26\xb2\x75\x8e\x66\xcf\x11'):
        return '.wmv'
    if head.startswith(b'FLV\x01'):
        return '.flv'
    if head.startswith(b'.RMF'):
        return '.rmvb'
    if head.startswith(b'\0\0\x01\xba'):
        return '.vob' if hint == '.vob' else '.mpg'
    for start, size, ext in ((0, 188, '.ts'), (4, 192, '.m2ts')):
        if len(head) > start + size * 2 and head[start:start + size * 3:size] == b'GGG':
            return ext
    raise DownloadError('format')


def _url(raw, server_port=8765):
    if not isinstance(raw, str) or len(raw) > 16384 or re.search(r'[\x00-\x20\x7f\\]', raw):
        raise DownloadError('url')
    try:
        u = urlsplit(raw)
        if (u.scheme not in ('http', 'https') or not u.hostname or u.username is not None
                or u.port in (0, server_port, 8765) or '%' in u.hostname):
            raise DownloadError('url')
        return u
    except ValueError:
        raise DownloadError('url') from None


def _folder(config: dict, root: str, name: str) -> Path:
    """Accept configured sources only and recheck them on resume and publish."""
    base = Path(root)
    if not base.is_absolute() or not base.is_dir() or not name or name != safe_stem(name):
        raise DownloadError('directory')
    base = base.resolve(strict=True)
    target = base/name
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise DownloadError('directory')
    allowed = False
    for source in iter_gallery_sources(config.get('gallery')):
        path = Path(source.path)
        if not path.is_absolute():
            continue
        path = path.resolve()
        if source.readonly and (target == path or path in target.parents):
            raise DownloadError('readonly')
        if not source.readonly and base == path:
            allowed = True
    if not allowed:
        raise DownloadError('directory')
    return target


def _check_collision(folder: Path) -> None:
    if not folder.exists():
        return
    for file in folder.iterdir():
        if file.stem.casefold() == folder.name.casefold() and file.suffix.lower() in SAFE_PROXY_EXTENSIONS:
            raise DownloadError('exists')


def _part(folder, item):
    return folder / ('.openaver_' + item['id'] + '.part')


def _is_hls(item):
    return bool(item.get('hls_id') or
                urlsplit(item.get('url', '')).path.lower().endswith('.m3u8'))


def _complete_hls(item):
    return bool(item.get('hls_id') and item.get('hls_size', 0) > 0 and
                item.get('segments_total', 0) > 0 and
                item.get('segments_done') == item.get('segments_total'))


def _delete_part(path):
    if path.is_symlink():
        raise DownloadError('changed')
    if path.exists():
        try:
            path.unlink()
        except OSError as exc:
            if not android_storage.is_access_error(exc):
                raise
            android_storage.delete(str(path))


def _conversion_part(folder, item):
    token = item.get('mux_id', '')
    if not re.fullmatch('[0-9a-f]{32}', token) or token == item['id']:
        raise DownloadError('changed')
    return _part(folder, {'id': token})


def _open_part(part: Path, existing: bool):
    flags = os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
    if not existing:
        flags |= os.O_CREAT | os.O_EXCL
    if part.is_symlink() or (existing and not part.is_file()):
        raise DownloadError('changed')
    try:
        return os.fdopen(os.open(part, flags, 0o600), 'r+b')
    except OSError as exc:
        if not android_storage.is_access_error(exc):
            raise
        if not android_storage.has_access(str(part)):
            raise DownloadError('permission') from None
        try:
            fd = android_storage._bridge().openDownloadPart(str(part), existing)
        except Exception:
            raise DownloadError('permission') from None
        return os.fdopen(fd, 'r+b')


def _publish(part: Path, target: Path):
    if os.path.lexists(target):
        raise DownloadError('exists')
    try:
        if os.name == 'nt':
            # Windows rename fails instead of replacing an existing target.
            os.rename(part, target)
            return
        # Emulated storage generally lacks hard links. Ask the kernel for
        # a same-directory no-clobber rename before trying a reservation.
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, 'renameat2', None)
        if rename is not None:
            if rename(-100, os.fsencode(part), -100, os.fsencode(target), 1) == 0:
                return
            code = ctypes.get_errno()
            if code not in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM):
                raise OSError(code, os.strerror(code))
        with target.open('xb') as own:
            try:
                if not os.path.samestat(os.fstat(own.fileno()), target.stat(follow_symlinks=False)):
                    raise DownloadError('exists')
                os.replace(part, target)
            except OSError:
                if os.path.samestat(os.fstat(own.fileno()), target.stat(follow_symlinks=False)):
                    target.unlink()
                raise
    except FileExistsError:
        raise DownloadError('exists') from None
    except OSError as exc:
        if not android_storage.is_access_error(exc):
            raise
        android_storage.rename(str(part), str(target))


def _download_meta(raw) -> dict:
    """Keep only the fields approved for this download, including on resume."""
    if not isinstance(raw, dict):
        return {}
    meta = {k: raw[k].strip()[:500] for k in ('number', 'maker', 'actor',
            'date', 'director', 'series', 'label') if isinstance(raw.get(k), str)}
    if isinstance(raw.get('title'), str):
        meta['title'] = raw['title'].strip()
    from core.cast_source import site_id
    if meta.get('actor') and (source := site_id(raw.get('actor_source'))):
        meta['actor_source'] = source
    # Previous clients always sent genre, even if the user never chose tags.
    # Only the explicit list can opt a download in to importing search tags.
    selected = raw.get('import_tags')
    if isinstance(selected, list):
        tags = {}
        for value in selected:
            if isinstance(value, str) and (tag := value.strip()[:500]):
                tags.setdefault(tag.lower(), tag)
        if tags:
            meta['import_tags'] = list(tags.values())
    return meta


def _index(path: Path, meta: dict, *, ignore_nfo=False):
    """Insert just the finished file. Do not trigger a full scan or a scrape."""
    from core.database import Video, VideoRepository, get_db_path
    from core.gallery_scanner import VideoScanner
    config = load_config()
    scanner = VideoScanner(
        path_mappings=config.get('gallery', {}).get('path_mappings', {}),
        nfo_title_format=config.get('scraper', {}).get('nfo_title_format', '[{num}]{title}'),
    )
    from core.nfo_locator import catalogue_conflict, nfo_conflicts
    from core.nfo_utils import find_sidecar_nfos
    from core.scrapers.utils import extract_number
    stat = path.stat()
    card_number = meta.get("number") or extract_number(meta.get("title") or "")
    file_number = extract_number(path.name)
    if catalogue_conflict(file_number, card_number):
        raise DownloadError("name_conflict")
    expected = file_number or card_number
    if not ignore_nfo:
        sidecars = find_sidecar_nfos(path)
        if len(sidecars) > 1 or any(nfo_conflicts(nfo, expected) for nfo in sidecars):
            raise DownloadError("nfo_conflict")
    row = scanner.scan_file(str(path), skip_nfo=ignore_nfo)
    if catalogue_conflict(expected, row.num):
        raise DownloadError("nfo_conflict")
    if not row.size:
        raise DownloadError('changed')
    if meta.get('number'):
        row.num = meta['number']
    if meta.get('title') and row.title == path.stem:
        row.title = meta['title']
        if not row.num:
            # The separate disk name may be shorter than the entered title.
            row.num = extract_number(row.title) or ''
    for field in ('maker', 'actor', 'director', 'date', 'label', 'series'):
        if meta.get(field) and not getattr(row, field):
            setattr(row, field, meta[field])
            if field == 'actor':
                from core.cast_source import credit_source
                row.cast_source = credit_source('search', meta.get('actor_source'))
    repo = VideoRepository(get_db_path())
    candidate = Video.from_video_info(row)
    candidate.mtime = stat.st_mtime
    if meta.get('import_tags'):
        from core.cover_attributes import effective_tags
        # Preserve local NFO tags. Filename attributes alone (4K, VR, etc.)
        # should coexist with an explicitly requested set of search tags.
        if ignore_nfo or not candidate.tags or not find_sidecar_nfos(path):
            candidate.tags = effective_tags(path.name, meta['import_tags'])
    if (candidate.size_bytes != stat.st_size or path.is_symlink()
            or path.stat().st_mtime_ns != stat.st_mtime_ns):
        raise DownloadError("changed")
    if not repo.insert_if_ignore(candidate) and not repo.refresh_download(
        candidate, supplied_title=bool(meta.get("title")),
    ):
        raise DownloadError("index_conflict")
    indexed = repo.get_by_path(candidate.path)
    final = path.stat()
    if (not indexed or indexed.size_bytes != final.st_size
            or final.st_mtime_ns != stat.st_mtime_ns
            or abs((indexed.mtime or 0) - final.st_mtime) >= 0.00001):
        raise DownloadError("index_conflict")
    return row.path


@lru_cache(maxsize=1)
def _client_name():
    """Identify the real application, without device identifiers or browser emulation."""
    if os.environ.get('OPENAVER_MOBILE') == '1':
        try:
            from java import jclass
            version = jclass('dev.openaver.mobile.BuildConfig').VERSION_NAME
            return f'OpenAver/{version} (Android)'
        except Exception:
            pass
    from core.version import VERSION
    return f'OpenAver/{VERSION}'


def _response(session, url, offset, validator, server_port, stop=None, *,
              op='download', stage='direct', seq=0):
    headers = {"Accept-Encoding": "identity", "User-Agent": _client_name()}
    if offset or stop is not None:
        tail = '' if stop is None else str(stop - 1)
        headers['Range'] = f'bytes={offset}-{tail}'
        if validator:
            headers['If-Range'] = validator
    changed_host = False
    for redirects in range(7):
        source = _url(url, server_port)
        reply = session.get(url, headers=headers, timeout=(10, 15),
                            stream=True, allow_redirects=False)
        if reply.status_code not in _REDIRECTS:
            mobile_http_diagnostics.record(reply, op, stage, seq, redirects, changed_host, source)
            return reply
        with reply:
            location = reply.headers.get("Location")
            if not location:
                raise DownloadError("http")
            url = urljoin(url, location)
            dest = _url(url, server_port)
            changed_host |= source.hostname != dest.hostname
            if source.scheme == 'https' and dest.scheme != 'https':
                raise DownloadError('url')
    raise DownloadError("http")


def _status(reply):
    if reply.status_code not in (200, 206):
        code = {401: 'unauthorized', 403: 'forbidden', 404: 'expired',
                410: 'expired', 429: 'too_many'}.get(reply.status_code, 'http')
        raise DownloadError(code)


def _range(reply, offset, expected, validator, stop=None):
    _status(reply)
    h = reply.headers
    if h.get('Content-Encoding', 'identity').lower() != 'identity':
        raise DownloadError('format')
    if h.get('Content-Type', '').split(';')[0].strip().lower() in (
            'text/html', 'application/json', 'application/vnd.apple.mpegurl',
            'application/x-mpegurl', 'application/dash+xml'):
        raise DownloadError('format')
    length = h.get('Content-Length', '')
    size = int(length) if length.isdigit() else 0
    etag = h.get('ETag', '')
    check = etag if etag.startswith('"') else h.get('Last-Modified', '')
    if reply.status_code == 206:
        match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', h.get('Content-Range', ''), re.I)
        if not match:
            raise DownloadError('range')
        start, end, total = map(int, match.groups())
        if (start != offset or end + 1 != (stop or total) or end < start or end >= total or
                (size and size != end + 1 - offset) or
                (offset and ((expected and expected != total) or (check and check != validator)))):
            raise DownloadError('range')
        if stop is not None and (total != expected or check != validator):
            raise DownloadError('range')
        return offset, total, check or validator
    return 0, size, check

class DownloadQueue:
    _retry_delays = (1.0, 4.0, 12.0)

    def __init__(self, private: Path, config=load_config, index=_index, server_port=8765):
        self.journal = private / 'video-downloads.json'
        self.config = config
        self.index = index
        self.server_port = server_port
        self.lock = threading.RLock()
        self.workers = {}
        self.estimates = {}
        self.last_progress = {}
        # Progress for the screen only. Never persist a resume cursor before fsync.
        self.live_segments = {}
        self.finishing = {}
        self.staging_lock = threading.Lock()
        self.staging_claims = {}
        self.settings = DEFAULTS.copy()
        self.preferred_format = 'mp4'
        self.closed = False
        self.items = {}
        self._history = HistoryPages(private)
        self._epoch = uuid.uuid4().hex
        self._revision = 0
        self._events = deque(maxlen=512)
        self._observed = {}
        self._active_ids = set()
        self.backup = private / "video-downloads.bak"
        self.damaged = private / "video-downloads.damaged"
        self.notice = ""
        self._checkpoint = None
        self._checkpoint_time = 0
        self._retry_timer = None
        self._retry_attempt = 0
        self._save_failed = False
        restore_snapshot(self)
        for item in self.items.values():
            self._history.order(item)
            item["hls_format"] = mobile_remux.preference(item.get("hls_format", "auto"))
            item["meta"] = _download_meta(item.get("meta"))
            item.pop("mux_eta", None)
            item.update(mux_progress=None, inline_mux=False)
            if item["state"] in _ACTIVE and item["state"] != "removing":
                item["state"] = "unindexed" if item["state"] == "indexing" else "paused"
            item.update(speed=0, connections=0, retry_until=0, thread_limit=0)
            if item.get("hls_id") and item["state"] not in _FINAL and not item.get("publishing"):
                item["received"] = item["hls_size"]
            if item.get("ranges"):
                item["received"] = item["ranges"][0][0] + sum(c-a for a, b, c in item["ranges"])
        if self.notice:
            try:
                if self.journal.is_file():
                    atomic_snapshot(self.damaged, self.journal.read_bytes())
                if self.notice != "rebuild":
                    self._save()
            except OSError:
                # Leave the source and all parts untouched until storage is available.
                self.notice = "rebuild"
        self.bandwidth = Bandwidth(self.settings['limit_kib'])
        self._observe()
        if self.notice != "rebuild":
            with self.lock:
                if self._clean_removals():
                    self._checkpoint_or_defer()

    def _defer(self):
        # Only transitions that could not be rolled back enter this state.
        # Polling is read-only and never drives the retry loop.
        self._save_failed = True
        self._observe()
        if self.closed or self._retry_timer or self._retry_attempt >= len(self._retry_delays):
            return
        delay = self._retry_delays[self._retry_attempt]
        self._retry_attempt += 1
        timer = threading.Timer(delay, self._retry_save)
        timer.daemon = True
        self._retry_timer = timer
        timer.start()

    def _retry_save(self):
        with self.lock:
            if self._retry_timer is not threading.current_thread():
                return
            self._retry_timer = None
            if self.closed or not self._save_failed:
                return
            if self._checkpoint_or_defer():
                self._schedule()

    def _checkpoint_or_defer(self):
        try:
            self._save()
        except OSError:
            self._defer()
            return False
        self._save_failed = False
        self._retry_attempt = 0
        if self._retry_timer:
            self._retry_timer.cancel()
            self._retry_timer = None
        return True

    def _clean_removals(self):
        # 'removing' is already durable. Replay after a crash even if one or
        # both temporary files have already been unlinked. Never touch finals.
        changed = False
        for row in list(self.items.values()):
            if row["state"] != "removing" or row["id"] in self.workers:
                continue
            try:
                self._discard(row)
            except (OSError, DownloadError, RuntimeError, ValueError):
                row["error"] = "permission"
                self.notice = "cleanup_failed"
            changed = True
        return changed

    def _save(self):
        if self.notice == "rebuild":
            raise DownloadError("journal")
        pending, history = self._history.split(self.items, atomic_snapshot)
        data = json.dumps({"settings": self.settings, "preferred_format": self.preferred_format,
                           "items": pending, "history": history}, ensure_ascii=False).encode("utf-8")
        atomic_snapshot(self.journal, data)
        self._observe()
        # Back up state transitions immediately. Coalesce progress-only writes,
        # especially on a six-job queue. Never retain stale signed links on completion.
        checkpoint = (tuple(self.settings.items()), self.preferred_format, tuple(history), tuple(
            (row["id"], row["state"], row.get("url"), row.get("publishing"),
             row.get("name"), row.get("hls_format"), row.get("mux_id"), row.get("private_stage"))
            for row in pending
        ))
        now = time.monotonic()
        if checkpoint != self._checkpoint or now - self._checkpoint_time > 10:
            try:
                atomic_snapshot(self.backup, data)
                self._checkpoint, self._checkpoint_time = checkpoint, now
                self._history.committed(history)
            except OSError:
                self._checkpoint = None
                try:
                    self.backup.unlink(missing_ok=True)
                except OSError:
                    pass

    @staticmethod
    def _record_only(row, config):
        if row["state"] not in ("paused", "failed"):
            return False
        try:
            _folder(config, row["root"], row["name"])
        except (DownloadError, OSError, RuntimeError, ValueError):
            return True
        return False

    def _remaining(self, row, init, now, parts_done):
        key = row['id']
        if (row['state'] != 'running' or row.get('mux_progress') is not None
                or row.get('publishing') or row.get('retry_until', 0) > now):
            self.estimates.pop(key, None)
            return None
        if row.get('segments_total'):
            done, total = parts_done, row['segments_total'] - init
        else:
            done, total = row['received'], row['total']
        if key not in self.estimates:
            self.estimates[key] = TransferEstimate()
        return self.estimates[key].remaining(
            done, total, now, (total, row.get('retries', 0), row.get('hls_id')))

    def _public(self, selected=None):
        fields = ('id', 'name', 'root', 'state', 'error', 'received', 'total',
                  'ext', 'resumable')
        items = []
        config = None
        for row in (reversed(self.items.values()) if selected is None else selected):
            if config is None and row['state'] in ('paused', 'failed'):
                try:
                    config = self.config() or {}
                except (OSError, RuntimeError, ValueError):
                    config = {}
            total = row.get('segments_total', 0)
            # The journal counts all writes, including fMP4 initialization.
            # Preview and queue count only media segments (EXTINF entries).
            init = int(total > 0 and (row.get('hls_ext') or row['ext']) == '.mp4')
            saved = row.get('segments_done', 0)
            live = self.live_segments.get(row['id'], saved) if row['state'] == 'running' else saved
            parts_done = max(0, live - init)
            now = time.monotonic()
            phase, since, written = self.finishing.get(row['id'], ('', now, 0))
            if row['state'] != 'running':
                phase, since, written = '', now, 0
            last = self.last_progress.get(row["id"])
            stalled = last is not None and now - last >= SPEED_IDLE_SECONDS
            active = (row["state"] == "running" and not phase and row.get("mux_progress") is None
                      and not row.get("publishing") and row.get("retry_until", 0) <= now)
            if stalled or not active:
                self.estimates.pop(row["id"], None)
            items.append(dict(
                {key: row[key] for key in fields}, path=row.get('path', ''),
                speed=row["speed"] if active and not stalled else 0,
                folder_name=row.get('folder_name',row['name']),
                record_only=self._record_only(row, config),
                can_match_file=(row["state"] == "unindexed" and (
                    row["error"] in ("name_conflict", "nfo_conflict") or
                    (row["error"] == "saved_changed" and bool(row.get("pending_stamp")))
                )),
                connections=row.get('connections', 0),
                retries=row.get('retries', 0), network_reason=row.get('network_reason', ''),
                retry_seconds=max(0, math.ceil(row.get('retry_until', 0)-time.monotonic())),
                thread_limit=row.get('thread_limit', 0),
                hls=_is_hls(row), hls_format=row.get('hls_format', 'auto'),
                download_eta=None if stalled or not active else self._remaining(row, init, now, parts_done),
                inline_mux=row.get('inline_mux', False) and not phase,
                finish_stage=phase, output_bytes=written, finish_seconds=max(0, int(now - since)),
                private_stage=bool(row.get('private_stage')),
                space_required=row.get('space_required', 0), space_free=row.get('space_free', 0),
                source_ext=row.get('hls_ext', ''), mux_progress=row.get('mux_progress'),
                local_ready=(row['state'] in ('failed', 'paused') and _complete_hls(row)
                             and row.get('error') != 'changed' and not row.get('publishing')),
                cipher=row.get('cipher', '') if row.get('error') == 'protected' else '',
                segments_done=parts_done,
                segments_total=total - init,
            ))
        return items

    def _changed(self, key, row):
        previous = self._observed.get(key)
        if row is None:
            self._observed.pop(key, None)
            self._active_ids.discard(key)
            completed = False
        else:
            state = row["state"]
            current = (state, row.get("error"), row.get("path"), row.get("name"),
                       row.get("hls_format"), row.get("ext"), row.get("folder_name"))
            if previous == current:
                return
            self._observed[key] = current
            if state in _ACTIVE and state != "queued":
                self._active_ids.add(key)
            else:
                self._active_ids.discard(key)
            completed = state == "done" and (not previous or previous[0] != "done")
        self._revision += 1
        self._events.append((self._revision, key, completed))

    def _observe(self):
        for key in self._observed.keys() - self.items.keys():
            self._changed(key, None)
        for key, row in self.items.items():
            self._changed(key, row)

    def _compact(self, args):
        # State transitions survive overlapping polls. A process restart or
        # expired cursor falls back to a bounded, authoritative first page.
        epoch, _, serial = str(args.get("revision", "")).partition(":")
        since = int(serial) if serial.isascii() and serial.isdigit() and len(serial) <= 20 else -1
        oldest = self._events[0][0] - 1 if self._events else self._revision
        reset = epoch != self._epoch or not oldest <= since <= self._revision
        if reset:
            for row in self.items.values():
                self._history.order(row)
            self._observe()
        changed, completed = set(self._active_ids), set()
        if reset:
            changed.update(k for k, row in self.items.items() if row['state'] == 'queued')
        else:
            for revision, key, done in reversed(self._events):
                if revision <= since:
                    break
                changed.add(key)
                if done:
                    completed.add(key)
        before = args.get("before")
        cursor = {}
        if reset or type(before) is int and before > 0:
            count = 0
            last = 0
            for row in reversed(self.items.values()):
                if row["state"] in _ACTIVE or not reset and row["_order"] >= before:
                    continue
                if count >= 40:
                    cursor["history_before"] = last
                    break
                changed.add(row["id"])
                last = row["_order"]
                count += 1
            else:
                cursor["history_before"] = 0
        selected = sorted((self.items[k] for k in changed if k in self.items),
                          key=lambda r: r["_order"], reverse=True)
        items = self._public(selected)
        for public, original in zip(items, selected):
            public["order"] = original["_order"]
        return dict(items=items, revision=f"{self._epoch}:{self._revision}", reset=reset,
                    completed=sorted(completed), removed=sorted(k for k in changed if k not in self.items),
                    **cursor)

    def _reply(self, key=None, *, args=None):
        payload = self._compact(args) if args and args.get("compact") is True else {"items": self._public()}
        return {**payload, 'settings': self.settings.copy(), 'id': key,
                'preferred_format': self.preferred_format,
                'retrying': self._retry_timer is not None,
                'notice': 'save_failed' if self._save_failed else self.notice}

    def command(self, op: str, args: dict):
        if op == "recover":
            with self.lock:
                if self.closed or _restoring_database:
                    raise DownloadError("busy")
                previous = self.notice
                if previous == "rebuild":
                    if self.journal.is_file():
                        atomic_snapshot(self.damaged, self.journal.read_bytes())
                    self.notice = ""
                    try:
                        self._save()
                    except OSError:
                        self.notice = previous
                        raise
                if previous == "cleanup_failed":
                    self.notice = ""
                    self._clean_removals()
                if self._save_failed or previous == "cleanup_failed":
                    if not self._checkpoint_or_defer():
                        return self._reply(args=args)
                    self._schedule()
                if previous != "cleanup_failed":
                    self.notice = ""
                return self._reply(args=args)
        if self.notice == "rebuild" and op != "list":
            raise DownloadError("journal")
        if op == 'space':
            root = _folder(self.config(), args['root'], 'capacity').parent
            amount = args.get('size', 0)
            if type(amount) is not int or not 0 <= amount < 2**60:
                raise DownloadError('settings')
            source = args.get('source_ext', '')
            target = mobile_remux.extension(source, args.get('hls_format', 'auto')) if source else ''
            with self.staging_lock:
                return _space_plan(self.journal.parent, root, source, target, amount,
                                   sum(self.staging_claims.values()))
        if op == 'probe':
            with self.lock:
                url = args.get('url') or self.items.get(args.get('id'), {}).get('url', '')
            try:
                return self._probe(url)
            except requests.RequestException:
                raise DownloadError('network') from None
        if op == 'create':
            url = args['url'].strip()
            _url(url, self.server_port)
            root = args['root']
            name = safe_stem(args['name'])
            folder = _folder(self.config(), root, name)
            _check_collision(folder)
            meta = _download_meta(args.get('meta'))
        with self.lock:
            if op == 'list':
                return self._reply(args=args)
            if self.closed or _restoring_database:
                raise DownloadError('busy')
            if self._save_failed and op != 'pause':
                raise DownloadError('save_failed')
            key = args.get('id')
            if op in ('create', 'replace', 'output'):
                # A link without a suffix may only reveal HLS in its first
                # response. Snapshot the preference at submission, without
                # probing again or changing the container of a direct file.
                fallback = self.preferred_format
                if op == 'replace' and key in self.items and _is_hls(self.items[key]):
                    fallback = self.items[key].get('hls_format', 'auto')
                choice = mobile_remux.preference(args.get('hls_format', fallback))
            previous = self.settings
            previous_format = self.preferred_format
            before = self.items[key].copy() if key in self.items else None
            if op == 'settings':
                self.settings = settings(args)
            elif op == 'create':
                if any(j['state'] not in _FINAL and (j['url'] == url or
                        (j['name'].casefold() == name.casefold() and j['root'] == root))
                       for j in self.items.values()):
                    raise DownloadError('duplicate')
                key = uuid.uuid4().hex
                self.items[key] = dict(id=key, name=name, root=root, url=url, meta=meta,
                                       hls_format=choice,
                                       state='queued', error='', speed=0, ext='', total=0,
                                       validator='', received=0, resumable=False, owned=False)
            elif key in self.items:
                item = self.items[key]
                state = item['state']
                if state == 'running' and self.finishing.get(key, ('',))[0] == 'publishing':
                    # The final no-replace rename is already committed to the journal.
                    raise DownloadError('busy')
                if op == 'pause' and state in ('running','queued'):
                    item['state'] = 'pausing' if state == 'running' else 'paused'
                elif (op == "index_file" and state == "unindexed"
                      and item["error"] in ("name_conflict", "nfo_conflict", "saved_changed")):
                    # A human chose the disk filename or the original search card
                    # as appropriate. Never rewrite the unrelated NFO.
                    if item["error"] == "saved_changed":
                        if not item.get("pending_stamp"):
                            raise DownloadError("saved_changed")
                        item["file_stamp"] = item.pop("pending_stamp")
                        item["total"] = item["file_stamp"]["size"]
                    if item["error"] != "nfo_conflict":
                        item["meta"] = {}
                    item.update(state="queued", error="", ignore_nfo=True)
                elif op == 'resume' and state in ('paused', 'failed', 'unindexed'):
                    item.update(state='queued', error='')
                elif (op == 'output' and state in ('paused', 'failed') and
                      item.get('url') and _is_hls(item) and not item.get('publishing')):
                    if item.get('hls_id'):
                        source = item.get('hls_ext') or item['ext']
                        item.update(hls_ext=source, ext=mobile_remux.extension(source, choice))
                    item.update(hls_format=choice, state='paused', error='')
                elif op == 'replace' and state in ('paused', 'failed') and item.get('url'):
                    url = args['url'].strip()
                    _url(url, self.server_port)
                    if any(r is not item and r['url'] == url for r in self.items.values()):
                        raise DownloadError('duplicate')
                    if item.get('relocating'):
                        self._finish_relocation(item, _folder(self.config(), item['root'], item['name']))
                    # A different link is a new representation. Never graft the
                    # existing partial file onto it based on title or size.
                    item.update(state='queued', error='', url=url, received=0, total=0, speed=0,
                                private_stage=False,
                                hls_format=choice,
                                hls_ext='', mux_progress=None,
                                validator='', resumable=False, publishing=False, ranges=[],
                                hls_id='', hls_size=0, segments_done=0, segments_total=0)
                elif op == "remove_record" and state in ("paused", "failed"):
                    del self.items[key]
                elif op == 'remove' and state != 'indexing':
                    if state in _FINAL or not item['url']:
                        del self.items[key]
                    else:
                        # Persist intent first. The worker owns its streams until
                        # it exits. Idle items are cleaned after the same barrier.
                        item['state'] = 'removing'
                else:
                    raise DownloadError('busy')
            else:
                raise DownloadError('missing')
            if op in ('create', 'replace', 'output') and 'hls_format' in args:
                self.preferred_format = choice
            try:
                self._save()
            except OSError:
                self.settings = previous
                self.preferred_format = previous_format
                if op == 'create':
                    del self.items[key]
                elif before and op not in ('pause', 'settings'):
                    # Restore in place. A live worker may hold this exact dict.
                    item.clear()
                    item.update(before)
                    self.items[key] = item
                elif op == 'pause':
                    self._defer()
                    return self._reply(key, args=args)
                raise DownloadError('io') from None
            if op == 'remove' and self._clean_removals():
                self._checkpoint_or_defer()
            if op == 'settings':
                self.bandwidth.set_limit(self.settings['limit_kib'])
            if op == 'replace' and before.get('private_stage'):
                _delete_part(_part(self.journal.parent, before))
            self._schedule()
            return self._reply(key, args=args)

    def _schedule(self):
        # Caller holds self.lock. Lowering a limit never interrupts a file.
        if self._save_failed or _restoring_database:
            return
        for item in self.items.values():
            if self.closed or len(self.workers) >= self.settings['max_files']:
                break
            if item['state'] != 'queued':
                continue
            item.update(state='running', connections=0, retries=0, retry_until=0,
                        thread_limit=self.settings['threads'], network_reason='',
                        inline_mux=False, space_required=0, space_free=0)
            worker = threading.Thread(target=self._run, args=(item, self.settings['threads']),
                                      name='oa-download', daemon=True)
            self.workers[item['id']] = worker
            self._changed(item['id'], item)
            worker.start()

    def stop(self):
        with self.lock:
            self.closed = True
            if self._retry_timer:
                self._retry_timer.cancel()
                self._retry_timer = None
            workers = list(self.workers.values())
        for worker in workers:
            worker.join(timeout=20)

    def _discard(self, item):
        if item['ext'] or item['owned']:
            try:
                folder = _folder(self.config(), item['root'], item['name'])
            except (DownloadError, OSError, RuntimeError):
                # A detached or read-only root is not authorization to unlink.
                del self.items[item["id"]]
                return
            self._finish_relocation(item, folder)
            if item.get('mux_id'):
                _delete_part(_conversion_part(folder, item))
            _delete_part(self._source_part(folder, item))
            if item['owned']:
                try:
                    folder.rmdir()
                except OSError as exc:
                    if android_storage.is_access_error(exc):
                        try:
                            android_storage.delete_empty_directory(str(folder))
                        except OSError:
                            pass
        del self.items[item['id']]

    def _run(self, item, threads):
        code = cipher = ''
        try:
            self._check(item)
            self._download(item, threads)
        except _Suspend:
            pass
        except DownloadError as exc:
            code = str(exc)
            if isinstance(exc, mobile_hls.ProtectedMedia):
                cipher = exc.cipher
            if code == 'range':
                # An inconsistent 206 cannot be appended. Keep the part until a
                # new response has been verified, then retry from zero on demand.
                with self.lock:
                    item.update(validator='', resumable=False, ranges=[])
        except requests.RequestException as exc:
            code = 'network'
            if not item.get('network_reason'):
                item['network_reason'] = mobile_http_diagnostics.failure_reason(exc)
                mobile_http_diagnostics.transfer_event('failure', 'direct', item['network_reason'])
        except OSError as exc:
            code = 'space' if exc.errno == errno.ENOSPC else (
                'permission' if android_storage.is_access_error(exc) or
                isinstance(exc, android_storage.AndroidStorageError) else 'io')
        except Exception:
            code = 'io'
        with self.staging_lock:
            self.staging_claims.pop(item['id'], None)
        with self.lock:
            self.finishing.pop(item['id'], None)
            self.workers.pop(item['id'], None)
            self.estimates.pop(item['id'], None)
            self.last_progress.pop(item['id'], None)
            item.update(speed=0, connections=0, mux_progress=None, inline_mux=False,
                        retry_until=0, thread_limit=0)
            if item.get('hls_id') and item['state'] in ('running', 'pausing'):
                item['received'] = item['hls_size']
            if item['state'] == 'removing':
                self._clean_removals()
            elif item['state'] == 'pausing' or (self.closed and item['state'] == 'running'):
                item.update(state='paused', error='')
            elif item['state'] == 'indexing':
                reasons = {"index_conflict", "name_conflict", "nfo_conflict", "saved_changed"}
                item.update(state='unindexed', error=code if code in reasons else 'index')
            elif item['state'] == 'running':
                item.update(state='failed', error=code or 'io', cipher=cipher)
            if self._checkpoint_or_defer():
                self._schedule()

    def _check(self, item):
        if self.closed or item['state'] != 'running':
            raise _Suspend

    def _source_part(self, folder, item):
        return _part(self.journal.parent if item.get('private_stage') else folder, item)

    def _finish_relocation(self, item, folder):
        # On restart the journal points to the good copy, even if the process
        # was killed in the middle of a copy or before removing the old file.
        if item.get('relocating'):
            scratch = folder if item.get('private_stage') else self.journal.parent
            _delete_part(_part(scratch, item))
            item.pop('relocating', None)

    def _relocate_prefix(self, item, folder):
        """Switch volumes only after syncing all previously committed bytes."""
        part = _part(folder, item)
        source = self._source_part(folder, item)
        remaining = item['hls_size']
        try:
            with _open_part(source, True) as src, _open_part(part, False) as dst:
                with self.lock:
                    item['relocating'] = True
                    self._save()
                if os.fstat(src.fileno()).st_size < remaining:
                    raise DownloadError('changed')
                while remaining:
                    self._check(item)
                    data = src.read(min(remaining, _MIB))
                    if not data or dst.write(data) != len(data):
                        raise DownloadError('io')
                    remaining -= len(data)
                dst.flush()
                os.fsync(dst.fileno())
                if os.fstat(dst.fileno()).st_size != item['hls_size']:
                    raise DownloadError('changed')
            with self.lock:
                self._check(item)
                item['private_stage'] = False
                try:
                    self._save()
                except Exception:
                    item['private_stage'] = True
                    raise
        finally:
            self._finish_relocation(item, folder)
        return part

    def _require_space(self, item, root, required):
        available = shutil.disk_usage(root).free
        if available < required:
            with self.lock:
                item.update(space_required=required, space_free=available)
            raise DownloadError('space')

    def _finish_stage(self, item, phase, written=0, progress=None):
        # Volatile UI state only. The durable resume point is the TS checkpoint.
        with self.lock:
            key = item['id']
            since = self.finishing[key][1] if key in self.finishing else time.monotonic()
            self.finishing[key] = (phase, since, written)
            item['mux_progress'] = progress
            if phase != 'checkpoint':
                item.update(speed=0, connections=0)

    def _mux_progress(self, item, dst):
        last = None

        def progress(percent):
            nonlocal last
            self._check(item)
            now = time.monotonic()
            if last is None or now - last >= .2 or percent >= 100:
                last = now
                self._finish_stage(item, 'merging', os.fstat(dst.fileno()).st_size,
                                   min(99, max(0, int(percent))))
        return progress

    def _verify_output(self, item, dst):
        self._check(item)
        dst.flush()
        self._finish_stage(item, 'syncing', os.fstat(dst.fileno()).st_size)
        started = time.monotonic()
        os.fsync(dst.fileno())
        self._check(item)
        dst.seek(0)
        try:
            actual = extension_for(dst.read(512), '')
        except DownloadError:
            raise DownloadError('remux') from None
        if actual != item['ext']:
            raise DownloadError('remux')
        return round((time.monotonic() - started) * 1000)

    def _prepare_output(self, item, folder, part):
        source = item.get('hls_ext')
        if not source or (source == item['ext'] and not item.get('private_stage')):
            return part
        if not _complete_hls(item):
            raise DownloadError('incomplete')
        self._check(item)
        token = uuid.uuid4().hex
        dest = _part(folder, {'id': token})

        self._require_space(item, folder, item['hls_size'] + _HEADROOM)

        # Use the same exclusive-create/SAF path as a normal download. The
        # source remains intact through cancellation, EIO or muxer rejection.
        with _open_part(part, True) as src, _open_part(dest, False) as dst:
            with self.lock:
                item.update(mux_id=token)
                self._finish_stage(item, 'merging', progress=0)
                self._save()
            if os.fstat(src.fileno()).st_size != item['hls_size']:
                raise DownloadError('changed')
            started = time.monotonic()
            progress = self._mux_progress(item, dst)
            if source == item['ext']:
                # A private checkpoint may be saved as the original TS after a
                # failed conversion, even with the phone offline.
                while chunk := src.read(1024 * 1024):
                    if dst.write(chunk) != len(chunk):
                        raise DownloadError('io')
                    progress(src.tell() * 100 // item['hls_size'])
                if dst.tell() != item['hls_size']:
                    raise DownloadError('changed')
            else:
                mobile_remux.convert(src, dst, source, item['ext'], progress)
            sync_ms = self._verify_output(item, dst)
            mobile_http_diagnostics.pipeline('sealed', item, started, sync_ms=sync_ms)
        return dest

    def _publish_download(self, item, folder, part, threads):
        # A crash between rename and journal update must not create two files.
        self._finish_relocation(item, folder)
        staged = _conversion_part(folder, item) if item.get('mux_id') else part
        final = folder/(folder.name + item['ext'])
        if (item.get('publishing') and not staged.exists() and not final.is_symlink()
                and final.is_file() and final.stat().st_size == item['total']):
            return
        _check_collision(folder)
        if item.get('mux_id'):
            _delete_part(staged)
            item.pop('mux_id', None)
        ready = None
        if _complete_hls(item):
            # Retry even if the remote link expired after the last segment.
            if part.is_symlink() or not part.is_file() or part.stat().st_size != item['hls_size']:
                raise DownloadError('changed')
            with self.lock:
                item.update(total=item['hls_size'], received=item['hls_size'])
        else:
            ready = self._transfer(item, folder, part, threads)
            part = self._source_part(folder, item)
        published = False
        try:
            staging = ready or self._prepare_output(item, folder, part)
            self._check(item)
            if staging.is_symlink() or not staging.is_file():
                raise DownloadError('changed')
            stamp = file_stamp(staging)
            with self.lock:
                self._check(item)
                if _folder(self.config(), item['root'], item['name']) != folder:
                    raise DownloadError('directory')
                _check_collision(folder)
                final = folder/(folder.name + item['ext'])
                if staging.is_symlink() or not staging.is_file():
                    raise DownloadError('changed')
                size = staging.stat().st_size
                if size != stamp['size'] or size <= 0 or (staging == part and size != item['received']):
                    raise DownloadError('incomplete')
                item.update(publishing=True, received=size, total=size, file_stamp=stamp)
                self._finish_stage(item, 'publishing', size)
                self._save()
            # Document providers may block here. Other jobs and status polls must
            # remain responsive while this particular job cannot be interrupted.
            started = time.monotonic()
            _publish(staging, final)
            published = True
            mobile_http_diagnostics.pipeline('published', item, started)
            with self.lock:
                item.update(url='', validator='', state='indexing', speed=0)
                # Some document providers assign a fresh mtime during rename.
                item["file_stamp"]["mtime_ns"] = final.stat().st_mtime_ns
        finally:
            if not published and item.get('mux_id'):
                _delete_part(_conversion_part(folder, item))
                with self.lock:
                    item.pop('mux_id', None)
                    item.update(publishing=False, received=item['hls_size'], total=item['hls_size'])

    def _download(self, item, threads):
        folder = _folder(self.config(), item['root'], item['name'])
        part = self._source_part(folder, item)
        if item['url']:
            self._publish_download(item, folder, part, threads)
        with self.lock:
            item.update(url='', validator='', state='indexing', speed=0, received=item['total'])
            self._save()
        final = folder/(folder.name + item['ext'])
        item.pop("pending_stamp", None)
        current = file_stamp(final)
        if current != item.get("file_stamp") or current["size"] != item["total"]:
            # Older journals also require confirmation before attaching metadata.
            # An explicit retry on a replacement indexes only that local file.
            item["pending_stamp"] = current
            raise DownloadError("saved_changed")
        if item.get('mux_id'):
            # Only a fully published movie allows removal of the raw download.
            _delete_part(self._source_part(folder, item))
            with self.lock:
                item.pop('mux_id', None)
                item.pop('private_stage', None)
                self._save()
        started = time.monotonic()
        if item.get("ignore_nfo"):
            path = self.index(final, item['meta'], ignore_nfo=True)
        else:
            path = self.index(final, item['meta'])
        mobile_http_diagnostics.pipeline('indexed', item, started)
        indexed_mtime = final.stat().st_mtime
        with self.lock:
            item.update(state='done', meta={}, error='', path=str(path or ''), publishing=False,
                        indexed_mtime=indexed_mtime, ranges=[])

    def _chunk_size(self, threads):
        rate = self.bandwidth.rate
        if not rate:
            return _CHUNK
        return min(_CHUNK, max(2048, rate // (8 * threads * self.settings['max_files'])))

    def _transfer(self, item, folder, part, threads):
        window = RetryWindow(self, item, threads, 'direct')
        for attempt in range(4):
            try:
                return self._transfer_once(item, folder, part, window.limit)
            except (requests.Timeout, requests.ConnectionError,
                    requests.exceptions.ChunkedEncodingError) as exc:
                # Media segments own their own retry budget. A non-resumable
                # stream must not be silently downloaded a second time.
                if item.get('hls_id'):
                    raise
                reason = mobile_http_diagnostics.failure_reason(exc)
                stage = 'entry' if _is_hls(item) else 'range' if item.get('ranges') else 'direct'
                budget = 0 if item['received'] and not item['validator'] else 3
                if not window.backoff(attempt, reason, lambda: self._check(item),
                                      stage=stage, budget=budget):
                    raise

    def _transfer_once(self, item, folder, part, threads):
        if part.is_symlink():
            raise DownloadError('changed')
        existing = part.is_file()
        size = part.stat().st_size if existing else 0
        if size and size == item['total'] and item.get('publishing'):
            return
        if item.get('hls_id') or urlsplit(item['url']).path.lower().endswith('.m3u8'):
            return self._playlist_transfer(item, folder, part, threads)
        try:
            if item.get('ranges') and existing and item.get('validator'):
                ranges = resumed_ranges(item, size)
                if shutil.disk_usage(folder.parent).free < max(0, item['total'] - item['received']):
                    raise DownloadError('space')
                with _open_part(part, True) as out:
                    if os.fstat(out.fileno()).st_size != size:
                        raise DownloadError('changed')
                    self._parallel(TransferWriter(self, item, out, ranges), threads)
            else:
                offset = size if existing and item['validator'] else 0
                if offset and offset >= item['total'] > 0:
                    offset = 0
                self._start_transfer(item, folder, part, offset, threads)
        except mobile_hls.ManifestResponse as manifest:
            return self._playlist_transfer(item, folder, part, threads, manifest)
        except _SingleOnly:
            # A bad range response must never be stitched into the movie. All
            # parallel writers have joined; retry one complete stream just once.
            self._check(item)
            with self.lock:
                item.update(validator='', resumable=False, ranges=[], speed=0, received=0)
                self._save()
            self._start_transfer(item, folder, part, 0, 1)
        received = item['received']
        if (item['total'] and received != item['total']) or part.stat().st_size != received:
            raise DownloadError('incomplete')
        with self.lock:
            item.update(total=received, connections=0, speed=0)

    def _ensure_folder(self, item, folder):
        with self.lock:
            self._check(item)
            if _folder(self.config(), item['root'], item['name']) != folder:
                raise DownloadError('directory')
            if not folder.exists():
                try:
                    folder.mkdir()
                except OSError as exc:
                    if not android_storage.is_access_error(exc):
                        raise
                    android_storage.mkdirs(str(folder))
                item['owned'] = True
            _check_collision(folder)

    def _probe(self, url):
        address = _url(url, self.server_port)
        manifest = None
        if not address.path.lower().endswith('.m3u8'):
            with requests.Session() as session:
                session.trust_env = False
                with _response(session, url, 0, '', self.server_port, op='probe') as reply:
                    _status(reply)
                    chunks = reply.iter_content(2048)
                    prefix = bytearray()
                    for chunk in chunks:
                        prefix.extend(chunk)
                        if len(prefix) >= 512:
                            break
                    mime = reply.headers.get('Content-Type', '').split(';')[0].strip().lower()
                    if (mime in mobile_hls.PLAYLIST_MIMES or
                            prefix.lstrip(b'\xef\xbb\xbf').startswith(b'#EXTM3U')):
                        manifest = mobile_hls.ManifestResponse(reply.url, chain((prefix,), chunks))
                    else:
                        _, total, _ = _range(reply, 0, 0, '')
                        ext = extension_for(prefix, reply.url)
                        return {'kind': ext[1:].upper(), 'bytes': total, 'ext': ext}
        probe = {'state': 'running', 'url': url}
        _, segments, fragmented, _ = self._playlist(probe, manifest)
        return segments.summary(fragmented)

    def _playlist(self, item, manifest, retry=None):
        def resolve(base, raw):
            url = urljoin(base, raw)
            source = _url(base, self.server_port)
            dest = _url(url, self.server_port)
            if source.scheme == 'https' and dest.scheme != 'https':
                raise DownloadError('url')
            return url

        def get(session, url, start, stop, *, stage, seq):
            self._check(item)
            reply = _response(session, url, start, '', self.server_port, stop,
                              op='download' if 'id' in item else 'probe', stage=stage, seq=seq)
            try:
                if (stage in ('init', 'segment', 'entry', 'variant') and retry is not None
                        and reply.status_code in (408, 500, 502, 503, 504)
                        and 'Retry-After' not in reply.headers):
                    raise mobile_hls.TransientSegment('http')
                _status(reply)
                headers = reply.headers
                if headers.get('Content-Encoding', 'identity').lower() != 'identity':
                    raise DownloadError('format')
                if stop is not None:
                    valid = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', headers.get('Content-Range', ''), re.I)
                    if (reply.status_code != 206 or not valid or int(valid[1]) != start or
                            int(valid[2]) + 1 != stop or int(valid[3]) < stop):
                        raise DownloadError('incomplete')
                elif reply.status_code != 200:
                    raise DownloadError('incomplete')
                return reply
            except Exception:
                reply.close()
                raise

        identity, segments, fragmented = mobile_hls.load_playlist(
            item['url'], resolve, get, manifest, retry=retry)
        return identity, segments, fragmented, get

    def _playlist_transfer(self, item, folder, part, threads, manifest=None):
        window = RetryWindow(self, item, threads, 'entry')

        def retry(attempt, stage, sequence, reason):
            return window.backoff(attempt, reason, lambda: self._check(item),
                                  stage=stage, sequence=sequence, budget=2 if reason == 'http' else 3)

        identity, segments, fragmented, get = self._playlist(item, manifest, retry)
        if item.get('hls_id') and identity != item['hls_id']:
            # Keep the complete prefix until the user explicitly chooses a new URL.
            raise DownloadError('changed')
        source = mobile_hls.output_extension(fragmented)
        target = mobile_remux.extension(source, item.get('hls_format', 'auto'))
        summary = segments.summary(fragmented)
        estimate = summary.get('bytes', summary.get('estimate', 0))
        offset = item.get('hls_size', 0)
        split = bool(item.get('private_stage')) if item.get('hls_id') or part.exists() else None
        # Claim only storage needed by concurrent jobs. Do not divide free
        # space by the user-configured limit when the other slots are idle.
        with self.staging_lock:
            reserved = sum(self.staging_claims.values())
            relocate = split and (
                shutil.disk_usage(self.journal.parent).free - _INTERNAL_RESERVE - reserved
                < max(_HEADROOM, estimate - offset)
            )
            planned = _space_plan(
                self.journal.parent, folder.parent, source, target, estimate, reserved,
                offset=0 if relocate else offset, split=False if relocate else split,
            )
            if planned['private_stage']:
                self.staging_claims[item['id']] = _staging_claim(estimate, offset)
        if not planned['enough']:
            self._require_space(item, folder.parent, planned['required'])
        self._ensure_folder(item, folder)
        if relocate:
            part = self._relocate_prefix(item, folder)
        elif planned['private_stage']:
            self._require_space(item, self.journal.parent, _INTERNAL_RESERVE)
            part = _part(self.journal.parent, item)
        existing = part.is_file()
        if item.get('hls_size') and not existing:
            raise DownloadError('changed')
        offset = item.get('hls_size', 0) if existing else 0
        completed = item.get('segments_done', 0) if offset else 0
        ready = None
        with _open_part(part, existing) as out:
            if os.fstat(out.fileno()).st_size < offset:
                raise DownloadError('changed')
            out.truncate(offset)
            out.seek(offset)
            with self.lock:
                item.update(ext=target, hls_ext=source, speed=0,
                            private_stage=planned['private_stage'],
                            hls_id=identity, hls_size=offset, segments_done=completed,
                            segments_total=len(segments), received=offset, total=0, connections=0,
                            resumable=True, publishing=False, validator='', ranges=[])
                self._save()
            writer = TransferWriter(self, item, out, [])
            checked = offset
            def receive(mux=None):
                started = last_report = time.monotonic()
                mobile_http_diagnostics.pipeline('start', item)

                completed_here = completed
                def commit(size):
                    nonlocal checked, last_report, completed_here
                    now = time.monotonic()
                    completed_here += 1
                    with self.lock:
                        self.live_segments[item['id']] = completed_here
                    if now - last_report >= 30:
                        mobile_http_diagnostics.pipeline('progress', item, started)
                        last_report = now
                    if size - checked >= 16 * _MIB:
                        self._require_space(item, folder, _HEADROOM)
                        if item.get('private_stage'):
                            self._require_space(item, self.journal.parent, _INTERNAL_RESERVE)
                            with self.staging_lock:
                                self.staging_claims[item['id']] = _staging_claim(estimate, size)
                        checked = size
                    if mux is not None:
                        mux.commit(size)
                    if completed_here == len(segments):
                        self._finish_stage(item, 'checkpoint')
                try:
                    mobile_hls.download_segments(writer, segments, fragmented, threads, get, commit)
                finally:
                    with self.lock:
                        self.live_segments.pop(item['id'], None)
                mobile_http_diagnostics.pipeline('received', item, started)

            if target != source and mobile_remux.supports_live(source, target):
                ready = self._overlap(item, folder, out, offset, receive)
            else:
                receive()
        if (item['segments_done'] != len(segments) or item['hls_size'] != item['received']
                or part.stat().st_size != item['received'] or not item['received']):
            raise DownloadError('incomplete')
        with self.lock:
            item.update(total=item['received'], speed=0, connections=0)
        return ready

    def _overlap(self, item, folder, src, offset, receive):
        """Keep a local checkpoint, overlap output with transfer, and never expose it early."""
        token = uuid.uuid4().hex
        dest = _part(folder, {'id': token})
        keep = False
        with _open_part(dest, False) as dst:
            with self.lock:
                item.update(mux_id=token, inline_mux=True)
            try:
                with self.lock:
                    self._save()
                mux = mobile_remux.Progressive(
                    src, dst, lambda: self._check(item), self._mux_progress(item, dst),
                    offset, item['hls_ext'], item['ext'],
                )
                try:
                    receive(mux)
                    self._check(item)
                    started = time.monotonic()
                    try:
                        mux.finish()
                        sync_ms = self._verify_output(item, dst)
                        mobile_http_diagnostics.pipeline('sealed', item, started, sync_ms=sync_ms)
                    except DownloadError as exc:
                        # An unusual transport can need seekable input. Keep every
                        # committed byte and retry locally once, without network I/O.
                        if str(exc) != 'remux':
                            raise
                        mobile_http_diagnostics.pipeline('fallback', item, started)
                        return None
                    keep = True
                    return dest
                finally:
                    mux.close()
            finally:
                if not keep:
                    dst.close()
                    _delete_part(dest)
                with self.lock:
                    item.update(inline_mux=False, mux_progress=None)
                    if not keep:
                        item.pop('mux_id', None)

    def _start_transfer(self, item, folder, part, offset, threads):
        existing = part.is_file()
        with requests.Session() as session:
            session.trust_env = False
            reply = _response(session, item['url'], offset, item['validator'], self.server_port)
            if offset and reply.status_code == 416:
                # Some hosts reject Range after a URL refresh. Validate a fresh
                # stream before discarding any of the bytes we already have.
                reply.close()
                self._check(item)
                offset = 0
                reply = _response(session, item['url'], 0, '', self.server_port)
            with reply:
                mime = reply.headers.get('Content-Type', '').split(';')[0].strip().lower()
                if not offset and reply.status_code == 200 and mime in mobile_hls.PLAYLIST_MIMES:
                    raise mobile_hls.ManifestResponse(reply.url, reply.iter_content(65536))
                offset, total, validator = _range(reply, offset, item['total'], item['validator'])
                self._check(item)
                reusable = min(part.stat().st_size, item['received']) if existing else 0
                if total and shutil.disk_usage(folder.parent).free < max(0, total - reusable):
                    raise DownloadError('space')
                chunks = reply.iter_content(chunk_size=self._chunk_size(threads))
                first = next(chunks, b'')
                if not offset:
                    # A chunked response may split even the initial magic bytes.
                    prefix = bytearray(first)
                    while len(prefix) < 512:
                        self._check(item)
                        extra = next(chunks, b'')
                        if not extra:
                            break
                        prefix.extend(extra)
                    first = prefix
                if not first:
                    raise DownloadError('incomplete')
                if not offset and bytes(first[:12]).lstrip(b'\xef\xbb\xbf').startswith(b'#EXTM3U'):
                    raise mobile_hls.ManifestResponse(reply.url, chain((first,), chunks))
                ext = item['ext'] if offset else extension_for(first, reply.url)
                self._check(item)
                self._ensure_folder(item, folder)
                with _open_part(part, existing) as out:
                    if not offset:
                        out.truncate(0)
                    elif os.fstat(out.fileno()).st_size != offset:
                        raise DownloadError('changed')
                    out.seek(offset)
                    ranges = []
                    if (validator and total and threads > 1 and
                            (reply.status_code == 206 or reply.headers.get('Accept-Ranges', '').lower() == 'bytes')):
                        ranges = split_ranges(offset, total, threads)
                    # In particular, never persist a new ETag over an old, untruncated
                    # part. After a process death that would merge unrelated files.
                    with self.lock:
                        item.update(ext=ext, received=offset, total=total,
                                    validator=validator, resumable=bool(validator), publishing=False,
                                    ranges=[r.copy() for r in ranges], connections=0, speed=0)
                        self._save()
                    writer = TransferWriter(self, item, out, ranges)
                    stream = chain((first,), chunks)
                    if ranges:
                        self._parallel(writer, threads, stream)
                    else:
                        with self.lock:
                            item['connections'] = 1
                        for data in stream:
                            writer.write(data)
                        writer.checkpoint()

    def _parallel(self, writer, threads, initial=None):
        item = writer.item
        pending = [row for row in writer.ranges if row[2] < row[1]]
        if not pending:
            return

        def receive(chunks, segment):
            for data in chunks:
                remaining = segment[1] - segment[2]
                writer.write(data[:remaining], segment)
                if segment[1] == segment[2]:
                    return
            raise DownloadError('incomplete')

        def fetch(segment):
            writer.check()
            with self.lock:
                item['connections'] += 1
            try:
                if initial is not None and segment is writer.ranges[0]:
                    # Reuse the stream which established format, size and validator.
                    receive(initial, segment)
                    return
                pos, stop, tag = segment[2], segment[1], item['validator']
                with requests.Session() as session:
                    session.trust_env = False
                    with _response(session, item['url'], pos, tag, self.server_port, stop,
                                   stage='range') as reply:
                        if reply.status_code in (200, 400, 405, 416):
                            raise _SingleOnly
                        try:
                            _range(reply, pos, item['total'], tag, stop)
                        except DownloadError as exc:
                            if str(exc) == 'range':
                                raise _SingleOnly from None
                            raise
                        receive(reply.iter_content(chunk_size=self._chunk_size(threads)), segment)
            except Exception:
                writer.cancel.set()
                raise
            finally:
                with self.lock:
                    item['connections'] -= 1

        try:
            with ThreadPoolExecutor(max_workers=min(threads, len(pending)),
                                    thread_name_prefix='oa-range') as pool:
                futures = [pool.submit(fetch, segment) for segment in pending]
                for future in as_completed(futures):
                    try:
                        future.result()
                    except _Suspend:
                        # A sibling may have failed. Let the original error win.
                        continue
            self._check(item)
            if any(row[2] != row[1] for row in pending):
                raise DownloadError('incomplete')
        finally:
            writer.checkpoint()


_instance = None
_init = threading.Lock()
_restoring_database = False


def _downloads_active():
    """Called under _init. Contended publication locks count as busy, not idle."""
    queue = _instance
    if queue is None:
        return False
    if not queue.lock.acquire(blocking=False):
        return True
    try:
        return bool(queue.workers) or any(row["state"] in _ACTIVE for row in queue.items.values())
    finally:
        queue.lock.release()


def downloads_active():
    with _init:
        return _restoring_database or _downloads_active()


@contextmanager
def reserve_database_restore():
    """Close admission before checking the queue, including direct bridge calls."""
    global _restoring_database
    with _init:
        admitted = not _restoring_database
        if admitted:
            _restoring_database = True
            if _downloads_active():
                _restoring_database = admitted = False
    try:
        yield admitted
    finally:
        if admitted:
            with _init:
                _restoring_database = False


def reconcile_restored_downloads(db_path):
    """Do not claim a completed download is indexed in an older, restored DB."""
    with _init:
        queue = _instance
        if queue is None:
            # The bridge may never have been opened in this process. Check its
            # private journal while first-time activation is still excluded.
            private = os.environ.get("OPENAVER_DOWNLOAD_DIR")
            if (os.environ.get("OPENAVER_MOBILE") == "1" and private
                    and (Path(private) / "video-downloads.json").is_file()):
                _reconcile_completed(DownloadQueue(Path(private)), db_path)
            return
    _reconcile_completed(queue, db_path)


def _reconcile_completed(queue, db_path):
    from core.database import VideoRepository

    with queue.lock:
        completed = [row for row in queue.items.values() if row["state"] == "done" and row.get("path")]
        if not completed:
            return
        rows = VideoRepository(db_path).get_by_paths([row["path"] for row in completed])
        changed = False
        for row in completed:
            video = rows.get(row["path"])
            mtime = row.get("indexed_mtime")
            if (video is None or video.size_bytes != row["total"]
                    or (mtime is not None and abs((video.mtime or 0) - mtime) >= 0.00001)):
                row.update(state="unindexed", error="index", path="")
                changed = True
        if changed:
            queue._save()


def with_renamed_downloads(plan, execute):
    """Keep the private playback shortcut and the library transaction together."""
    with _init:
        queue = _instance
        if queue is None:
            return execute()
    paths = {v['db_old_uri']: v for group in plan['items'] for v in group['videos']}
    folders = {str(Path(group[key])).casefold() for group in plan['items']
               for key in ('old_folder_path', 'new_folder_path')}
    with queue.lock:
        prior = {}
        for key, job in queue.items.items():
            location = Path(job['root']) / job.get('folder_name', job['name'])
            if job['state'] != 'done' and str(location).casefold() in folders:
                return {'success': False, 'error': 'busy'}
            if job['state'] == 'done' and job.get('path') in paths:
                prior[key] = job.copy()
        if not prior:
            return execute()
        committed = persisted = False
        try:
            for key, job in prior.items():
                video = paths[job['path']]
                dest = Path(video['new_video_path'])
                queue.items[key].update(name=dest.stem, folder_name=dest.parent.name,
                                        path=video['db_new_uri'])
            queue._save()
            persisted = True
            result = execute()
            committed = result.get('success', False)
            return result
        finally:
            if not committed:
                queue.items.update(prior)
                if persisted:
                    queue._save()


def bridge(private, port, request):
    global _instance
    try:
        args = json.loads(request)
        with _init:
            if _instance is None:
                _instance = DownloadQueue(Path(str(private)), server_port=int(port))
        reply = _instance.command(args['op'], args)
    except DownloadError as exc:
        reply = {'error': str(exc)}
        if isinstance(exc, mobile_hls.ProtectedMedia) and exc.cipher:
            reply['cipher'] = exc.cipher
    except Exception:
        reply = {'error': 'io'}
    return json.dumps(reply, ensure_ascii=False)

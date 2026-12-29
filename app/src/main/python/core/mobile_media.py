"""A single, foreground-leased metadata reader for local Android video files.

Only the active gallery supplies paths. The browser can request status or retry
but cannot pass a local path to the reader. No library schema or sidecar writes.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from core.config import iter_gallery_sources
from core.path_utils import uri_to_local_fs_path
from core.video_extensions import DEFAULT_VIDEO_EXTENSIONS


def quality(width, height):
    """Match either dimension, including portrait and cropped ultrawide files."""
    long, short = max(width, height), min(width, height)
    if short <= 0:
        return ''
    for horizontal, vertical, label in (
        (7680, 4320, '8K'), (3840, 2160, '4K'), (2560, 1440, '2K'),
        (1920, 1080, 'FHD'), (1280, 720, 'HD'),
    ):
        if long >= horizontal or short >= vertical:
            return label
    return 'SD'


def _native_read(path):
    from java import jclass
    reader = jclass('dev.openaver.mobile.AndroidMediaProbe')
    return json.loads(str(reader.inspect(path)))


@dataclass(frozen=True)
class _Candidate:
    uri: str
    local: str
    root: str
    size: int
    mtime: float


def _validate_result(data):
    width, height = int(data.get('width', 0)), int(data.get('height', 0))
    if not (0 < width <= 65535 and 0 < height <= 65535):
        return {}
    info = {'width': width, 'height': height, 'tier': quality(width, height)}
    tracks = data.get('subtitle_tracks')
    if type(tracks) is int and 0 <= tracks <= 128:
        info['subtitle_tracks'] = tracks
    for key in ('codec', 'audio_codec'):
        codec = data.get(key)
        if isinstance(codec, str) and codec:
            info[key] = codec[:40]
    for key in ('audio_channels', 'audio_tracks'):
        value = data.get(key)
        if type(value) is int and 0 < value <= 128:
            info[key] = value
    for key in ('fps', 'duration_ms', 'bitrate'):
        value = data.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
            info[key] = value
    return info


def _candidates(rows, config):
    gallery = config.get('gallery') or {}
    mappings = gallery.get('path_mappings') or {}
    roots = []
    for directory in iter_gallery_sources(gallery):
        root = Path(uri_to_local_fs_path(directory.path, mappings))
        if root.is_absolute() and '..' not in root.parts:
            roots.append((root, directory.readonly))
    roots.sort(key=lambda r: len(r[0].parts), reverse=True)
    inputs = {}
    skipped = 0
    for row in rows:
        path = Path(uri_to_local_fs_path(row.path, mappings))
        parent = next((r for r in roots if path.is_relative_to(r[0])), None)
        suffix = path.suffix.lower()
        if (parent is None or parent[1] or '..' in path.parts or
                suffix not in DEFAULT_VIDEO_EXTENSIONS or suffix in ('.strm', '.iso') or
                not row.size_bytes or row.size_bytes < 0):
            skipped += 1
            continue
        inputs[row.path] = _Candidate(row.path, str(path), str(parent[0]),
                                      int(row.size_bytes), float(row.mtime or 0))
    return inputs, skipped


def _probe_one(candidate, reader, saved=None):
    """Return the physical cache key and never mutate the catalogue or the file."""
    path = Path(candidate.local)
    try:
        # No network media, virtual playlists, symlink leaves or other roots.
        real = path.resolve(strict=True)
        if (path.is_symlink() or not real.is_relative_to(Path(candidate.root).resolve(strict=True))
                or not real.is_file()):
            return candidate, {}, 'scope'
        before = real.stat()
        stamp = candidate.mtime
        if stamp > 1e16:
            stamp = stamp / 10_000_000 - 11644473600
        reason = ''
        if before.st_size != candidate.size:
            reason = 'size'
        elif stamp > 0 and abs(before.st_mtime - stamp) >= 1:
            reason = 'mtime'
        if reason:
            # A completed download or a removable-volume timestamp can differ
            # from the old scan. Never associate the result with the old stamp.
            if not before.st_size or time.time() - before.st_mtime < 15:
                return candidate, {}, 'changing'
            candidate = replace(candidate, size=before.st_size, mtime=before.st_mtime)
            if saved and saved[:2] == (candidate.size, candidate.mtime) and saved[2]:
                return candidate, saved[2], 'disk_cache'
        facts = _validate_result(reader(str(real)))
        after = real.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                after.st_size, after.st_mtime_ns, after.st_ino):
            return candidate, {}, 'changing'
        return candidate, facts, reason if facts else 'format'
    except FileNotFoundError:
        return candidate, {}, 'missing'
    except PermissionError:
        return candidate, {}, 'permission'
    except OSError:
        return candidate, {}, 'io'
    except Exception:
        return candidate, {}, 'reader'


def _diagnostic(reason, success):
    if not reason:
        return
    try:
        # Fixed codes only. Never expose paths, identifiers or exception text.
        print('OA_MEDIA ' + json.dumps({'reason': reason, 'ok': success}), flush=True)
    except (OSError, ValueError):
        pass


class MediaIndex:
    """Cache successful tracks on disk. Failures wait for an explicit retry this session."""

    def __init__(self, cache, reader=_native_read):
        self.cache = Path(cache)
        self.reader = reader
        self._lock = threading.Lock()
        self._items = {}
        self._scope = None
        self._snapshot_key = None
        self._results = {}
        self._pending = {}
        self._skipped = 0
        self._revision = 0
        self._lease = 0.
        self._running = False
        self._stopped = False
        self._active = None
        self._choices = {}
        self._saved = self._load()

    def _load(self):
        if not self.cache.is_file():
            return {}
        try:
            with closing(sqlite3.connect(self.cache, timeout=.3)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='choices'").fetchone():
                    self._choices = dict(db.execute("SELECT uri,stamp FROM choices"))
                rows = db.execute("SELECT uri,size,mtime,facts FROM media")
                return {p: (size, stamp, facts) for p, size, stamp, raw in rows
                        if (facts := _validate_result(json.loads(raw)))}
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            return {}

    def choose(self, uri):
        """Remember a user's version only for a known member of the library."""
        with self._lock:
            if uri not in self._items:
                return False
            stamp = time.time_ns()
            self._choices[uri] = stamp
            self._revision += 1
        try:
            with closing(sqlite3.connect(self.cache, timeout=.5)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS choices (uri TEXT PRIMARY KEY, stamp INTEGER)")
                db.execute("INSERT OR REPLACE INTO choices VALUES(?, ?)", (uri, stamp))
        except sqlite3.Error:
            pass
        return True

    def choices(self):
        with self._lock:
            return dict(self._choices)

    def _persist(self, candidate, info):
        try:
            with closing(sqlite3.connect(self.cache, timeout=.5)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS media (uri TEXT PRIMARY KEY, "
                           "size INTEGER, mtime REAL, facts TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO media VALUES (?, ?, ?, ?)",
                           (candidate.uri, candidate.size, candidate.mtime, json.dumps(info)))
        except (OSError, sqlite3.Error):
            pass  # Still usable for this process if private storage is full.

    def register(self, rows, config, *, partial=False, snapshot_key=None):
        gallery = config.get('gallery') or {}
        scope = (tuple((src.path, src.readonly) for src in iter_gallery_sources(gallery)),
                 tuple(sorted((gallery.get('path_mappings') or {}).items())))
        with self._lock:
            if (not partial and snapshot_key is not None and scope == self._scope
                    and self._snapshot_key == snapshot_key):
                return
            compare = (not partial and scope == self._scope and self._snapshot_key is not None
                       and self._skipped == 0)
        if compare:
            # A rating, label or cast edit changes the DB revision, but does
            # not change which files the media reader can inspect. Compare
            # every input and fall back to normal validation on any mismatch.
            rows = tuple(rows)
            with self._lock:
                if (scope == self._scope and self._snapshot_key is not None and not self._skipped
                        and len(rows) == len(self._items)
                        and all(r.path == item.uri and r.size_bytes == item.size
                                and (r.mtime or 0) == item.mtime
                                for r, item in zip(rows, self._items.values()))):
                    self._snapshot_key = snapshot_key
                    return
        inputs, skipped = _candidates(rows, config)
        with self._lock:
            if partial and self._scope == scope:
                inputs = {**self._items, **inputs}
                skipped = max(self._skipped, skipped)
            self._scope = scope
            self._snapshot_key = None if partial else snapshot_key
            if inputs == self._items and skipped == self._skipped:
                return
            self._items = inputs
            self._skipped = skipped
            self._results = {}
            self._pending = {}
            for uri, candidate in inputs.items():
                cached = self._saved.get(uri)
                if cached and cached[:2] == (candidate.size, candidate.mtime):
                    self._results[uri] = cached[2]
                elif candidate != self._active:
                    self._pending[uri] = candidate
            self._revision += 1

    def snapshot(self):
        with self._lock:
            return dict(self._results)

    def status(self):
        with self._lock:
            ready = sum(bool(v) for v in self._results.values())
            count = len(self._items)
            return {'total': count, 'ready': ready, 'failed': len(self._results) - ready,
                    'pending': count - len(self._results), 'skipped': self._skipped,
                    'revision': self._revision, 'running': self._running}

    def pulse(self, *, active, retry=False, refresh_tracks=False):
        """Only run with a short renewable UI lease. Background/playing = no lease."""
        with self._lock:
            self._lease = time.monotonic() + 8 if active else 0
            if retry or refresh_tracks:
                for uri in [p for p, v in self._results.items()
                            if (retry and not v) or (refresh_tracks and v and 'subtitle_tracks' not in v)]:
                    self._pending[uri] = self._items[uri]
                    self._results.pop(uri)
                    self._saved.pop(uri, None)
                self._revision += 1
            if active and not self._running and self._pending and not self._stopped:
                self._running = True
                threading.Thread(target=self._work, name='media-library', daemon=True).start()
        return self.status()

    def stop(self):
        with self._lock:
            self._stopped = True
            self._lease = 0

    def _work(self):
        while True:
            with self._lock:
                if not self._pending or self._lease <= time.monotonic() or self._stopped:
                    self._running = False
                    return
                uri = next(iter(self._pending))
                candidate = self._pending.pop(uri)
                self._active = candidate
                cached = self._saved.get(uri)
            physical, facts, reason = _probe_one(candidate, self.reader, cached)
            _diagnostic(reason, bool(facts))
            with self._lock:
                current = self._items.get(uri) == candidate and not self._stopped
            if current and facts and reason != 'disk_cache':
                self._persist(physical, facts)
            with self._lock:
                self._active = None
                if self._items.get(uri) == candidate and not self._stopped:
                    self._saved[uri] = (physical.size, physical.mtime, facts)
                    self._results[uri] = facts
                    self._revision += 1
            time.sleep(.065)


_index_lock = threading.Lock()
_index = None


def pause_playback():
    """Give a Range request immediate priority before the next UI pulse."""
    with _index_lock:
        if _index is not None:
            _index.pulse(active=False)


def library_index(db_path):
    """Derived cache lives beside, never inside, the main library database."""
    global _index
    path = Path(db_path).with_suffix('.media-v1.sqlite')
    with _index_lock:
        if _index is None or _index.cache != path:
            if _index is not None:
                _index.stop()
            _index = MediaIndex(path)
        return _index

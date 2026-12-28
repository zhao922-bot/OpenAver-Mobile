"""Lossless on-device HLS remuxing, confined to two borrowed file descriptors."""
from __future__ import annotations

import ctypes
import math
import os
import threading
from functools import lru_cache
from pathlib import Path

from core.mobile_transfer import DownloadError, Suspended

_CONTAINERS = {'.ts': 1, '.mp4': 2, '.mkv': 3}
_PROGRESS = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int)
_READY = ctypes.CFUNCTYPE(ctypes.c_int64, ctypes.c_int64)


class Remaining:
    """Elapsed-time estimate. Hide stale numbers on a stalled volume."""
    def __init__(self, start):
        self.start = self.changed = start
        self.last = 0

    def estimate(self, percent, now):
        if percent >= 100:
            return 0
        if percent > self.last:
            self.last, self.changed = percent, now
        elapsed = now-self.start
        if percent <= 0 or elapsed < 1 or now-self.changed > 30:
            return None
        return max(1, math.ceil(elapsed * (100-percent) / percent))


def preference(value):
    if value not in ('auto', 'mp4', 'ts', 'mkv'):
        raise DownloadError('output')
    return value


def extension(source, choice):
    if source not in ('.mp4', '.ts'):
        raise DownloadError('format')
    return source if preference(choice) == 'auto' else '.' + choice


@lru_cache(maxsize=2)
def _library(live=False):
    # Use only the runtime's private install directory, never a media directory.
    sibling = os.environ.get('OPENAVER_NATIVE_LIB')
    if not sibling or not os.path.isabs(sibling):
        raise DownloadError('remux')
    lib = ctypes.CDLL(str(Path(sibling).with_name('libopenaver_remux.so')))
    fn = lib.openaver_remux_live if live else lib.openaver_remux
    fn.argtypes = ([ctypes.c_int, ctypes.c_int, _READY] if live else
                   [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, _PROGRESS])
    fn.restype = ctypes.c_int
    return fn


def convert(src, dst, before, after, progress):
    # ctypes callbacks must not let Python exceptions escape into C.
    interrupted = None

    def check(percent):
        nonlocal interrupted
        try:
            progress(percent)
            return 0
        except BaseException as exc:
            interrupted = exc
            return 1

    try:
        status = _library()(src.fileno(), dst.fileno(), _CONTAINERS[before],
                            _CONTAINERS[after], _PROGRESS(check))
    except (OSError, AttributeError, MemoryError, ctypes.ArgumentError):
        raise DownloadError('remux') from None
    if interrupted is not None:
        raise interrupted
    if status == 1:
        raise Suspended
    if status:
        raise DownloadError({-2: 'space', -3: 'io'}.get(status, 'remux'))


def convert_live(src, dst, advance):
    """Borrow both descriptors. The native TS reader uses position-independent reads."""
    def ready(offset):
        try:
            return advance(offset)
        except BaseException:
            return -1

    try:
        status = _library(True)(src.fileno(), dst.fileno(), _READY(ready))
    except (OSError, AttributeError, MemoryError, ctypes.ArgumentError):
        raise DownloadError('remux') from None
    if status:
        raise DownloadError({-2: 'space', -3: 'io'}.get(status, 'remux'))


class Progressive:
    """Allow the muxer to consume the committed TS prefix while the writer continues."""
    def __init__(self, src, dst, check, report, initial):
        self.src, self.dst = src, dst
        self.check, self.report = check, report
        self.cv = threading.Condition()
        self.committed = initial
        self.read = 0
        self.finished = self.abort = False
        self.error = 'remux'
        self.worker = threading.Thread(target=self._convert, name='oa-stream-copy', daemon=True)
        self.worker.start()

    def _advance(self, pos):
        with self.cv:
            self.read = pos
            while not self.abort and pos == self.committed and not self.finished:
                self.check()
                self.cv.wait(.3)
            if self.abort or pos > self.committed:
                return -1
            self.check()
            return self.committed if pos < self.committed else 0

    def _convert(self):
        try:
            convert_live(self.src, self.dst, self._advance)
            if self.finished and self.read == self.committed:
                self.error = ''
        except DownloadError as exc:
            self.error = str(exc)
        except Exception:
            self.error = 'remux'

    def commit(self, size):
        if self.worker.is_alive():
            self.src.flush()
            with self.cv:
                self.committed = size
                self.cv.notify()

    def finish(self):
        with self.cv:
            self.finished = True
            self.cv.notify()
        while self.worker.is_alive():
            self.check()
            self.report(min(99, self.read*100//max(1, self.committed)))
            self.worker.join(.2)
        if self.error:
            raise DownloadError(self.error)

    def close(self):
        with self.cv:
            self.abort = True
            self.cv.notify()
        self.worker.join()

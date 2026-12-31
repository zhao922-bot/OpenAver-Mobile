"""Bounded direct file transfers. No network clients or device paths are stored here."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque

from core import mobile_http_diagnostics as diagnostics


class DownloadError(Exception):
    """Safe, localizable code. Never return the HTTP client's exceptions to Flutter."""


class Suspended(Exception):
    pass


class RetryWindow:
    """One congestion window per download. Never exceed the user's thread limit."""
    def __init__(self, owner, item, limit, stage):
        self.owner, self.item, self.stage = owner, item, stage
        self.maximum = self.limit = limit
        self.last_drop = float('-inf')
        self.successes = 0
        with owner.lock:
            item['thread_limit'] = limit

    def _adjust(self, count, reason):
        if count != self.limit:
            self.limit = self.item['thread_limit'] = count
            diagnostics.transfer_event('concurrency', self.stage, reason, threads=count)

    def stable(self):
        with self.owner.lock:
            self.successes += 1
            if self.limit < self.maximum and self.successes >= max(3, self.limit * 2):
                self.successes = 0
                self._adjust(self.limit + 1, 'stable')

    def backoff(self, attempt, reason, check, *, sequence=0, stage=None, budget=5):
        stage = stage or self.stage
        check()
        with self.owner.lock:
            now = time.monotonic()
            self.successes = 0
            # Multiple concurrent failures from a single outage count as one signal.
            if now - self.last_drop >= 1.0:
                self._adjust(max(1, self.limit // 2), reason)
                self.last_drop = now
            self.item.update(network_reason=reason, speed=0)
            if attempt >= budget or reason == 'tls':
                diagnostics.transfer_event('failure', stage, reason, sequence=sequence,
                                           retry=attempt, threads=self.limit)
                return False
            delay = (.4, 1, 2, 4, 8)[attempt] + (sequence % 7) * .025
            end = now + delay
            self.item.update(retry_until=max(self.item.get('retry_until', 0), end),
                             retries=self.item.get('retries', 0) + 1)
            diagnostics.transfer_event('retry', stage, reason, sequence=sequence,
                                       retry=attempt+1, delay=delay, threads=self.limit)
        while True:
            check()
            remaining = end - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(.1, remaining))


DEFAULTS = {'max_files': 1, 'threads': 4, 'limit_kib': 0}


def settings(raw):
    result = {}
    for key, (low, high) in (('max_files', (1, 6)), ('threads', (1, 16)),
                             ('limit_kib', (0, 1024 * 1024))):
        value = raw.get(key)
        if type(value) is not int or not low <= value <= high:
            raise DownloadError('settings')
        result[key] = value
    return result


# Do not keep a previous high rate or ETA visible during silent stalls.
SPEED_IDLE_SECONDS = 4.0


class TransferEstimate:
    """Recent progress on the current connection, in bytes or media segments.

    Queue observers sample the actual transfer. No absolute clocks, estimates
    or partial HLS writes go into the restart journal.
    """
    def __init__(self):
        self.points = deque(maxlen=80)
        self.epoch = None

    def remaining(self, done, total, now, epoch):
        if total <= 0 or done >= total:
            self.points.clear()
            return None
        if self.epoch != epoch or (self.points and (
                done < self.points[-1][1] or now - self.points[-1][0] > 18)):
            self.points.clear()
        self.epoch = epoch
        if not self.points or (done > self.points[-1][1] and now - self.points[-1][0] >= .4):
            self.points.append((now, done))
        while len(self.points) > 2 and now - self.points[1][0] > 30:
            self.points.popleft()
        start, baseline = self.points[0]
        elapsed = now - start
        if done <= baseline or elapsed < 1.5:
            return None
        return max(1, math.ceil((total - done) * elapsed / (done - baseline)))


class Bandwidth:
    """One FIFO token bucket shared by every file and range, adjustable in flight."""

    def __init__(self, limit_kib):
        self.cv = threading.Condition()
        self.waiters = deque()
        self.rate = None
        self.set_limit(limit_kib)

    def set_limit(self, limit_kib):
        with self.cv:
            if self.rate == limit_kib * 1024:
                return
            self.rate = limit_kib * 1024
            self.budget = 0
            self.at = time.monotonic()
            self.cv.notify_all()

    def take(self, size, check):
        if not self.rate:
            return size
        ticket = object()
        with self.cv:
            self.waiters.append(ticket)
            try:
                while self.rate:
                    check()
                    if self.waiters[0] is not ticket:
                        self.cv.wait(.15)
                        continue
                    now = time.monotonic()
                    # Bound bursts after idle periods and rotate between streams.
                    self.budget = min(self.rate / 8, self.budget + self.rate * (now - self.at))
                    self.at = now
                    amount = min(size, max(32, self.rate // (12 + len(self.waiters) * 3)))
                    if self.budget >= amount:
                        self.budget -= amount
                        return amount
                    self.cv.wait(min(.1, (amount - self.budget) / self.rate))
                return size
            finally:
                self.waiters.remove(ticket)
                self.cv.notify_all()


def split_ranges(offset, total, threads):
    # [start, exclusive end, next byte]. Keep very small files on one connection.
    count = min(threads, (total - offset) // (384 * 1024))
    if count < 2:
        return []
    edges = [offset + (total - offset) * k // count for k in range(count + 1)]
    return [[a, b, a] for a, b in zip(edges, edges[1:])]


def resumed_ranges(item, size):
    """Only committed range cursors describe a sparse file. Its length is not progress."""
    ranges = [list(part) for part in item['ranges']]
    end = ranges[0][0]
    if not 0 <= end <= size <= item['total'] or not item['validator']:
        raise DownloadError('changed')
    for start, stop, pos in ranges:
        if start != end or not start <= pos <= stop or (pos > start and pos > size):
            raise DownloadError('changed')
        end = stop
    if end != item['total']:
        raise DownloadError('changed')
    return ranges


class TransferWriter:
    """Share one seekable FD (including SAF) and journal only flushed range cursors."""

    def __init__(self, queue, item, output, ranges):
        self.queue = queue
        self.item = item
        self.output = output
        self.ranges = ranges
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.start = self.saved = time.monotonic()
        self.bytes = 0

    def check(self):
        if self.cancel.is_set():
            raise Suspended
        self.queue._check(self.item)

    def checkpoint(self):
        # Called under the write lock or after every writer has joined.
        self.output.flush()
        os.fsync(self.output.fileno())
        if self.ranges:
            with self.queue.lock:
                self.item['ranges'] = [row.copy() for row in self.ranges]
                self.queue._save()
        self.saved = time.monotonic()

    def observe(self, count):
        if count <= 0:
            return
        with self.queue.lock:
            now = time.monotonic()
            key = self.item["id"]
            previous = self.queue.last_progress.get(key, self.start)
            self.queue.last_progress[key] = now
            if now - previous >= SPEED_IDLE_SECONDS:
                self.start, self.bytes = now, 0
                self.item["speed"] = 0
                self.queue.estimates.pop(key, None)
            self.bytes += count
            if now - self.start >= .65:
                self.item['speed'] = int(self.bytes / (now - self.start))
                self.bytes = 0
                self.start = now

    def write(self, data, segment=None):
        view = memoryview(data)
        while view:
            self.check()
            count = self.queue.bandwidth.take(len(view), self.check)
            with self.lock:
                self.check()
                item = self.item
                if segment is not None:
                    if segment[2] + count > segment[1]:
                        raise DownloadError('range')
                    self.output.seek(segment[2])
                if item['total'] and item['received'] + count > item['total']:
                    raise DownloadError('incomplete')
                if self.output.write(view[:count]) != count:
                    raise DownloadError('io')
                if segment is not None:
                    segment[2] += count
                now = time.monotonic()
                with self.queue.lock:
                    item['received'] += count
                self.observe(count)
                if self.ranges and now - self.saved >= 3:
                    self.checkpoint()
            view = view[count:]

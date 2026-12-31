"""One user-driven WebView verification at a time per mobile shell.

The status here is an observation, never a grant. Only WebView keeps cookies.
Every lookup still has to succeed at its selected site.
"""
from __future__ import annotations

import contextvars
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from core.cf_transport import CfChallengeRequired, CfTransportUnavailable


def failure_state(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, CfChallengeRequired):
        return 'required'
    if isinstance(exc, CfTransportUnavailable):
        return {
            'HTTP 403': 'denied',
            'HTTP 429': 'limited',
            'HTTP 503': 'server_error',
            'Verification closed': 'closed',
            'Result delivery failed': 'delivery_failed',
        }.get(str(exc), 'unavailable')
    return 'unavailable'


def failure_label(state):
    return {
        'denied': 'source_access_denied',
        'limited': 'source_rate_limited',
        'server_error': 'source_temporarily_unavailable',
        'closed': 'source_verification_closed',
        'delivery_failed': 'source_delivery_failed',
        'timeout': 'tag_source_cf_timeout',
        'required': 'tag_source_cf_rejected',
    }.get(state, 'tag_source_cf_unavailable')


@dataclass
class _Flight:
    state: str = 'queued'
    waiters: int = 0
    detached: bool = False
    done: threading.Event = field(default_factory=threading.Event)
    stop: threading.Event = field(default_factory=threading.Event)


class Ticket:
    """Each caller can leave without cancelling another caller's verification."""
    def __init__(self, pool, flight):
        self._pool = pool
        self._flight = flight
        self.done = flight.done
        self._released = False

    def wait(self, cancel):
        while not cancel.is_set():
            if self.done.wait(.05):
                return 'cancelled' if cancel.is_set() else self._flight.state
        return 'cancelled'

    def release(self):
        with self._pool.changed:
            if self._released:
                return
            self._released = True
            self._flight.waiters -= 1
            if not self._flight.waiters and not self._flight.detached and not self.done.is_set():
                self._flight.stop.set()
                self._pool.changed.notify_all()


class Sessions:
    def __init__(self):
        self.changed = threading.Condition()
        self._pending: dict[tuple, _Flight] = {}
        self._active: dict[object, _Flight] = {}
        self._observed = OrderedDict()
        self._sequence = 0

    def status(self, key, site):
        with self.changed:
            active = self._pending.get((key, site))
            state, stamp, _ = self._observed.get((key, site), ('unknown', None, 0))
            return {'state': active.state if active else state, 'checked_at': stamp}

    def _record(self, pair, state, *, completed=False):
        # Retain neither URLs, identifiers nor site-supplied error text.
        generation = self._observed.get(pair, (None, None, 0))[2]
        if completed:
            self._sequence += 1
            generation = self._sequence
        self._observed[pair] = (state, int(time.time()), generation)
        self._observed.move_to_end(pair)
        if len(self._observed) > 128:
            self._observed.popitem(last=False)

    def generation(self, key, site):
        with self.changed:
            return self._observed.get((key, site), (None, None, 0))[2]

    def observe(self, key, site, state, *, generation=None):
        with self.changed:
            if (key, site) not in self._pending and (
                    generation is None or self.generation(key, site) == generation):
                self._record((key, site), state)

    def checking(self, key, site):
        with self.changed:
            return (key, site) in self._pending

    def abandon(self, key, site):
        # Only release the legacy browser's share. Android callers own tickets.
        with self.changed:
            task = self._pending.get((key, site))
            if task and task.detached:
                task.detached = False
                if not task.waiters:
                    task.stop.set()
                    self.changed.notify_all()

    def begin(self, key, site, transport, origin, *, check=False, poll=.5, timeout=240,
              generation=None, detached=False):
        pair = key, site
        with self.changed:
            flight = self._pending.get(pair)
            last = self._observed.get(pair)
            if flight is None and generation is not None and last and generation != last[2]:
                # A response queued before a concurrent verification finished
                # must not open a second overlay on delivery.
                flight = _Flight(state=last[0])
                flight.done.set()
            if flight is None or flight.stop.is_set():
                # A cancelled dialog can still be closing on Android. Queue a
                # fresh check, keeping the shell busy until cleanup completes.
                flight = self._pending[pair] = _Flight()
                ctx = contextvars.copy_context()
                worker = threading.Thread(
                    target=ctx.run, args=(self._run, pair, flight, transport, origin, check, poll, timeout),
                    name='cf-verification', daemon=True,
                )
                try:
                    worker.start()
                except RuntimeError:
                    del self._pending[pair]
                    raise CfTransportUnavailable('Verification worker unavailable') from None
            if detached:
                flight.detached = True
                return None
            flight.waiters += 1
            return Ticket(self, flight)

    def _first(self, pair):
        if pair[0] in self._active:
            return False
        return next((p for p in self._pending if p[0] == pair[0]), None) == pair

    def _run(self, pair, flight, transport, origin, check, poll, timeout):
        site = pair[1]
        deadline = time.monotonic() + timeout
        result = 'timeout'
        opened = False
        try:
            with self.changed:
                if not self.changed.wait_for(
                        lambda: flight.stop.is_set() or self._first(pair), timeout=timeout):
                    return
                if flight.stop.is_set():
                    return
                self._active[pair[0]] = flight
                flight.state = 'checking' if check else 'verifying'
            if check:
                try:
                    result = 'ready' if transport.check_site(origin, site) else 'unavailable'
                    return
                except CfChallengeRequired:
                    with self.changed:
                        flight.state = 'verifying'
            if flight.stop.is_set() or time.monotonic() >= deadline:
                return
            opened = True
            transport.begin_solve(origin, site)
            while not flight.stop.is_set() and time.monotonic() < deadline:
                if transport.is_ready(site):
                    result = 'ready'
                    return
                flight.stop.wait(min(poll, max(0, deadline - time.monotonic())))
        except Exception as exc:
            result = failure_state(exc)
        finally:
            if opened and result != 'ready':
                close = getattr(transport, 'cancel_solve', None)
                if close:
                    try:
                        close(site)
                    except Exception:
                        pass  # An already closed or detached shell needs no further action.
            with self.changed:
                if flight.stop.is_set():
                    result = 'closed'
                flight.state = result
                if self._active.get(pair[0]) is flight:
                    del self._active[pair[0]]
                if self._pending.get(pair) is flight:
                    self._record(pair, result, completed=True)
                    del self._pending[pair]
                flight.done.set()
                self.changed.notify_all()

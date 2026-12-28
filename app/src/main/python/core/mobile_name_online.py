"""Consent-bound title checks. Only local catalogue numbers enter the worker.

The latest job lives in process memory. It is independent of the HTTP request
and holds no database connection, paths to individual films or scraper cards.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from contextlib import closing

from core import dmm_prefetched
from core.cf_transport import CfChallengeRequired, CfTransportUnavailable
from core.metatube.state import metatube_state
from core.mobile_name_check import CheckError, missing_numbers, remote_title
from core.scrapers.errors import SourceBlocked, SourceParseEmpty
from core.scrapers.d2pass import is_d2pass_number
from core.scrapers.dmm import DMMScraper, _MAX_DETAILS
from core.scrapers import source_health
from core.scrapers.utils import SOURCE_NAMES, SOURCE_ORDER
from core.source_settings import get_enabled_source_ids

INTERVAL = 0.6
_REPORT_TTL = 30 * 60
_ACTIVE = ('running', 'cancelling')
CACHE_TTL = 30 * 24 * 60 * 60
CACHE_LIMIT = 4096
_clock = time.time


class TitleCache:
    """Small private, best-effort cache. Never store paths, local titles or failed lookups."""

    def __init__(self, db):
        self.path = db.with_suffix('.original-titles.sqlite3')

    def _index(self, pool):
        """Take one short-lived snapshot, never holding a connection during a scan."""
        if not pool or not self.path.is_file():
            return {}
        now = int(_clock())
        try:
            with closing(sqlite3.connect(self.path, timeout=0.3)) as conn:
                rows = conn.execute(
                    'SELECT provider, number, title FROM originals '
                    'WHERE saved > ? AND saved <= ? ORDER BY saved DESC LIMIT ?',
                    (now - CACHE_TTL, now, CACHE_LIMIT),
                )
                return {(sid, number): title for sid, number, title in rows if sid in pool}
        except (OSError, sqlite3.Error, ValueError, TypeError):
            return {}

    def reader(self, pool):
        # A local check only asks after the actual sidecar, ID, database and
        # manual confirmations have been checked. Avoid reading SQLite at all
        # when no title is missing, and validate only the requested rows.
        index = None

        def find(number):
            nonlocal index
            if index is None:
                index = self._index(pool)
            for sid in pool:
                raw = index.get((sid, number))
                if not raw or not _accepts(sid, number):
                    continue
                title = remote_title(dict(number=number, original_title=raw), number)
                if title and title == raw:
                    return dict(title=title, provider=SOURCE_NAMES.get(sid, sid), cached=True)
            return None

        return find

    def read(self, pool, numbers):
        find = self.reader(pool)
        return {n: answer for n in numbers if (answer := find(n))}

    def store(self, sid, number, title):
        if not title or remote_title(dict(number=number, original_title=title), number) != title:
            return
        now = int(_clock())
        try:
            with closing(sqlite3.connect(self.path, timeout=0.3)) as conn, conn:
                conn.execute(
                    'CREATE TABLE IF NOT EXISTS originals (provider TEXT NOT NULL, number TEXT NOT NULL, '
                    'title TEXT NOT NULL, saved INTEGER NOT NULL, PRIMARY KEY (provider,number))'
                )
                conn.execute('CREATE INDEX IF NOT EXISTS originals_by_time ON originals(saved)')
                conn.execute(
                    'DELETE FROM originals WHERE saved <= ? OR saved > ?', (now - CACHE_TTL, now)
                )
                conn.execute(
                    'INSERT OR REPLACE INTO originals VALUES(?,?,?,?)', (sid, number, title, now)
                )
                conn.execute(
                    'DELETE FROM originals WHERE rowid IN (SELECT rowid FROM originals '
                    'ORDER BY saved DESC, rowid DESC LIMIT -1 OFFSET ?)',
                    (CACHE_LIMIT,),
                )
        except (OSError, sqlite3.Error, ValueError, TypeError):
            # Saving an already validated result is optional, even on a full disk.
            pass


def providers():
    """Use the configured automatic pool, excluding manual-only browser sources."""
    enabled = get_enabled_source_ids(availability_map=metatube_state.routing_availability_map())
    return tuple(
        dict.fromkeys(
            sid
            for sid in enabled
            if isinstance(sid, str) and (sid in SOURCE_ORDER or sid.startswith('metatube:'))
        )
    )


def options(pool):
    return [dict(id=sid, name=SOURCE_NAMES.get(sid, sid)) for sid in pool]


def select(source, shown):
    active = providers()
    if source == 'auto':
        # Do not include providers enabled after the confirmation was displayed.
        pool = tuple(s for s in shown if s in active)
        if not pool:
            raise CheckError('no_sources')
        return pool
    if source not in shown or source not in active:
        raise CheckError('no_sources')
    return (source,)


def _accepts(sid, number):
    """Avoid sending unrelated catalogue numbers to single-format providers."""
    if sid == 'fc2':
        return number.startswith('FC2-') and number[4:].isdigit()
    if sid == 'heyzo':
        return number.startswith('HEYZO-') and number[6:].isdigit()
    if sid == 'd2pass':
        return is_d2pass_number(number)
    return True


class Resolver:
    """One source at a time, only until an exact original is found."""

    def __init__(self, search, pool, *, cache=None, force_refresh=False):
        self.search = search
        self.pool = pool
        self.failures = {}
        self.suspended = set()
        self.stop = threading.Event()
        self.stop_reason = ''
        self.cache = cache
        self.force_refresh = force_refresh

    def cached_answers(self, numbers):
        return {} if self.force_refresh or not self.cache else self.cache.read(self.pool, numbers)

    def __call__(self, number):
        return self.cached_answers({number}).get(number) or self.query(number)

    def refresh_sources(self):
        """Recheck the approved sources without adding newly enabled providers."""
        active = providers()
        self.suspended.update(sid for sid in self.pool if sid not in active)
        for sid in self.pool:
            if source_health.paused(sid):
                self.suspended.add(sid)
                self.stop_reason = 'version_rejected'
        if all(sid in self.suspended for sid in self.pool):
            self.stop_reason = self.stop_reason or 'disabled'
            return False
        return True

    def prefetch_titles(self, numbers):
        # select() already restricted the pool to the confirmed choice. Do not
        # send a later source numbers that an earlier one might have answered.
        first = next((sid for sid in self.pool if sid not in self.suspended), None)
        if first != 'dmm':
            return {}
        try:
            return DMMScraper().search_many(
                numbers, title_only=True, cancel_event=self.stop,
                allowed=lambda: self.refresh_sources() and 'dmm' not in self.suspended,
            )
        except Exception:
            # Fall back to the regular single-source resolver for unknown keys.
            return {}

    def query(self, number):
        reason = 'notFound'
        for sid in self.pool:
            if self.stop.is_set():
                break
            if sid in self.suspended or not _accepts(sid, number):
                continue
            try:
                metadata = self.search(
                    number, source=sid, javbus_lang='ja', surface_access_errors=True, title_only=True
                )
                self.failures[sid] = 0
                if not metadata:
                    continue
                title = remote_title(metadata, number)
                if title:
                    if self.cache:
                        self.cache.store(sid, number, title)
                    return dict(title=title, provider=SOURCE_NAMES.get(sid, sid))
                reason = 'unverified'
            except source_health.VersionRejected:
                self.suspended.add(sid)
                reason = self.stop_reason = 'version_rejected'
            except SourceParseEmpty:
                reason = 'unverified'
            except (SourceBlocked, CfChallengeRequired, CfTransportUnavailable):
                # Do not keep hitting a rate-limited site or launch a browser.
                self.suspended.add(sid)
                self.stop_reason = 'blocked'
                reason = 'offline'
            except Exception:
                self.failures[sid] = self.failures.get(sid, 0) + 1
                if self.failures[sid] >= 3:
                    self.suspended.add(sid)
                    self.stop_reason = 'offline'
                reason = 'offline'
        if reason == 'notFound' and all(s in self.suspended for s in self.pool):
            reason = 'version_rejected' if self.stop_reason == 'version_rejected' else 'offline'
        return dict(reason=reason)


class _Job:
    def __init__(self, owner, numbers, source, resolver, known, subset=None):
        self.owner = owner
        self.token = uuid.uuid4().hex
        self.resolver = resolver
        self.source = source
        self.answers = known
        self.matched = len(known)
        self.reused = len(known)
        self.cached = self.failed = self.unverified = 0
        self.stop_reason = ''
        self.total = len(numbers)
        self.subset = subset
        self.prior = {}
        self.remaining = sorted(numbers - known.keys())
        self.state = 'running'
        self.updated = time.monotonic()

    def record(self, number, answer):
        self.answers[number] = answer
        if answer.get('title'):
            self.matched += 1
            self.cached += int(bool(answer.get('cached')))
        elif answer.get('reason') in ('offline', 'version_rejected'):
            self.failed += 1
        else:
            self.unverified += 1

    def status(self):
        return dict(
            job_id=self.token,
            state=self.state,
            source=self.source,
            total=self.total,
            missing_only=self.subset is not None,
            done=len(self.answers),
            matched=self.matched,
            failed=self.failed,
            unverified=self.unverified,
            pending=self.total - len(self.answers),
            cached=self.cached,
            reused=self.reused,
            stop_reason=self.stop_reason,
        )


class Jobs:
    def __init__(self):
        self._lock = threading.Lock()
        self._job = None

    def _current(self, owner):
        job = self._job
        if job is None or job.owner != owner:
            return None
        if job.state not in _ACTIVE and time.monotonic() - job.updated > _REPORT_TTL:
            self._job = None
            return None
        return job

    def latest(self, owner):
        with self._lock:
            job = self._current(owner)
            return job.status() if job else None

    def start(self, owner, snapshot, current, source, search, *, retry=False, force_refresh=False,
              missing_only=False):
        if snapshot['scope'] != current['scope'] or snapshot['catalog'] != current['catalog']:
            raise CheckError('changed')
        numbers = set(current['catalog'].values())
        subset = None
        if missing_only:
            if snapshot['online'] is not None or retry:
                raise CheckError('selection')
            subset = missing_numbers(snapshot)
            # Never expand the approved scope or query an entry which has
            # obtained local evidence since it was shown for confirmation.
            if not subset or missing_numbers(current) != subset:
                raise CheckError('changed')
            numbers &= subset
        known = {}
        if retry:
            if not snapshot['online']:
                raise CheckError('selection')
            subset = snapshot['online'].get('numbers')
            if subset is not None:
                numbers &= subset
            known = {
                n: a for n, a in snapshot['online']['answers'].items() if n in numbers and a.get('title')
            }
        if not numbers - known.keys():
            raise CheckError('selection')
        resolver = Resolver(
            search,
            select(source, snapshot['providers']),
            cache=TitleCache(owner[0]),
            force_refresh=force_refresh,
        )
        job = _Job(owner, numbers, source, resolver, known, subset)
        if retry:
            job.prior = {
                n: a
                for n, a in snapshot['online']['answers'].items()
                if n in numbers and not a.get('title')
            }
        # A single bounded read on the request worker avoids both artificial
        # inter-request delays and a status poll for a fully cached run.
        hits = resolver.cached_answers(set(job.remaining))
        for number, answer in hits.items():
            job.record(number, answer)
        remaining = []
        for number in job.remaining:
            if number in hits:
                continue
            if any(_accepts(sid, number) for sid in resolver.pool):
                remaining.append(number)
            else:
                job.record(number, dict(reason='notFound'))
        job.remaining = remaining
        with self._lock:
            if self._job and self._job.state in _ACTIVE:
                raise CheckError('busy')
            if not job.remaining:
                job.state = 'completed'
                job.resolver = None
                job.prior.clear()
                self._job = job
                return job.status()
            worker = threading.Thread(target=self._run, args=(job,), daemon=True, name='original-titles')
            previous = self._job
            self._job = job
            try:
                worker.start()
            except RuntimeError:
                self._job = previous
                raise CheckError('busy') from None
            return job.status()

    def _run(self, job):
        resolver = job.resolver
        ending = 'completed'
        outcomes = {}
        delay = False
        try:
            for index, number in enumerate(job.remaining):
                new_group = index % _MAX_DETAILS == 0
                if resolver.stop.wait(INTERVAL if index and (new_group or delay) else 0):
                    ending = 'cancelled'
                    break
                if not resolver.refresh_sources():
                    ending = 'interrupted'
                    break
                if new_group:
                    outcomes = resolver.prefetch_titles(job.remaining[index:index + _MAX_DETAILS])
                    if resolver.stop.is_set():
                        ending = 'cancelled'
                        break
                    if not resolver.refresh_sources():
                        ending = 'interrupted'
                        break
                with dmm_prefetched.bound(outcomes):
                    answer = resolver.query(number)
                # Pace real fallback traffic and the next batch, not cache hits.
                delay = number not in outcomes or (
                    len(resolver.pool) > 1 and answer.get('provider') != SOURCE_NAMES['dmm']
                )
                with self._lock:
                    job.record(number, answer)
        except Exception:
            ending = 'interrupted'
        finally:
            with self._lock:
                for number, answer in job.prior.items():
                    if number not in job.answers:
                        job.record(number, answer)
                job.prior.clear()
                job.state = ending
                if ending == 'interrupted' or all(s in resolver.suspended for s in resolver.pool):
                    job.stop_reason = resolver.stop_reason or 'offline'
                job.updated = time.monotonic()
                job.resolver = None
                job.remaining = ()

    def get(self, owner, token, action):
        with self._lock:
            job = self._current(owner)
            if job is None or job.token != token:
                raise CheckError('plan_expired')
            if action == 'online-cancel' and job.state in _ACTIVE:
                job.resolver.stop.set()
                job.state = 'cancelling'
            if action == 'online-result':
                if job.state in _ACTIVE:
                    raise CheckError('busy')
                job.updated = time.monotonic()
                report = dict(stats=job.status(), answers=job.answers)
                if job.subset is not None:
                    report['numbers'] = job.subset
                return report
            return job.status()


jobs = Jobs()

"""MetatubeConnectionState — runtime-only connection & availability state (TASK-63a-4).

Singleton (`metatube_state`) tracks:
- Whether OpenAver is connected to a metatube HTTP server.
- Per-provider availability (key = 'metatube:{ProviderName}', matches config `id` field).
- Thread-safe: all mutations and reads are guarded by a reentrant lock (RLock).

Design notes:
- NOT persistent: nothing is written to config.json / DB / disk.
- `_availability` keys are kept on disconnect (bulk set to False) so the UI
  can render grey capsules for known-but-unavailable providers (63b).
- Use RLock (not Lock) so that future callers within the same thread (e.g. a
  method that calls another method internally) won't deadlock.  RLock is a
  strict superset of Lock and matches the house pattern in
  core/similar/ranker_cache.py and web/routers/notifications.py.

Usage:
    from core.metatube.state import metatube_state

    metatube_state.connect(base_url, token, ['FANZA', 'HEYZO'])
    metatube_state.availability_map()   # -> {'metatube:FANZA': True, ...}
    metatube_state.disconnect()
"""
import threading
import time

from core.logger import get_logger
from core.metatube.validation import redact_metatube_url

logger = get_logger(__name__)

_now = time.monotonic  # injectable clock for TTL tests (no sleep)
# Mirrors core/organizer.py:38 _HOST_FAILURE_TTL
_METATUBE_FAILURE_TTL = 300


class MetatubeConnectionState:
    """Thread-safe, runtime-only metatube connection & provider availability state."""

    def __init__(self) -> None:
        # Use RLock: reentrant, so same-thread nested acquisitions won't deadlock.
        self._lock: threading.RLock = threading.RLock()
        self.connected: bool = False
        self.base_url: str | None = None
        self.token: str | None = None
        self._availability: dict[str, bool] = {}   # key = 'metatube:{ProviderName}'
        self._failed_at: dict[str, float] = {}      # key = 'metatube:{ProviderName}'
        self._checked_at: dict[str, float] = {}    # Unix time of last check with a result
        self._providers: list[str] = []            # raw ProviderName list
        # Probe progress tracking (CD-63b-2)
        self._probe_phase = 'idle'  # idle, reserved during connect, or running
        self._probe_progress: int = 0
        # Generation counter — incremented on every connect/disconnect so that
        # in-flight probes from a prior session can be detected and ignored.
        self._generation: int = 0

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------

    def connect(self, base_url: str, token: str, provider_names: list[str], *,
                reserve_probe: bool = False) -> int:
        """Mark as connected and bulk-set all named providers to available.

        Repeated connect rebuilds availability from scratch: _availability is
        cleared first, then bulk-set to True for all providers in
        `provider_names`.  Stale keys from a previous connection to a different
        server are removed, preventing phantom-available providers from being
        routed to a server that no longer serves them.

        Args:
            base_url: Base URL of the metatube HTTP server (e.g. 'http://host:8080').
            token:    API token (empty string means no auth required).
            provider_names: Raw provider names WITHOUT 'metatube:' prefix
                            (e.g. ['FANZA', 'HEYZO']).
            reserve_probe: Publish the initial probe as pending before saving config.

        Returns:
            The generation counter this connect set (captured under the lock).
            Callers that fire a generation-fenced probe AFTER an await/threadpool
            boundary MUST use this returned value rather than re-reading
            `state.generation` later — a concurrent connect/disconnect could have
            advanced the global generation in between (66 Codex P2 race).
        """
        with self._lock:
            self._availability = {}  # clear stale keys before rebuilding
            self._failed_at = {}
            self._checked_at = {}
            self._probe_phase = 'reserved' if reserve_probe and provider_names else 'idle'
            self._probe_progress = 0
            self.connected = True
            self.base_url = base_url
            self.token = token
            self._providers = list(provider_names)
            for name in provider_names:
                self._availability[f'metatube:{name}'] = True
            self._generation += 1
            gen = self._generation  # capture while lock held — atomic with the bump
        logger.debug(
            'MetatubeConnectionState.connect: target=%s providers=%r',
            redact_metatube_url(base_url), provider_names,
        )
        return gen

    def disconnect(self) -> None:
        """Mark as disconnected; bulk-set all known providers to unavailable.

        Keys are preserved (not cleared) so the UI can still render grey
        capsules for previously known providers (63b feature).

        Also resets probe progress to a terminal state: bumping the generation
        means any in-flight probe's generation-guarded set_probe_done() is
        skipped, so disconnect() must reset the phase itself — otherwise
        /status would report probe_done=false forever after a disconnect during
        an active probe (Codex P2).
        """
        with self._lock:
            self.connected = False
            self.base_url = None
            self.token = None
            self._providers = []
            for key in self._availability:
                self._availability[key] = False
            # Values set to False for UI; cooldown timestamps discarded on disconnect (disconnect is not jitter)
            self._failed_at = {}
            self._checked_at = {}
            self._generation += 1
            self._probe_phase = 'idle'
            self._probe_progress = 0
        logger.debug('MetatubeConnectionState.disconnect')

    # ------------------------------------------------------------------
    # Probe progress setters (CD-63b-2) — all Lock-guarded
    # ------------------------------------------------------------------

    def set_probe_started(self, generation: int | None = None, *, initial: bool = False) -> bool:
        """Atomically claim a reserved initial probe or an idle retest."""
        with self._lock:
            if generation is not None and generation != self._generation:
                return False
            if not self.connected_base_url() or not self._providers:
                return False
            if self._probe_phase != ('reserved' if initial else 'idle'):
                return False
            self._probe_phase = 'running'
            self._probe_progress = 0
            return True

    def set_probe_progress(self, done: int, total: int, generation: int | None = None) -> None:
        """Update probe progress counter."""
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            self._probe_progress = done

    def set_probe_done(self, generation: int | None = None) -> None:
        """Mark probe as completed."""
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            self._probe_phase = 'idle'

    def mark_failed(self, source_id: str, generation: int | None = None, *, checked: bool = True) -> None:
        """Set a single provider source to unavailable.

        Works on unknown source_ids (creates entry with False value).

        Args:
            source_id:  Full source id including prefix, e.g. 'metatube:FANZA'.
            generation: If provided, write is skipped when current generation
                        differs (stale probe guard).
        """
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            # Skipping a provider on a later retest is not a new observation.
            # Keep real search evidence and never restart an existing cooldown.
            if not checked and (source_id in self._checked_at or source_id in self._failed_at):
                return
            self._availability[source_id] = False
            self._failed_at[source_id] = _now()
            if checked:
                self._checked_at[source_id] = time.time()

    def mark_available(self, source_id: str, generation: int | None = None) -> None:
        """Set a single provider source to available.

        Works on unknown source_ids (creates entry with True value).

        Args:
            source_id:  Full source id including prefix, e.g. 'metatube:FANZA'.
            generation: If provided, write is skipped when current generation
                        differs (stale probe guard).
        """
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            self._availability[source_id] = True
            self._failed_at.pop(source_id, None)
            self._checked_at[source_id] = time.time()

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def availability_map(self) -> dict[str, bool]:
        """Return a shallow copy of the current availability dict.

        Returns a copy so that external callers (e.g. get_enabled_source_ids,
        fan-out routing) cannot accidentally mutate the internal state during
        concurrent probe operations.
        """
        with self._lock:
            active = {f'metatube:{name}' for name in self._providers} if self.connected_base_url() else set()
            return {key: available and key in active for key, available in self._availability.items()}

    def routing_availability_map(self) -> dict[str, bool]:
        """Return availability map for routing, optimistically treating expired failures as available.

        Pure read: does NOT pop timestamps or mutate internal state.
        Fail-closed: False without timestamp (e.g. from disconnect) stays False.
        """
        with self._lock:
            snapshot = self.availability_map()
            if self.connected_base_url():
                now = _now()
                for name in self._providers:
                    key = f'metatube:{name}'
                    failed_at = self._failed_at.get(key)
                    if failed_at is not None and now - failed_at >= _METATUBE_FAILURE_TTL:
                        snapshot[key] = True
            return snapshot

    def provider_statuses(self) -> list[dict]:
        """Keep the routing decision and the last observed result in one generation."""
        with self._lock:
            routing = self.routing_availability_map()
            return [
                {'id': key, 'available': available,
                 'retryable': not available and routing.get(key, False),
                 'checked_at': self._checked_at.get(key)}
                for key, available in self.availability_map().items()
            ]

    def is_available(self, source_id: str) -> bool:
        """Return True iff the source is currently marked available.

        Unknown source_ids return False (safe default).
        """
        with self._lock:
            return self._availability.get(source_id, False)

    def probe_snapshot(self) -> tuple[list[str], int, str, str]:
        """Atomically snapshot (names, generation, base_url, token) for firing a probe.

        Single _lock acquisition so /test cannot dance with a concurrent
        connect/disconnect across separate reads (CD-66b-3). Disconnected
        providers are kept for the UI only and cannot be dispatched.
        """
        with self._lock:
            names = list(self._providers) if self.connected_base_url() else []
            gen = self._generation
            base_url = self.base_url or ""
            token = self.token or ""
            return names, gen, base_url, token

    def connected_base_url(self) -> str | None:
        """Atomically return base_url only when currently connected.

        Single `_lock` acquisition so a concurrent connect/disconnect cannot
        interleave between a connected-check and a base_url read (CD-113c-6c;
        same race shape as probe_snapshot / CD-66b-3).

        Returns None when not connected, or when base_url is empty/None
        (connect() does not validate non-empty base_url).
        """
        with self._lock:
            if not self.connected:
                return None
            base = self.base_url
            if not base:
                return None
            return base

    # ------------------------------------------------------------------
    # Read-only properties
    # ------------------------------------------------------------------

    @property
    def generation(self) -> int:
        """Current generation counter.  Incremented on every connect/disconnect."""
        with self._lock:
            return self._generation

    @property
    def is_connected(self) -> bool:
        """True if currently connected to a metatube server."""
        with self._lock:
            return self.connected

    @property
    def provider_count(self) -> int:
        """Number of providers registered at the last connect()."""
        with self._lock:
            return len(self._providers)

    @property
    def probe_done(self) -> bool:
        """True when no probe is currently running (initial state = True)."""
        with self._lock:
            return self._probe_phase == 'idle'

    @property
    def probe_progress(self) -> int:
        """Number of providers probed so far in the current probe run."""
        with self._lock:
            return self._probe_progress

    def status_dict(self) -> dict:
        """Return a snapshot dict for the /status endpoint (CD-63b-2).

        Keys: connected, probe_done, probe_progress, providers.

        **`base_url` 刻意不在裡面**（Codex PR review 二審 P1，2026-08-07）：
        `validate_metatube_url()` 從不檢查 userinfo，所以使用者設定的 base_url
        可以是 `http://user:pass@host`；而本 dict 是 `GET /api/settings/metatube/
        status` 的完整回應，`general.server_mode` 開啟時**同網段任何裝置**都能
        直接 GET 到它——那就是憑證外洩，不只是本機攻擊面。

        窮舉確認**零 consumer**：前端兩個讀取點（`state-config.js` 的
        `hydrateMetatubeStatus()` 與 `startProbePolling()`）只取 `connected` /
        `providers` / `probe_done` / `probe_progress`；設定頁 URL 輸入框的值來自
        `/api/config` 的 `config.metatube.url`，不是這裡；capabilities 未揭露本端點。

        **不改成「回傳消毒後的 hostname」**：沒有任何 consumer 需要它，而那仍會
        把 metatube 部署位置回應給每一台打得到這支 API 的裝置。沒有讀者的欄位，
        正確的處置是刪掉而不是消毒。
        """
        with self._lock:
            return {
                "connected": self.connected,       # runtime, NOT config
                "probe_done": self.probe_done,
                "probe_progress": self._probe_progress,
                "providers": self.provider_statuses(),
            }


# ---------------------------------------------------------------------------
# Module-level singleton (placed after class definition per house convention)
# ---------------------------------------------------------------------------
metatube_state = MetatubeConnectionState()

"""Stop calls to an incompatible metadata channel without disabling other routes."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from functools import wraps
from pathlib import Path

from requests.exceptions import Timeout

from core.scrapers.errors import SourceBlocked, SourceParseEmpty, SourceUnreachable

COOLDOWN = 6 * 60 * 60
_now = time.time
_lock = threading.RLock()
_deadlines: dict[str, float] = {}
_loaded = None
_CODES = frozenset(
    (
        'upgraderequired',
        'updateclientrequired',
        'clientupgraderequired',
        'appupgraderequired',
        'clientversiontoolow',
        'clientversiontooold',
        'appversiontoolow',
        'appversiontooold',
        'unsupportedclientversion',
        'unsupportedappversion',
        'forceupdate',
        'mandatoryupgrade',
        'versiontooold',
        'versiontoolow',
        'versionunsupported',
        'appupdaterequired',
    )
)


class VersionRejected(SourceUnreachable):
    """A version refusal is definitive for this channel, including mirrors."""


def failure_key(exc: Exception) -> str:
    """Classify transport evidence without leaking requests or response text."""
    if isinstance(exc, VersionRejected):
        return 'scanner.source_version_rejected'
    if isinstance(exc, SourceBlocked):
        return {
            403: 'scanner.source_access_denied',
            429: 'scanner.source_rate_limited',
            503: 'scanner.source_temporarily_unavailable',
        }.get(exc.status_code, 'source.blocked')
    if isinstance(exc, SourceParseEmpty):
        return 'scanner.source_parse_failed'
    if isinstance(exc, (TimeoutError, Timeout)) or isinstance(exc.__cause__, (TimeoutError, Timeout)):
        return 'scanner.source_request_timeout'
    if isinstance(exc, SourceUnreachable):
        return 'source.unreachable'
    return 'plots.error_search_failed'


def _path():
    folder = os.environ.get('OPENAVER_DATA_DIR')
    if folder and os.environ.get('OPENAVER_MOBILE') == '1':
        return Path(folder) / 'source-version-breaks.json'
    return None


def _load():
    global _loaded
    path = _path()
    if not path or path == _loaded:
        return
    _loaded = path
    _deadlines.clear()
    try:
        data = json.loads(path.read_text('utf8'))
        now = _now()
        if isinstance(data, dict):
            for key, end in data.items():
                if isinstance(end, (float, int)) and now < end <= now + COOLDOWN:
                    _deadlines[key] = end
    except (OSError, ValueError, OverflowError):
        pass


def paused(channel):
    with _lock:
        _load()
        end = _deadlines.get(channel, 0)
        if end > _now():
            return True
        _deadlines.pop(channel, None)
        return False


def require(channel):
    if channel and paused(channel):
        raise VersionRejected('version_rejected')


def _reject(channel):
    with _lock:
        _load()
        if not paused(channel):
            _deadlines[channel] = _now() + COOLDOWN
            path = _path()
            if path:
                try:
                    from core.atomic_write import atomic_write

                    path.parent.mkdir(parents=True, exist_ok=True)
                    with atomic_write(path, mode='w', encoding='utf-8') as fp:
                        json.dump(_deadlines, fp)
                except OSError:
                    pass  # Keep the in-process pause even on a full filesystem.
    raise VersionRejected('version_rejected')


def version_error(data):
    """Inspect protocol error codes, not text in a movie or an error description."""
    if not isinstance(data, dict) or data.get('success') in (True, '1', 'true', 'True'):
        return False
    nodes = [data, data.get('error')]
    if isinstance(data.get('errors'), list):
        for error in data['errors'][:10]:
            if isinstance(error, dict):
                nodes.extend((error, error.get('extensions')))
    for node in nodes:
        if not isinstance(node, dict):
            continue
        for field in ('action', 'code', 'error_code', 'errorCode', 'error'):
            value = node.get(field)
            if (
                isinstance(value, str)
                and len(value) < 80
                and re.sub(r'[-_ ]', '', value).lower() in _CODES
            ):
                return True
    return False


def observe(channel, status, body=None):
    if channel and (status == 426 or version_error(body)):
        _reject(channel)


def observe_response(channel, response, *, stream=False):
    if not channel:
        return response
    if response.status_code == 426:
        response.close()
        _reject(channel)
    if stream:
        return response
    content_type = response.headers.get('Content-Type', '').lower()
    if 'json' in content_type or response.content[:48].lstrip().startswith(b'{'):
        try:
            data = response.json()
        except (ValueError, RecursionError):
            return response
        observe(channel, response.status_code, data)
    return response


def guarded(channel):
    """Serialize the version check and first request to an untested API."""
    mutex = threading.Lock()
    seen_ok = False

    def decorator(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            nonlocal seen_ok
            require(channel)
            if not seen_ok:
                with mutex:
                    require(channel)
                    if not seen_ok:
                        result = fn(*args, **kwargs)
                        seen_ok = True
                        return result
            return fn(*args, **kwargs)

        return call

    return decorator

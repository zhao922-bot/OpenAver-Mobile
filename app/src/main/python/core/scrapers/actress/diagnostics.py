"""Small, request-scoped reason codes without names, URLs or exception text."""
from contextlib import contextmanager
from contextvars import ContextVar

import requests

_current = ContextVar('actor_diagnostic', default=None)


def note(reason):
    notes = _current.get()
    if notes is not None:
        notes.append(reason)


def http(code):
    if code in (401, 403, 429, 451):
        note('restricted')
    elif code in (404, 410):
        note('not_found')
    else:
        note('unreachable')


def network(exc):
    if isinstance(exc, (requests.Timeout, TimeoutError)):
        note('timeout')
    elif getattr(exc, 'response', None) is not None:
        http(exc.response.status_code)
    else:
        note('unreachable')


def page(text, default='layout'):
    sample = (text or '')[:10000].lower()
    restricted = any(key in sample for key in ('just a moment...', 'cf-chl-', 'access denied', 'captcha-delivery'))
    note('restricted' if restricted else default)


@contextmanager
def capture():
    notes = []
    token = _current.set(notes)
    try:
        yield notes
    finally:
        _current.reset(token)


def reason(notes, default='not_found'):
    return next((r for r in ('restricted', 'timeout', 'unreachable', 'layout', 'no_photo', 'not_found')
                 if r in notes), default)


def observe(fn, *args):
    with capture() as notes:
        try:
            value = fn(*args)
        except (requests.RequestException, TimeoutError) as exc:
            network(exc)
            value = None
        except Exception:
            note('layout')
            value = None
        return (value, None) if value else (None, reason(notes))

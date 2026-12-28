"""Request-local DMM outcomes. A missing key permits a regular lookup."""

from contextlib import contextmanager
from contextvars import ContextVar


_current = ContextVar('dmm_prefetched', default=None)


@contextmanager
def bound(outcomes):
    token = _current.set(outcomes)
    try:
        yield
    finally:
        _current.reset(token)


def lookup(key):
    outcomes = _current.get()
    if not outcomes or key not in outcomes:
        return False, None
    return True, outcomes[key]

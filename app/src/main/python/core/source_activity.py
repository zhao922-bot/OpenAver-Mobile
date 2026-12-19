"""Last successful online operations in this process. Never store titles or URLs."""
from collections import OrderedDict
from threading import Lock
import re
import time

_lock = Lock()
_recent: OrderedDict[str, dict[str, int]] = OrderedDict()


def _record(source_id: str, field: str) -> None:
    if not isinstance(source_id, str):
        return
    key = source_id.strip().lower()
    if not re.fullmatch(r'(?:(?:metatube|custom):)?[a-z0-9_.-]{1,64}', key):
        return
    with _lock:
        _recent.setdefault(key, {})[field] = int(time.time())
        _recent.move_to_end(key)
        if len(_recent) > 128:
            _recent.popitem(last=False)


def record_detail(source_id: str) -> None:
    _record(source_id, 'last_detail_at')


def record_image(source_id: str) -> None:
    _record(source_id, 'last_image_at')


def snapshot() -> dict[str, dict[str, int]]:
    with _lock:
        return {key: fields.copy() for key, fields in _recent.items()}

"""Short-lived undo log for one work. Callers hold the shared NFO write lock."""

from __future__ import annotations

from pathlib import Path

from core.android_storage import delete as delete_android_file, is_access_error
from core.atomic_write import atomic_write
from core.nfo_locator import checked_nfo


class NfoJournal:
    """Remember only the files written by this operation. Never undo external edits."""

    def __init__(self):
        self.written: dict[Path, tuple[bytes | None, bytes]] = {}

    def current(self) -> bool:
        return all(checked_nfo(path, path.parent).read_bytes() == data
                   for path, (_, data) in self.written.items())

    def rollback(self) -> bool:
        restored = True
        for path, (old, published) in reversed(self.written.items()):
            try:
                if checked_nfo(path, path.parent).read_bytes() != published:
                    restored = False
                    continue
                if old is None:
                    try:
                        path.unlink()
                    except OSError as exc:
                        if not is_access_error(exc):
                            raise
                        delete_android_file(str(path))
                elif old != published:
                    with atomic_write(path, mode="wb", suffix=".nfo.tmp", mobile_fallback=True) as fh:
                        fh.write(old)
            except (OSError, RuntimeError, ValueError):
                restored = False
        return restored

"""Keep confirmed sibling segments together across separate organize requests.

Only matching files visible at the time of the first operation are eligible.
The hints are process-local, bounded and expire. Never infer moves from an ID
alone or from the displayed grouping of unlabelled editions.
"""
from __future__ import annotations

import os
import re
import stat
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from core.multipart_tokens import detect_multipart_token, strip_part_token
from core.scrapers.utils import extract_number, normalize_number_impl


@dataclass(frozen=True)
class Anchor:
    number: str
    options: tuple
    title: str
    path: Path
    stamp: tuple
    expires: float


_hints = OrderedDict()
_lock = Lock()


def _signature(path):
    try:
        s = path.lstat()
        if stat.S_ISREG(s.st_mode):
            return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns
    except OSError:
        pass
    return None


def _options(config):
    return tuple(repr(config.get(k)) for k in (
        'create_folder', 'folder_layers', 'folder_format', 'filename_format',
        'suffix_keywords', 'max_title_length', 'max_filename_length', 'external_manager',
    ))


def _part(path):
    found = detect_multipart_token(path.name)
    if not found:
        return None
    token, index = found
    family = re.sub(r'\d+$', '', token) if token[-1].isdigit() else 'letter'
    return (strip_part_token(path.stem).casefold(), path.suffix.casefold(), family), index


def plan(file_path, number, config):
    """Return the still-valid anchor, or snapshot peers before moving the first segment."""
    path = Path(file_path)
    own = _part(path)
    if not own:
        return None, ()
    normalized = normalize_number_impl(number)
    if not normalized or normalize_number_impl(extract_number(path.name) or '') != normalized:
        return None, ()
    with _lock:
        ticket = _hints.get(path)
    if ticket:
        old, anchor = ticket
        if (anchor.expires > time.monotonic() and anchor.number == normalized
                and anchor.options == _options(config) and old == _signature(path)
                and anchor.stamp == _signature(anchor.path)):
            return anchor, ()

    peers = {}
    try:
        with os.scandir(path.parent) as entries:
            for entry in entries:
                if entry.name == path.name or not entry.name.casefold().endswith(own[0][1]):
                    continue
                sibling = Path(entry.path)
                other = _part(sibling)
                if not other or other[0] != own[0]:
                    continue
                if other[1] == own[1] or other[1] in peers:
                    return None, ()
                stamp = _signature(sibling)
                if stamp:
                    peers[other[1]] = sibling, stamp
    except OSError:
        return None, ()
    return None, tuple(peers.values())


def remember(peers, target, title, number, config):
    """Publish only after the first operation succeeds."""
    if not peers or not title:
        return
    path = Path(target)
    stamp = _signature(path)
    if stamp is None:
        return
    anchor = Anchor(normalize_number_impl(number), _options(config), title,
                    path, stamp, time.monotonic() + 6 * 3600)
    with _lock:
        for sibling, signature in peers:
            _hints[sibling] = signature, anchor
            _hints.move_to_end(sibling)
        while len(_hints) > 512:
            _hints.popitem(last=False)

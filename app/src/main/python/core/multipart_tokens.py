"""Shared multipart filename token primitives.

The organizer, rename planner, and grouping layer must agree on which suffix
tokens identify multiple parts of the same work. Keep the vocabulary and regex
in one place so those callers cannot drift.
"""

from __future__ import annotations

import os
import re
from typing import Optional, Tuple


MULTIPART_TOKENS = frozenset({"cd", "dvd", "part", "pt", "disc", "disk", "r"})
# Labels worth conserving during a title rewrite, not proof of a playlist.
TECH_LABEL = r'[-_. ](?:[248]k|(?:480|720|1080|1440|2160|4320)p|[hx]\.?26[45]|hevc|av1|uc|chs|cht|zh|c)'
_TECH_TAIL = re.compile(rf'(?:{TECH_LABEL})+$', re.I)
_WEAK_TAIL = re.compile(rf'[-_.](?:0?[1-9]|[ab])(?:{TECH_LABEL})*$', re.I)


def release_tail(stem: str) -> str:
    """Retain weak markers literally. Don't treat a number itself as a suffix."""
    match = _WEAK_TAIL.search(stem) or _TECH_TAIL.search(stem)
    if not match or not re.search(r'\d{2}', stem[:match.start()]):
        return ''
    return match.group()


# Keep padded and lettered tokens intact when organizing. Bare A/B or _1
# need sibling and media evidence and are never unconditional rename markers.
MULTIPART_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:cd|dvd|part|pt|disc|disk|r)0?[1-9]|part[a-i])"
    r"(?=[-_.\s\[\]()【】（）]|$)",
    re.IGNORECASE,
)


def detect_multipart_token(filename: str) -> Optional[Tuple[str, int]]:
    """Return ``(token, part_number)`` for the last token in a filename."""
    if not filename:
        return None
    stem = os.path.splitext(filename)[0]
    matches = list(MULTIPART_RE.finditer(stem))
    if not matches:
        return None
    match = matches[-1]
    token = match.group().lower()
    last = token[-1]
    return token, int(last) if last.isdigit() else ord(last) - ord('a') + 1


def strip_part_token(stem: str) -> str:
    """Remove the last multipart token and its leading separator."""
    if not stem:
        return stem
    matches = list(MULTIPART_RE.finditer(stem))
    if not matches:
        return stem
    match = matches[-1]
    start = match.start()
    if start > 0 and stem[start - 1] in "-_. \t([":
        start -= 1
    return stem[:start] + stem[match.end():]


def is_multipart_keyword(keyword: str) -> bool:
    """Return whether a suffix keyword is a complete multipart token."""
    if not keyword:
        return False
    stripped = keyword.lstrip("-_. ")
    if not stripped:
        return False
    return MULTIPART_RE.fullmatch(stripped) is not None

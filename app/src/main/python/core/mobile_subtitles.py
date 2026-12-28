"""Local SRT discovery and conversion for the Android player (OpenAver 0.20.11)."""

import os
import re
import stat
from itertools import chain
from pathlib import Path
from typing import NamedTuple

from core.rename_names import _sidecar_matches
from core.video_extensions import DEFAULT_VIDEO_EXTENSIONS

MAX_SUBTITLE_BYTES = 2 * 1024 * 1024

# Match a complete stem followed by .srt or language and optional qualifiers.
# A part number, e.g. .2.srt or .cd2.srt, is never a language.
_TAIL = re.compile(
    r"(?:\.(?:[a-z]{2,3}|[一-鿿]{1,8}|english|japanese|chinese)"
    r"(?:[._-][a-z0-9]{1,12}){0,4})?\.srt", re.IGNORECASE,
)
_TIMING = re.compile(
    r"^\s*(\d{1,6}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,6}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\b(?:\s+.*)?$"
)
_MARKUP = re.compile(r"</?[A-Za-z][^>\n]{0,200}>|\{\\[^}\n]{0,200}\}")


class Subtitle(NamedTuple):
    tail: str
    path: str
    info: os.stat_result


def _usable(info: os.stat_result) -> bool:
    return (
        stat.S_ISREG(info.st_mode) and info.st_nlink <= 1
        and 0 < info.st_size <= MAX_SUBTITLE_BYTES
    )


def list_sidecars(video: Path) -> list[Subtitle]:
    """Scan once. Exclude .fr.srt as well if the folder also has X.fr.mp4."""
    stem = video.stem
    start = stem.casefold() + "."
    siblings = set()
    matches = []
    with os.scandir(video.parent) as directory:
        for entry in directory:
            if not entry.name.casefold().startswith(start):
                continue
            tail = entry.name[len(stem):]
            prefix, extension = os.path.splitext(entry.name.casefold())
            if extension in DEFAULT_VIDEO_EXTENSIONS:
                siblings.add(prefix)
            if not _TAIL.fullmatch(tail):
                continue
            try:
                # DirEntry.stat omits the file ID and link count on Windows.
                info = os.stat(entry.path, follow_symlinks=False)
            except OSError:
                continue
            if _usable(info):
                matches.append(Subtitle(tail, entry.path, info))

    owned = [
        item for item in matches
        if _sidecar_matches(stem, os.path.basename(item.path), video_stems=siblings)
    ]
    return sorted(owned, key=lambda t: (t.tail.lower() != ".srt", t.tail.lower(), t.tail))


def _read(track: Subtitle) -> bytes | None:
    # Use the directory entry as the authority, never a path supplied by the UI.
    # Recheck the open descriptor in case a file changed since the scan.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(track.path, flags), "rb") as stream:
        current = os.fstat(stream.fileno())
        if not _usable(current) or not os.path.samestat(track.info, current):
            return None
        data = stream.read(MAX_SUBTITLE_BYTES + 1)
    return data if len(data) <= MAX_SUBTITLE_BYTES else None


def _decode(data: bytes, tail: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    # A BOM-less UTF-16 timecode is also valid UTF-8 with embedded NULs.
    head = data[:128]
    if b"\x00:\x00" in head:
        endian = "le" if head[1::2].count(0) > head[::2].count(0) else "be"
        return data.decode("utf-16-" + endian, "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass

    # requests already ships this detector. Keep the startup path and UTF-8
    # fast path free of its import and limit detection work for long files.
    from charset_normalizer import from_bytes
    sample = data[:65536]
    if len(data) > len(sample):
        sample = sample.rpartition(b"\n")[0] or sample
    guesses = from_bytes(sample, cp_isolation=["gb18030", "big5", "cp932"])
    encodings = ["cp950" if match.encoding == "big5" else match.encoding for match in guesses]
    language = tail[1:-4].split(".", 1)[0].lower().replace("_", "-")
    hints = {
        "cht": "cp950", "zh-tw": "cp950", "zh-hant": "cp950",
        "chs": "gb18030", "zh-cn": "gb18030", "zh-hans": "gb18030",
        "ja": "cp932", "jp": "cp932", "jpn": "cp932",
    }
    hint = hints.get(language)
    # On very short, unlabelled clips the detector can rank Big5 first on
    # a tie. Prefer GBK if every non-ASCII pair fits GB2312's Hanzi range.
    if (hint is None and encodings[:1] == ["cp950"] and "gb18030" in encodings
            and not guesses.best().coherence
            and re.fullmatch(rb"(?:[\x00-\x7f]|[\xb0-\xf7][\xa1-\xfe])+", sample)):
        hint = "gb18030"
    if hint in encodings:
        encodings.remove(hint)
        encodings.insert(0, hint)
    for encoding in dict.fromkeys([*encodings, "gb18030", "cp950", "cp932"]):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            pass
    return data.decode("utf-8", "replace")


def _timestamp(hours, minutes, seconds, fraction):
    return f"{int(hours):02}:{int(minutes):02}:{int(seconds):02}.{fraction.ljust(3, '0')}"


def _webvtt(text: str) -> str | None:
    """Emit only timed plain-text cues. Never hand arbitrary file bytes to mpv."""
    cues = []
    timing = None
    lines = []
    normalized = text.replace("\ufeff", "").replace("\x00", "").replace("\r\r\n", "\n")
    for line in chain(normalized.splitlines(), ("",)):
        match = _TIMING.match(line)
        if match or not line.strip():
            if match and lines and lines[-1].strip().isdigit():
                lines.pop()  # Cue number without the customary blank separator.
            if timing and lines:
                cues.append(timing + "\n" + "\n".join(lines))
            timing, lines = None, []
            if match:
                parts = match.groups()
                timing = _timestamp(*parts[:4]) + " --> " + _timestamp(*parts[4:])
        elif timing:
            plain = _MARKUP.sub("", line).replace("-->", "->")
            if plain.strip():
                lines.append(plain.replace("&", "&amp;").replace("<", "&lt;"))
    return "WEBVTT\n\n" + "\n\n".join(cues) + "\n" if cues else None


def read_webvtt(track: Subtitle) -> str | None:
    data = _read(track)
    return _webvtt(_decode(data, track.tail)) if data else None

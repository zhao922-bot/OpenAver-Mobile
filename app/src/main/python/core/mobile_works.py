"""Non-destructive mobile view of separate editions and sequential segments.

Database rows retain their own paths, metadata, tags and playback positions.
Weak suffixes are presentation-only and must never enlarge a delete operation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from core.multipart_group import VideoGroup
from core.scrapers.utils import normalize_number_impl, extract_number

_LEVEL = {'SD': 1, 'HD': 2, 'FHD': 3, '2K': 4, '4K': 5, '8K': 6}
_WEAK = re.compile(
    r'(?P<sep>[-_.])(?P<kind>cd|dvd|part|disc|disk|pt|r)?(?P<index>0?[1-9]|[ab])'
    r'(?P<tail>(?:[-_. ](?:[248]k|ltx|(?:480|720|1080|1440|2160|4320)p|[hx]26[45]|hevc))*)$',
    re.I,
)
_SUBS = re.compile(r'(?:[-_. ](?:c|ch|chs|cht|zh)|中字|中文字幕)(?:[-_. ]|$)', re.I)


@dataclass
class Work:
    lead: VideoGroup
    others: list

    @property
    def members(self):
        return self.lead.members

    @property
    def playable_indices(self):
        return getattr(self.lead, 'playable_indices', range(len(self.members)))


def work_identity(group):
    row = group.members[0]
    return _key(row.path, getattr(row, "number", "") or "")


@lru_cache(maxsize=8192)
def _key(uri, identifier):
    directory, _, filename = uri.rpartition('/')
    number = normalize_number_impl(identifier)
    if not number or not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{2,39}', number):
        return (uri,)
    detected = extract_number(unquote(filename))
    if detected and normalize_number_impl(detected) != number:
        return (uri,)
    return directory, number


def _evidence(rows, facts, unmarked):
    """Reject mixed dimensions and full-length duplicates, even if names agree."""
    if not any(v.nfo_mtime and v.number for v in rows):
        return False
    sources = [v.duration * 60000 for v in rows if v.duration and v.duration > 0]
    probes = [facts.get(v.path) or {} for v in rows]
    dimensions = {(x.get('width'),x.get('height')) for x in probes}
    if len(dimensions) != 1 or not all(next(iter(dimensions))):
        return False
    lengths = [x.get('duration_ms') for x in probes]
    if sources and all(lengths):
        whole = max(sources)
        if any(t >= whole * .9 for t in lengths):
            return False
        return whole * .9 <= sum(lengths) <= whole * 1.3
    return not unmarked


def _separate_complete_files(group, facts):
    """Keep legacy explicit groups unless the measured lengths contradict them."""
    rows = playable(group)
    if len(rows) < 2 or len(rows) != len(group.members):
        return [group]
    whole = max((r.duration or 0 for r in rows), default=0) * 60000
    lengths = [(facts.get(r.path) or {}).get('duration_ms') for r in rows]
    if (whole > 0 and all(lengths) and sum(lengths) > 1.4 * whole
            and all(t >= whole * .9 for t in lengths)):
        return [VideoGroup([v], []) for v in rows]
    return [group]


def _segments(groups, facts):
    """Build a playlist only for contiguous, unambiguous siblings."""
    if len(groups) < 2:
        return groups
    buckets = {}
    singles = {}
    for pos, group in enumerate(groups):
        if len(group.members) != 1:
            continue
        path = Path(unquote(group.members[0].path.rsplit('/', 1)[-1]))
        stem, ext = path.stem.casefold(), path.suffix.lower()
        match = _WEAK.search(stem)
        if not match:
            singles.setdefault((stem,ext),[]).append(pos)
            continue
        token = match['index']
        number = int(token) if token.isdigit() else (1 if token=='a' else 2)
        bare = stem[:match.start()] + match['tail']
        key = bare, ext, match['sep'], match['kind'], token.isdigit()
        label = (match['kind'] or '') + token
        buckets.setdefault(key, []).append((number, pos, label))
    combined = {}
    used = set()
    for (bare,ext,sep,kind,digits), indexed in buckets.items():
        indexed.sort()
        unmarked = indexed[0][0] == 2
        if unmarked:
            candidates = singles.get((bare,ext),[])
            if len(candidates) != 1 or candidates[0] in used:
                continue
            indexed.insert(0,(1,candidates[0],(kind or '')+('1' if digits else 'a')))
        if len(indexed) < 2 or [n for n,_,_ in indexed] != list(range(1,len(indexed)+1)):
            continue
        rows = [groups[i].members[0] for _,i,_ in indexed]
        if not _evidence(rows, facts, unmarked):
            continue
        positions = {i for _,i,_ in indexed}
        used.update(positions)
        merged = VideoGroup(rows, [label for _,_,label in indexed])
        combined[min(positions)] = merged
    return [combined.get(i,group) for i,group in enumerate(groups) if i in combined or i not in used]


def selection_id(work):
    """Stable across changes of the preferred edition. Never a filename or path."""
    return min((v.id for g in (work.lead, *work.others) for v in playable(g)
                if getattr(v, 'id', None)), default=0)


def playable(group):
    positions = getattr(group, 'playable_indices', range(len(group.members)))
    return [group.members[i] for i in positions]


def media_for(group, facts):
    rows = playable(group)
    info = dict(facts.get(rows[0].path) or {})
    if len(rows) > 1:
        durations = [(facts.get(row.path) or {}).get('duration_ms') for row in rows]
        if all(durations):
            info['duration_ms'] = sum(durations)
        else:
            info.pop('duration_ms', None)
    return info


def group_works(groups, facts, choices, quality='', accept=None):
    by_number = {}
    for group in groups:
        variants = by_number.setdefault(work_identity(group), [])
        if len(group.members) == 1:
            variants.append(group)
        else:
            variants.extend(_separate_complete_files(group, facts))

    def rank(group):
        row = group.members[0]
        filename = unquote(row.path.rsplit('/',1)[-1])
        probe = facts.get(row.path) or {}
        return (choices.get(row.path, 0), bool(_SUBS.search(filename)),
                _LEVEL.get(probe.get('tier'),0), bool(row.nfo_mtime), bool(row.cover_path),
                row.mtime or 0)

    result = []
    for key, variants in by_number.items():
        if len(key)==2 and len(variants)>1:
            variants = _segments(variants, facts)
        eligible = variants
        if quality:
            eligible = [g for g in eligible if media_for(g, facts).get('tier', 'unknown') == quality]
        if accept:
            eligible = [g for g in eligible if any(accept(v) for v in g.members)]
        if eligible:
            lead = max(eligible, key=rank) if len(eligible)>1 else eligible[0]
            result.append(Work(lead, [g for g in variants if g is not lead]))
    return result

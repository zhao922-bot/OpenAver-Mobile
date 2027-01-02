"""Helpers shared by the missing-plot check and batch backfill."""

from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from core.atomic_write import atomic_write
from core.nfo_locator import locate_nfo_for_video
from core.plot_writeback import read_nfo_plots
from core.scrapers.utils import extract_number
from core.title_language import (
    is_untranslated_japanese_plot, needs_translation_review, looks_like_short_saved_plot,
)


class PlotBackfillError(Exception):
    """Typed plot-backfill failure suitable for an SSE result."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail or code)


@dataclass(frozen=True)
class PlotBackfillCandidate:
    file_path: str
    number: str
    title: str
    member_paths: tuple[str, ...]
    nfo_targets: tuple[tuple[str, tuple[str, ...]], ...]
    actors: tuple[str, ...] = ()
    source_plot: str = ""
    expected_plots: dict[str, tuple[str, str]] = field(default_factory=dict, hash=False)

    @property
    def nfo_paths(self) -> tuple[str, ...]:
        return tuple(nfo_path for nfo_path, _members in self.nfo_targets)


class PlotTranslationBatch:
    """Server-created scope for translating only plots saved by one search."""

    def __init__(self, db_path, batch_id: str | None = None):
        if batch_id is not None and not re.fullmatch(r'[0-9a-f]{32}', batch_id):
            raise PlotBackfillError('batch_missing')
        self.id = batch_id or uuid.uuid4().hex
        self.path = Path(db_path).parent / 'plot_translation_batches' / (self.id + '.json')
        self.lock = threading.Lock()
        self.items = []
        if batch_id is not None:
            try:
                self.items = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(self.items, list):
                    raise ValueError('invalid batch')
            except (OSError, ValueError):
                raise PlotBackfillError('batch_missing') from None

    def add(self, candidate, nfo_targets, source_plot):
        if not nfo_targets:
            return
        with self.lock:
            self.items.append({
                'file_path': candidate.file_path, 'number': candidate.number,
                'title': candidate.title, 'member_paths': candidate.member_paths,
                'actors': candidate.actors, 'nfo_targets': nfo_targets,
                'source_plot': source_plot,
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with atomic_write(self.path, mode='w', encoding='utf-8', suffix='.json.tmp') as handle:
                json.dump(self.items, handle, ensure_ascii=False)

    def pending(self):
        result = []
        sources = {}
        for item in self.items:
            targets = []
            for path, owners in item['nfo_targets']:
                try:
                    plot, original = read_nfo_plots(path)
                    if plot != item['source_plot'] or original != item['source_plot']:
                        continue
                except Exception:
                    pass  # Let the task report the missing/unreadable NFO.
                targets.append((path, tuple(owners)))
            if targets:
                result.append(PlotBackfillCandidate(
                    file_path=item['file_path'], number=item['number'], title=item['title'],
                    member_paths=tuple(item['member_paths']), nfo_targets=tuple(targets),
                    actors=tuple(item['actors']),
                ))
                sources[item['file_path']] = item['source_plot']
        return result, sources


def clean_summary_text(value: object) -> str:
    """Normalize scraper summary text while preserving paragraph breaks."""
    text = html.unescape(str(value or ""))
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p\s*>", "\n\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def candidate_number(video) -> str:
    """Recover a number even when a cache row has a stale NULL value."""
    if video.number:
        return str(video.number).strip()
    filename = str(video.path or "").rstrip("/").rsplit("/", 1)[-1]
    return extract_number(filename) or extract_number(video.title or "") or ""


def _group_plot_files(groups, config, path_mappings, repo, *, scan=None, cancel_event=None):
    """Resolve each video with the same library/managed-output rules as the detail page."""
    directory_index = {}
    for group in groups:
        cache = scan.plots if scan is not None else {}
        targets: dict[str, list[str]] = {}
        for member in group.members:
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                path, _error = locate_nfo_for_video(
                    member, config, path_mappings, repo=repo, directory_index=directory_index,
                    allow_shared_parts=True, group=group, require_media=True,
                )
            except Exception:
                path, _error = None, "invalid_path"
            if not path:
                if scan is not None:
                    if _error in ("media_missing", "source_offline", "storage_permission_required"):
                        scan.media_errors[_error] = scan.media_errors.get(_error, 0) + 1
                    else:
                        scan.unavailable_nfos += 1
                continue
            if path not in cache:
                try:
                    cache[path] = read_nfo_plots(path)
                except Exception:
                    # A broken sidecar must not hide other titles or be rewritten.
                    cache[path] = None
                    if scan is not None:
                        scan.unavailable_nfos += 1
            if cache[path] is not None:
                owners = targets.setdefault(path, [])
                if member.path not in owners:
                    owners.append(member.path)
        if targets:
            yield group, targets, cache


def _candidate(members, targets, **kwargs):
    representative = next((member for member in members if candidate_number(member)), members[0])
    return PlotBackfillCandidate(
        file_path=representative.path,
        number=candidate_number(representative),
        title=representative.title or "",
        member_paths=tuple(member.path for member in members),
        nfo_targets=tuple((path, tuple(owners)) for path, owners in targets.items()),
        actors=tuple(representative.actresses or ()),
        **kwargs,
    )


def find_missing_plot_candidates(
    groups,
    config: dict,
    path_mappings: dict,
    *,
    repo=None,
) -> list[PlotBackfillCandidate]:
    """Only existing, readable NFOs with an empty display plot need backfill."""
    candidates = []
    for group, targets, cache in _group_plot_files(groups, config, path_mappings, repo):
        missing = {path: owners for path, owners in targets.items() if not cache[path][0]}
        if missing:
            candidates.append(_candidate(group.members, missing))
    return candidates


@dataclass
class LibraryPlotScan:
    """Ephemeral, server-side view of the current library. Never persist plot text."""
    locale: str
    candidates: list[PlotBackfillCandidate] = field(default_factory=list)
    plots: dict[str, tuple[str, str] | None] = field(default_factory=dict)
    empty_plots: int = 0
    unavailable_nfos: int = 0
    media_errors: dict[str, int] = field(default_factory=dict)
    protected_plots: int = 0
    review_numbers: list[str] = field(default_factory=list)
    short_plot_numbers: set[str] = field(default_factory=set)
    has_multipart: bool = False
    other_plots: int = 0

    @property
    def scope_id(self) -> str:
        # A stateless preview. Do not silently submit new/edited plots to a model
        # or switch the destination language after the user has seen the count.
        digest = hashlib.sha256(self.locale.encode("utf-8"))
        for item in sorted(self.candidates, key=lambda c: (c.file_path, c.source_plot)):
            data = [item.number, item.actors, item.expected_plots, sorted(item.member_paths)]
            digest.update(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        return digest.hexdigest()


def find_library_plot_translations(
    groups, config: dict, path_mappings: dict, *, locale: str, repo=None, cancel_event=None,
) -> LibraryPlotScan:
    """Find untranslated Japanese synopses independent of import path or batch history."""
    from core.mobile_works import work_identity

    scan = LibraryPlotScan(locale)
    seen = set()
    requests = {}
    for group, targets, plots in _group_plot_files(
        groups, config, path_mappings, repo, scan=scan, cancel_event=cancel_event,
    ):
        # A work can have a shared NFO or several part-specific ones. Only
        # share a model response within a work when the source text is the same.
        if len(group.members) > 1:
            scan.has_multipart = True
        by_source = {}
        by_path = {member.path: member for member in group.members}
        for path, owners in targets.items():
            if path in seen:
                continue
            seen.add(path)
            plot, original = plots[path]
            source = plot or original
            if not source:
                scan.empty_plots += 1
                continue
            actors = tuple(dict.fromkeys(
                name for owner in owners for name in (by_path[owner].actresses or ())
            ))
            numbers = (candidate_number(by_path[owner]) for owner in owners)
            number = next((value for value in numbers if value), "")
            if plot and needs_translation_review(plot, original, number):
                # A user can check the source on the detail page. Do not auto-replace it.
                scan.review_numbers.append(number)
                scan.protected_plots += 1
                continue
            if plot and original and "".join(plot.split()) != "".join(original.split()):
                # This may be a translation or a manual edit, including in Japanese.
                if looks_like_short_saved_plot(original, plot, locale, actors):
                    if number:
                        scan.short_plot_numbers.add(number)
                scan.protected_plots += 1
                continue
            if not is_untranslated_japanese_plot(source, locale, actors):
                scan.other_plots += 1
                continue
            by_source.setdefault((source, number, actors), {})[path] = owners
        for (source, number, actors), files in by_source.items():
            paths = {owner for owners in files.values() for owner in owners}
            members = [member for member in group.members if member.path in paths]
            item = _candidate(members, files, source_plot=source,
                              expected_plots={path: plots[path] for path in files})
            # Deduplicate across editions only after locating each NFO in its
            # own multipart group. Distinct originals or casts never share a call.
            item = replace(item, actors=actors)
            key = work_identity(group), number, actors, source
            if key in requests:
                prev = requests[key]
                item = replace(prev, member_paths=prev.member_paths + item.member_paths,
                               nfo_targets=prev.nfo_targets + item.nfo_targets,
                               expected_plots={**prev.expected_plots, **item.expected_plots})
            requests[key] = item
    scan.candidates.extend(requests.values())
    return scan

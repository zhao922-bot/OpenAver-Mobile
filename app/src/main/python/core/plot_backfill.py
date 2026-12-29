"""Helpers shared by the missing-plot check and batch backfill."""

from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from core.atomic_write import atomic_write
from core.nfo_locator import locate_nfo_for_video
from core.plot_writeback import read_nfo_plots
from core.scrapers.utils import extract_number
from core.title_language import is_untranslated_japanese_plot, plot_needs_translation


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

    def pending(self, *, known_plots=None):
        result = []
        sources = {}
        for item in self.items:
            targets = []
            for path, owners in item['nfo_targets']:
                try:
                    if known_plots is None:
                        plot, original = read_nfo_plots(path)
                    else:
                        pair = known_plots.get(path)
                        if pair is None:
                            continue
                        plot, original = pair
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


def pending_plot_translation_batches(db_path, locale: str, *, known_plots=None) -> list[dict]:
    """Recover saved scopes after a cancelled stream or a page/app restart."""
    directory = Path(db_path).parent / 'plot_translation_batches'
    found = []
    seen = set()
    dated_paths = []
    for path in directory.glob('*.json'):
        try:
            dated_paths.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue  # A removed or unreadable batch must not hide its neighbors.
    for _, path in sorted(dated_paths, reverse=True):
        try:
            batch = PlotTranslationBatch(db_path, path.stem)
            candidates, sources = batch.pending(known_plots=known_plots)
            numbers = []
            for candidate in candidates:
                if not plot_needs_translation(sources[candidate.file_path], locale, proper_terms=candidate.actors):
                    continue
                paths = set(candidate.nfo_paths)
                if paths - seen:
                    numbers.append(candidate.number)
                    seen.update(paths)
            if numbers:
                found.append({'batch_id':batch.id,'count':len(numbers),'numbers':', '.join(numbers[:3])})
        except Exception:
            continue  # One damaged/obsolete record must not hide other saved batches.
    return found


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
                )
            except Exception:
                path = None
            if not path:
                if scan is not None:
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
    protected_plots: int = 0
    other_plots: int = 0

    @property
    def scope_id(self) -> str:
        # A stateless preview. Do not silently submit new/edited plots to a model
        # or switch the destination language after the user has seen the count.
        digest = hashlib.sha256(self.locale.encode("utf-8"))
        for item in sorted(self.candidates, key=lambda c: (c.file_path, c.source_plot)):
            data = [item.number, item.actors, item.expected_plots]
            digest.update(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        return digest.hexdigest()


def find_library_plot_translations(
    groups, config: dict, path_mappings: dict, *, locale: str, repo=None, cancel_event=None,
) -> LibraryPlotScan:
    """Find untranslated Japanese synopses independent of import path or batch history."""
    scan = LibraryPlotScan(locale)
    seen = set()
    for group, targets, plots in _group_plot_files(
        groups, config, path_mappings, repo, scan=scan, cancel_event=cancel_event,
    ):
        # A work can have a shared NFO or several part-specific ones. Only
        # share a model response within a work when the source text is the same.
        by_source = {}
        actors = tuple(dict.fromkeys(name for row in group.members for name in (row.actresses or ())))
        for path, owners in targets.items():
            if path in seen:
                continue
            seen.add(path)
            plot, original = plots[path]
            source = plot or original
            if not source:
                scan.empty_plots += 1
                continue
            if plot and original and "".join(plot.split()) != "".join(original.split()):
                # This may be a translation or a manual edit, including in Japanese.
                scan.protected_plots += 1
                continue
            if not is_untranslated_japanese_plot(source, locale, actors):
                scan.other_plots += 1
                continue
            by_source.setdefault(source, {})[path] = owners
        for source, files in by_source.items():
            paths = {owner for owners in files.values() for owner in owners}
            members = [member for member in group.members if member.path in paths]
            scan.candidates.append(_candidate(
                members, files, source_plot=source,
                expected_plots={path: plots[path] for path in files},
            ))
    return scan

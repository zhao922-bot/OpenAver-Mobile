"""Locate the sidecar NFO used by a library video."""

from __future__ import annotations

import os
import stat
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from core.config import iter_gallery_sources
from core.multipart_group import part_token, resolve_group, shared_part_stems
from core.multipart_tokens import strip_part_token
from core.nfo_read import nfo_first_text
from core.nfo_utils import sanitize_nfo_bytes
from core.path_utils import (
    coerce_to_file_uri, file_uri_to_server_path, is_path_under_dir, to_file_uri, uri_to_local_fs_path,
)
from core.readonly_paths import resolve_owning_output_root
from core.scrapers.utils import extract_number, normalize_number_impl
from core.video_extensions import DEFAULT_VIDEO_EXTENSIONS, get_video_extensions


def absolute_real_path(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("Expected an absolute library path")
    return path.resolve()


def resolve_library_media(local_fs_path, config, mappings, *, favorite_root="", allow_unconfigured=False):
    """Resolve the media and choose its innermost configured source."""
    media = absolute_real_path(local_fs_path)
    gallery = config.get("gallery") or {}
    matches = []
    for source in iter_gallery_sources(gallery):
        try:
            root = absolute_real_path(uri_to_local_fs_path(source.path, mappings))
        except (ValueError, OSError, RuntimeError):
            continue
        if root in media.parents:
            matches.append((root, source))
    if matches:
        # Same tie-breaker as scanner: a writable source wins a tie.
        root, source = max(matches, key=lambda pair: (len(pair[0].parts), not pair[1].readonly))
        return media, root, source
    if favorite_root:
        root = absolute_real_path(uri_to_local_fs_path(favorite_root, mappings))
        if root in media.parents:
            return media, root, None
    if allow_unconfigured and "directories" not in gallery:
        # Internal callers with no gallery policy supplied are scoped to the media's folder.
        return media, media.parent, None
    raise ValueError("Outside configured libraries")


def local_media_error(media, root, source):
    """A writable sidecar requires a real local video, even when the NFO exists."""
    if source is None or source.readonly:
        return None
    try:
        if stat.S_ISREG(media.stat().st_mode):
            return None
    except PermissionError:
        return "storage_permission_required"
    except (FileNotFoundError, NotADirectoryError):
        try:
            if not stat.S_ISDIR(root.stat().st_mode):
                return "source_offline"
        except PermissionError:
            return "storage_permission_required"
        except OSError:
            return "source_offline"
    except OSError:
        return "source_offline"
    return "media_missing"


def media_path_error(uri, config, mappings):
    try:
        local = uri_to_local_fs_path(uri, mappings)
        return local_media_error(*resolve_library_media(local, config, mappings, allow_unconfigured=True))
    except PermissionError:
        return "storage_permission_required"
    except (OSError, ValueError, RuntimeError):
        return "invalid_path"


def checked_nfo(candidate: Path, root: Path) -> Path:
    """Authorize a sidecar in a resolved directory, including its final file component."""
    target = absolute_real_path(candidate)
    if root not in target.parents or target != candidate or candidate.is_symlink():
        raise ValueError("NFO is outside its allowed location")
    return target


def _list_nfos(folder: Path) -> list[Path]:
    with os.scandir(folder) as entries:
        return [
            Path(entry.path) for entry in entries
            if entry.name.lower().endswith(".nfo")
            and (entry.is_symlink() or entry.is_file(follow_symlinks=False))
        ]


def _matching_sidecars(candidates: list[Path], stem: str) -> list[Path]:
    exact = [path for path in candidates if path.stem == stem]
    return exact or [path for path in candidates if path.stem.casefold() == stem.casefold()]


def writable_nfo(
    media: Path, root: Path, video_extensions: set[str], *,
    directory_index: dict[Path, dict[str, list[Path]]] | None = None,
    video=None, repo=None, mappings=None, group=None, expected_number=None, conflict=None,
) -> tuple[Path | None, str | None]:
    """Return the existing sidecar, or the checked path at which one can be created."""
    try:
        if directory_index is None:
            files = _list_nfos(media.parent)
        else:
            # Scoped to one read-only scan. Index names, never authorization
            # decisions: exact-case preference and path checks still run below.
            if media.parent not in directory_index:
                by_stem = {}
                for path in _list_nfos(media.parent):
                    by_stem.setdefault(path.stem.casefold(), []).append(path)
                directory_index[media.parent] = by_stem
            files = directory_index[media.parent].get(media.stem.casefold(), [])
        candidates = _matching_sidecars(files, media.stem)
        if len(candidates) > 1:
            return None, "nfo_ambiguous"
        if not candidates and video is not None and part_token(media.name):
            # Shared reads are opt-in. An exact per-part NFO always wins.
            stem = strip_part_token(media.stem)
            pool = files if directory_index is None else directory_index[media.parent].get(stem.casefold(), [])
            shared = [path for path in pool if path.stem.casefold() == stem.casefold()]
            if shared:
                if group is None and repo is not None:
                    group = resolve_group(repo, video.path, mappings or {})
                if group is not None and group.part_tokens:
                    return _shared_part_nfo(media, root, shared, group, video_extensions, conflict)
        if candidates and candidates[0].stem != media.stem:
            sidecar_stem = candidates[0].stem
            known_extensions = video_extensions.union(DEFAULT_VIDEO_EXTENSIONS)
            if any(
                peer.stem == sidecar_stem
                and peer.suffix.lower() in known_extensions
                and peer.is_file()
                and str(peer.resolve()) != str(media)
                for peer in media.parent.iterdir()
            ):
                return None, "nfo_ambiguous"
    except FileNotFoundError:
        candidates = []
    except OSError:
        return None, "nfo_unreadable"
    candidate = candidates[0] if candidates else media.with_suffix(".nfo")
    candidate = checked_nfo(candidate, root)
    if candidates and (video is not None or expected_number is not None):
        number = expected_number or getattr(video, "number", "") or extract_number(media.name)
        if nfo_conflicts(candidate, number, conflict=conflict):
            return None, "nfo_number_conflict"
    return candidate, None if candidates else "no_nfo"


def _shared_part_nfo(media, root, shared, group, video_extensions, conflict=None):
    """Allow a unique common stem only for an identified, unambiguous multipart work."""
    if len(shared) != 1:
        return None, "nfo_ambiguous"
    target = checked_nfo(shared[0], root)
    extensions = video_extensions.union(DEFAULT_VIDEO_EXTENSIONS)
    # A standalone copy or duplicate part can be present on the card but
    # absent from the index. A DB group alone cannot authorize a shared edit.
    names = [peer.name for peer in media.parent.iterdir()
             if peer.suffix.lower() in extensions and peer.is_file()]
    if media.name not in shared_part_stems(names):
        return None, "nfo_ambiguous"
    numbers = {normalize_number_impl(m.number) for m in group.members if m.number}
    number = next(iter(numbers), "") or extract_number(media.name)
    if len(numbers) > 1 or nfo_conflicts(target, number, conflict=conflict):
        return None, "nfo_number_conflict"
    return target, None


def resolve_output_nfo_dir(output_dir: str, roots: tuple[str, ...], mappings: dict) -> tuple[Path, Path]:
    folder = absolute_real_path(uri_to_local_fs_path(output_dir, mappings))
    resolved_roots = [
        absolute_real_path(uri_to_local_fs_path(root, mappings)) for root in roots if root
    ]
    for root in sorted(resolved_roots, key=lambda path: len(path.parts), reverse=True):
        if folder.is_relative_to(root):
            return folder, root
    raise ValueError("Outside configured output roots")


def resolve_current_output_nfo_dir(output_dir: str, output_uri: str, mappings: dict) -> tuple[Path, Path]:
    if not output_uri or not is_path_under_dir(coerce_to_file_uri(output_dir, mappings), output_uri):
        raise ValueError("Outside current output root")
    return resolve_output_nfo_dir(output_dir, (output_uri,), mappings)


_CATALOGUE = re.compile(r"(?:[A-Z0-9]{1,14}-[0-9]{2,12}|[A-Z][0-9]{4}|[0-9]{6}[-_][0-9]{2,4})")


def catalogue_conflict(expected: str | None, declared: str | None, *, conflict=None) -> bool:
    """Missing or opaque provider IDs do not prove a conflict."""
    if not expected or not declared:
        return False
    first = normalize_number_impl(expected).replace("_", "-")
    second = normalize_number_impl(declared).replace("_", "-")
    differs = bool(first != second and _CATALOGUE.fullmatch(first) and _CATALOGUE.fullmatch(second))
    if differs and conflict is not None:
        conflict.update(video_number=first, nfo_number=second)
    return differs


def describe_conflict(result: dict, conflict: dict) -> dict:
    """Add only verified catalogue IDs, never raw XML, paths or account details."""
    if result.get('error') == 'nfo_number_conflict' and conflict.get('nfo_number'):
        expected, declared = conflict['video_number'], conflict['nfo_number']
        result.update(video_number=expected, nfo_number=declared)
        result['message'] += f' ({expected} ≠ NFO {declared})'
    return result


class ConflictingCatalogueIds(ValueError):
    """An NFO explicitly identifies more than one work."""


def nfo_catalogue(root: ET.Element) -> str:
    """Use the same explicit identifiers for scanning, previewing and publishing."""
    preferred = known = ""
    for node in root:
        if node.tag != "num" and not (
            node.tag == "uniqueid" and (node.get("type") or "").casefold() in ("num", "home")
        ):
            continue
        value = (node.text or "").strip()
        if not value or value == known:
            continue
        preferred = preferred or value
        # Opaque provider IDs are not evidence of two different works.
        if _CATALOGUE.fullmatch(normalize_number_impl(value).replace("_", "-")):
            if catalogue_conflict(known, value):
                raise ConflictingCatalogueIds("contradictory NFO catalogue IDs")
            known = known or value
    return known or preferred


def nfo_conflicts(path: Path, expected: str | None, *, conflict=None) -> bool:
    try:
        return catalogue_conflict(expected, _nfo_number(path, expected or ''), conflict=conflict)
    except ConflictingCatalogueIds:
        return True


def _nfo_number(path: Path, number: str) -> str:
    try:
        root = ET.fromstring(sanitize_nfo_bytes(path.read_bytes()))
    except (OSError, ET.ParseError):
        return ""
    return catalogue_from_root(root, number)


def catalogue_from_root(root: ET.Element, number: str = "") -> str:
    """An untyped provider ID is only a fallback when it is a catalogue number."""
    catalog = nfo_catalogue(root)
    if catalog:
        return normalize_number_impl(catalog)
    # Other providers use id for unrelated opaque keys.
    identifier = normalize_number_impl(nfo_first_text(root, ("id",)))
    return identifier if identifier == number or _CATALOGUE.fullmatch(identifier) else ""


def managed_output_peers(repo, video, folder: Path, mappings: dict, *, file_path="") -> list:
    """Return other records bound to the resolved managed output directory."""
    if repo is None:
        return []
    file_path = file_path or video.path
    mapped_uri = to_file_uri(str(folder), mappings)
    aliases = (
        str(folder), folder.as_posix(), to_file_uri(str(folder)),
        mapped_uri, file_uri_to_server_path(mapped_uri),
    )
    paths = repo.paths_in_managed_output(video.output_dir, aliases=aliases)
    other_paths = [path for path in paths if path != file_path]
    if not other_paths:
        return []
    peers = []
    for other in repo.get_by_paths(other_paths).values():
        try:
            if other.output_dir != video.output_dir:
                other_folder = absolute_real_path(uri_to_local_fs_path(other.output_dir, mappings))
                if str(other_folder) != str(folder) and not other_folder.samefile(folder):
                    continue
        except (ValueError, OSError, RuntimeError):
            continue
        peers.append(other)
    return peers


def locate_output_nfo(video, media_name: str, folder: Path, root: Path, *, repo=None, file_path="",
                      mappings=None, conflict=None):
    """Prefer a sidecar belonging to the requested edition in its managed output."""
    try:
        candidates = _list_nfos(folder)
    except FileNotFoundError:
        candidates = []
    except OSError:
        return None, "nfo_unreadable"
    file_path = file_path or video.path
    mappings = mappings or {}
    peer_rows = managed_output_peers(repo, video, folder, mappings, file_path=file_path)
    peer_names = {row.path: Path(uri_to_local_fs_path(row.path, mappings)).name for row in peer_rows}
    peer_stems = {Path(name).stem for name in peer_names.values()}
    stem = Path(media_name).stem
    if not candidates:
        return None, "nfo_ambiguous" if stem in peer_stems else "no_nfo"

    number = normalize_number_impl(getattr(video, "number", "") or extract_number(media_name) or "")
    single_candidate = len(candidates) == 1
    conflicting = False
    sidecars = _matching_sidecars(candidates, stem)
    if sidecars:
        if len(sidecars) != 1:
            return None, "nfo_ambiguous"
        nfo = checked_nfo(sidecars[0], folder)
        try:
            nfo_number = _nfo_number(nfo, number)
            conflicting = catalogue_conflict(number, nfo_number, conflict=conflict if single_candidate else None)
        except ConflictingCatalogueIds:
            nfo_number = ""
            conflicting = True
        if not conflicting and nfo.stem not in peer_stems and (not number or not nfo_number or nfo_number == number):
            return nfo, None
        candidates.remove(sidecars[0])

    # Regular multipart siblings can share a common sidecar. A candidate with
    # a sibling's exact filename is still scoped to that part.
    if peer_rows and part_token(media_name):
        group = resolve_group(repo, file_path, mappings)
        if group is not None and group.part_tokens:
            group_paths = {member.path for member in group.members}
            peer_rows = [row for row in peer_rows if row.path not in group_paths]
    if number and any(
        normalize_number_impl(row.number or extract_number(peer_names[row.path]) or "") == number
        for row in peer_rows
    ):
        return None, "nfo_ambiguous"
    matches = []
    unknown = []
    for candidate in candidates:
        if candidate.stem in peer_stems or (len(candidates) > 1 and candidate.is_symlink()):
            continue
        target = checked_nfo(candidate, folder)
        try:
            candidate_number = _nfo_number(target, number) or normalize_number_impl(extract_number(candidate.name) or "")
        except ConflictingCatalogueIds:
            conflicting = True
            continue
        conflicting |= catalogue_conflict(number, candidate_number, conflict=conflict if single_candidate else None)
        if number and candidate_number == number:
            matches.append(target)
        elif not candidate_number:
            unknown.append(target)
    if len(matches) == 1:
        return matches[0], None

    if single_candidate and conflicting:
        return None, "nfo_number_conflict"

    # An unnumbered sidecar is only attributable within one title's directory.
    if not peer_rows and not sidecars and folder != root and len(candidates) == len(unknown) == 1:
        return unknown[0], None
    return None, "nfo_ambiguous"


def _locate_output_nfo(video, output_uri: str, path_mappings: dict, *, repo=None, conflict=None):
    if not video.output_dir:
        return None, "no_nfo"
    try:
        folder, root = resolve_current_output_nfo_dir(video.output_dir, output_uri, path_mappings)
        media = Path(uri_to_local_fs_path(video.path, path_mappings))
        path, error = locate_output_nfo(video, media.name, folder, root, repo=repo,
                                        mappings=path_mappings, conflict=conflict)
    except (ValueError, OSError, RuntimeError):
        return None, "invalid_path"
    return (str(path) if path is not None else None), error


def locate_nfo_for_video(
    video, config: dict, path_mappings: dict, *, repo=None, directory_index=None,
    allow_shared_parts=False, group=None, conflict=None, require_media=False,
):
    """Return ``(nfo_path, error_code)`` for one database video row."""
    owning = resolve_owning_output_root(video.path, config)
    if owning is not None:
        return _locate_output_nfo(video, owning[2], path_mappings, repo=repo, conflict=conflict)

    try:
        video_path = uri_to_local_fs_path(video.path, path_mappings)
        media, root, source = resolve_library_media(
            video_path, config, path_mappings, allow_unconfigured=True,
        )
        if source is not None and source.readonly:
            return None, "invalid_path"
        if require_media and (problem := local_media_error(media, root, source)):
            return None, problem
        path, error = writable_nfo(
            media, root, get_video_extensions(config), directory_index=directory_index,
            video=video if allow_shared_parts else None, repo=repo, mappings=path_mappings, group=group,
            expected_number=getattr(video, "number", "") or "", conflict=conflict,
        )
    except (ValueError, OSError, RuntimeError):
        return None, "invalid_path"
    return (str(path), None) if error is None else (None, error)

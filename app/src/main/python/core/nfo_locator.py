"""Locate the sidecar NFO used by a library video."""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path

from core.config import iter_gallery_sources
from core.multipart_group import part_token, resolve_group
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
    video=None, repo=None, mappings=None, group=None,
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
            # Only title/plot callers opt in. An exact per-part NFO always wins.
            stem = strip_part_token(media.stem)
            pool = files if directory_index is None else directory_index[media.parent].get(stem.casefold(), [])
            shared = [path for path in pool if path.stem.casefold() == stem.casefold()]
            if shared:
                if group is None and repo is not None:
                    group = resolve_group(repo, video.path, mappings or {})
                if group is not None and group.part_tokens:
                    return _shared_part_nfo(media, root, shared, group, video_extensions)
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
    return checked_nfo(candidate, root), None if candidates else "no_nfo"


def _shared_part_nfo(media, root, shared, group, video_extensions):
    """Allow a unique common stem only for an identified, unambiguous multipart work."""
    if len(shared) != 1:
        return None, "nfo_ambiguous"
    target = checked_nfo(shared[0], root)
    extensions = video_extensions.union(DEFAULT_VIDEO_EXTENSIONS)
    # A standalone copy can be present on the card but absent from the index.
    if any(
        peer.stem.casefold() == target.stem.casefold()
        and peer.suffix.lower() in extensions and peer.is_file()
        for peer in media.parent.iterdir()
    ):
        return None, "nfo_ambiguous"
    number = next((m.number for m in group.members if m.number), None)
    number = normalize_number_impl(number or extract_number(media.name) or "")
    declared = _nfo_number(target, number)
    if declared and number and declared != number:
        return None, "nfo_ambiguous"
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


def _nfo_number(path: Path, number: str) -> str:
    try:
        root = ET.fromstring(sanitize_nfo_bytes(path.read_bytes()))
    except (OSError, ET.ParseError):
        return ""
    catalog = nfo_first_text(root, ("num", "uniqueid[@type='num']", "uniqueid[@type='home']"))
    if catalog:
        return normalize_number_impl(catalog)
    # Other providers also use id, so only a matching value is evidence.
    identifier = normalize_number_impl(nfo_first_text(root, ("id",)))
    return identifier if identifier == number else ""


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


def locate_output_nfo(video, media_name: str, folder: Path, root: Path, *, repo=None, file_path="", mappings=None):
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
    sidecars = _matching_sidecars(candidates, stem)
    if sidecars:
        if len(sidecars) != 1:
            return None, "nfo_ambiguous"
        nfo = checked_nfo(sidecars[0], folder)
        nfo_number = _nfo_number(nfo, number) if number else ""
        if nfo.stem not in peer_stems and (not nfo_number or nfo_number == number):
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
        candidate_number = _nfo_number(target, number) or normalize_number_impl(extract_number(candidate.name) or "")
        if number and candidate_number == number:
            matches.append(target)
        elif not candidate_number:
            unknown.append(target)
    if len(matches) == 1:
        return matches[0], None

    # An unnumbered sidecar is only attributable within one title's directory.
    if not peer_rows and not sidecars and folder != root and len(candidates) == len(unknown) == 1:
        return unknown[0], None
    return None, "nfo_ambiguous"


def _locate_output_nfo(video, output_uri: str, path_mappings: dict, *, repo=None):
    if not video.output_dir:
        return None, "no_nfo"
    try:
        folder, root = resolve_current_output_nfo_dir(video.output_dir, output_uri, path_mappings)
        media = Path(uri_to_local_fs_path(video.path, path_mappings))
        path, error = locate_output_nfo(video, media.name, folder, root, repo=repo, mappings=path_mappings)
    except (ValueError, OSError, RuntimeError):
        return None, "invalid_path"
    return (str(path) if path is not None else None), error


def locate_nfo_for_video(
    video, config: dict, path_mappings: dict, *, repo=None, directory_index=None,
    allow_shared_parts=False, group=None,
):
    """Return ``(nfo_path, error_code)`` for one database video row."""
    owning = resolve_owning_output_root(video.path, config)
    if owning is not None:
        return _locate_output_nfo(video, owning[2], path_mappings, repo=repo)

    try:
        video_path = uri_to_local_fs_path(video.path, path_mappings)
        media, root, source = resolve_library_media(
            video_path, config, path_mappings, allow_unconfigured=True,
        )
        if source is not None and source.readonly:
            return None, "invalid_path"
        path, error = writable_nfo(
            media, root, get_video_extensions(config), directory_index=directory_index,
            video=video if allow_shared_parts else None, repo=repo, mappings=path_mappings, group=group,
        )
    except (ValueError, OSError, RuntimeError):
        return None, "invalid_path"
    return (str(path), None) if error is None else (None, error)

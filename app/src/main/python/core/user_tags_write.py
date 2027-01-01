"""Shared manual and AI user-tag edits for the database and its NFO sidecar."""

from __future__ import annotations

import threading
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from core.database import Video
from core.favorite_scan import resolve_favorite_folder
from core.logger import get_logger
from core.multipart_group import part_token
from core.multipart_tokens import strip_part_token
from core.nfo_utils import sanitize_nfo_bytes
from core.nfo_locator import (
    ConflictingCatalogueIds,
    catalogue_conflict,
    catalogue_from_root,
    checked_nfo,
    locate_output_nfo,
    resolve_library_media,
    resolve_output_nfo_dir,
    writable_nfo,
)
from core.readonly_paths import resolve_output_root
from core.scrapers.utils import extract_number
from core.video_extensions import get_video_extensions

logger = get_logger(__name__)

_LOCK = threading.RLock()


@contextmanager
def hold_nfo_write():
    """Serialize tag edits and NFO publication in this process."""
    with _LOCK:
        yield


@dataclass
class ApplyResult:
    ok: bool
    error: str = ""
    user_tags: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    nfo_updated: bool = False
    readonly_no_output: bool = False
    nfo_write_blocked: bool = False
    invalid_path: bool = False
    nfo_error: str = ""
    declared_number: str = ""


def _merge_user_tags(existing: list[str], add: list[str], remove: list[str]) -> list[str]:
    unique_add = dict.fromkeys(add)
    after_add = existing + [tag for tag in unique_add if tag not in existing]
    return [tag for tag in after_add if tag not in remove]


def _create_stub(repo, file_path: str, media: Path, local_fs_path: str) -> str:
    if not media.is_file():
        return "檔案不存在"
    try:
        stat = media.stat()
        mtime, size_bytes = stat.st_mtime, stat.st_size
    except OSError:
        mtime, size_bytes = 0.0, 0

    name = Path(local_fs_path)
    try:
        repo.upsert(Video(
            path=file_path,
            number=extract_number(name.name) or "",
            title=name.stem,
            mtime=mtime,
            size_bytes=size_bytes,
        ))
    except Exception as e:
        logger.warning("[user-tags] 建立 stub 紀錄失敗: %s", e)
        return "建立 DB 紀錄失敗"
    return ""


def _invalid_path() -> ApplyResult:
    return ApplyResult(ok=False, error="路徑不在允許的資料夾範圍內", invalid_path=True)


def apply_user_tags(
    repo,
    file_path,
    local_fs_path,
    config,
    *,
    add,
    remove,
    ai_tagged=False,
    nfo_writer=None,
    add_filter=None,
    create_stub=False,
    validate_add=None,
    repo_factory=None,
    resolve_favorites=resolve_favorite_folder,
) -> ApplyResult:
    """Authorize, read, merge, and persist one tag edit under the NFO write lock.

    The manual route can defer opening the repository until path authorization
    and allow insertion of a stub for a file it has not scanned yet.
    """
    if nfo_writer is None:
        from core.nfo_updater import update_nfo_user_tags as nfo_writer

    path_mappings = (config.get("gallery") or {}).get("path_mappings") or {}
    favorite = (config.get("search") or {}).get("favorite_folder")
    with hold_nfo_write():
        nfo = nfo_error = None
        try:
            favorite_root = resolve_favorites(config) if isinstance(favorite, str) and favorite.strip() else ""
            media, root, source = resolve_library_media(
                local_fs_path, config, path_mappings, favorite_root=favorite_root,
                allow_unconfigured=not (create_stub or ai_tagged),
            )
            is_readonly = bool(source and source.readonly)
            if not is_readonly:
                nfo, nfo_error = writable_nfo(media, root, get_video_extensions(config))
        except (ValueError, OSError, RuntimeError):
            return _invalid_path()

        if repo_factory is not None:
            repo = repo_factory()
        video = repo.get_by_path(file_path)
        if is_readonly and video is not None and video.output_dir:
            output_root = resolve_output_root(source, config)
            if output_root:
                try:
                    folder, output_root = resolve_output_nfo_dir(video.output_dir, (output_root,), path_mappings)
                    nfo, nfo_error = locate_output_nfo(
                        video, Path(local_fs_path).name, folder, output_root,
                        repo=repo, file_path=file_path, mappings=path_mappings,
                    )
                except (ValueError, OSError, RuntimeError):
                    return _invalid_path()

        if validate_add is not None:
            error = validate_add(add)
            if error:
                return ApplyResult(ok=False, error=error)

        if video is None:
            if not create_stub:
                return ApplyResult(ok=False, error="找不到影片紀錄")
            error = _create_stub(repo, file_path, media, local_fs_path)
            if error:
                return ApplyResult(ok=False, error=error)
            video = repo.get_by_path(file_path)
            if video is None:
                return ApplyResult(ok=False, error="建立 DB 紀錄失敗")

        # Per-file tag choices must not overwrite all other parts' shared NFO.
        if nfo_error == "no_nfo" and not is_readonly and part_token(media.name):
            try:
                _, reason = writable_nfo(
                    media, root, get_video_extensions(config), video=video,
                    repo=repo, mappings=path_mappings,
                )
                if reason != "no_nfo":
                    nfo, nfo_error = None, reason or "shared_nfo"
            except (OSError, ValueError, RuntimeError):
                return _invalid_path()
        if (nfo is not None and not nfo_error and part_token(media.name)
                and nfo.stem.casefold() == strip_part_token(media.stem).casefold()):
            nfo, nfo_error = None, "shared_nfo"

        existing = list(video.user_tags)
        observed = None
        declared = ""
        if nfo is not None and nfo_error is None:
            try:
                checked_nfo(nfo, nfo.parent)
                observed = nfo.stat().st_mtime
                original = nfo.read_bytes()
                doc = ET.fromstring(sanitize_nfo_bytes(original))
                number = getattr(video, "number", "") or extract_number(media.name) or ""
                declared = catalogue_from_root(doc, number)
                if (catalogue_conflict(number, declared)
                        or catalogue_conflict(extract_number(media.name), declared)):
                    nfo_error = "nfo_number_conflict"
                elif getattr(video, "nfo_user_tags_mtime", None) != observed:
                    # A failed previous removal marks that version as seen. Do not
                    # reintroduce the removed tag from the stale on-disk version.
                    external = [e.text.strip() for e in doc.findall("user_tag") if (e.text or "").strip()]
                    existing = _merge_user_tags(existing, external, [])
            except ConflictingCatalogueIds:
                nfo_error = "nfo_number_conflict"
            except (OSError, ET.ParseError, ValueError, RuntimeError):
                nfo_error = "nfo_unreadable"
        to_add = list(add)
        if add_filter is not None:
            to_add.extend(add_filter(video))
        merged = _merge_user_tags(existing, to_add, remove)
        added = [tag for tag in merged if tag not in existing]
        # Saving tags takes precedence over tags in the sidecar seen by this edit,
        # even if replacing that sidecar fails. Leave the metadata mtime alone.
        options = {"ai_tagged": True} if ai_tagged else {}
        if observed is not None and nfo_error is None:
            options["nfo_user_tags_mtime"] = observed
        if not repo.update_user_tags(file_path, merged, **options):
            return ApplyResult(ok=False, error="DB 更新失敗")
        if ai_tagged and merged == existing:
            return ApplyResult(ok=True, user_tags=merged)

        nfo_updated = False
        if nfo is not None and nfo_error is None:
            try:
                target = checked_nfo(nfo, nfo.parent)
                if target.read_bytes() == original:
                    nfo_updated = nfo_writer(str(target), merged)
                else:
                    nfo_error = "source_changed"
            except Exception as e:
                logger.warning("[user-tags] NFO 寫入失敗（忽略）: %s", e)
            if nfo_updated:
                try:
                    repo.record_nfo_user_tags_mtime(file_path, target.stat().st_mtime)
                except Exception as e:
                    logger.warning("[user-tags] NFO 標籤時間戳更新失敗: %s", e)
        nfo_exists = nfo_error not in (None, "no_nfo") or (
            nfo is not None and nfo_error is None
        )
        return ApplyResult(
            ok=True,
            user_tags=merged,
            added=added,
            nfo_updated=nfo_updated,
            readonly_no_output=is_readonly and not nfo_updated,
            nfo_write_blocked=not is_readonly and nfo_exists and not nfo_updated,
            nfo_error=nfo_error or "",
            declared_number=declared if nfo_error == "nfo_number_conflict" else "",
        )

"""title_writeback.py — 就地改寫 NFO 的標題相關元素（TASK-172-T1，CD-172-4）。

只改 <title>／<originaltitle>／（已存在才同步的）<sorttitle>／<openaver_title_record>，
其餘元素原樣保留。顯示標題計算全部委派 core.nfo_title_format.build_display_title。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from core.android_storage import (
    AndroidStoragePermissionError,
    AndroidStorageWriteError,
)
from core.atomic_write import atomic_write
from core.multipart_group import part_token, resolve_group
from core.nfo_journal import NfoJournal
from core.nfo_locator import (
    ConflictingCatalogueIds,
    catalogue_conflict,
    checked_nfo,
    nfo_catalogue,
    locate_output_nfo,
    resolve_current_output_nfo_dir,
    resolve_library_media,
    local_media_error,
    writable_nfo,
)
from core.nfo_read import nfo_first_text, nfo_text, nfo_title_record
from core.nfo_stat import nfo_mtime_or_none
from core.nfo_title_format import build_display_title, resolve_title_body
from core.nfo_updater import set_element_text
from core.nfo_utils import sanitize_nfo_bytes
from core.organizer import _strip_illegal_xml_chars
from core.path_utils import uri_to_local_fs_path
from core.readonly_paths import resolve_owning_output_root
from core.user_tags_write import hold_nfo_write
from core.video_extensions import get_video_extensions

# 公開別名：路由層寫 DB 前用同一支淨化函式（NFO 與 DB 同值）
strip_illegal_xml_chars = _strip_illegal_xml_chars

_DEFAULT_FORMAT = '[{num}]{title}'


class NfoNotFoundError(Exception):
    """NFO 檔案不存在。"""


class NfoParseError(Exception):
    """NFO 內容無法解析成 XML（sanitize 後仍失敗）。"""


def rewrite_nfo_titles(
    nfo_path,
    *,
    number,
    title_body,
    original_title,
    actors,
    maker,
    date,
    nfo_title_format,
    expected_bytes=None,
) -> bytes:
    """改寫 NFO 的標題元素並回傳寫出的 bytes。

    NFO 不存在 → NfoNotFoundError；XML 無法解析 → NfoParseError（檔案不動）；
    讀／寫的 OSError 不包裝、原樣往外拋。
    """
    path = Path(nfo_path)
    if not path.exists():
        raise NfoNotFoundError(str(nfo_path))

    # sink 淨化（NFO-CTRL-01）：先淨化、後算顯示標題（與 generate_nfo 同序）
    number = _strip_illegal_xml_chars(number)
    title_body = _strip_illegal_xml_chars(title_body)
    original_title = _strip_illegal_xml_chars(original_title)
    maker = _strip_illegal_xml_chars(maker)
    date = _strip_illegal_xml_chars(date)
    actors = [_strip_illegal_xml_chars(a) for a in (actors or [])]

    raw = path.read_bytes()
    if expected_bytes is not None and raw != expected_bytes:
        raise TitleSourceError("source_changed")
    raw = sanitize_nfo_bytes(raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise NfoParseError(str(e)) from e

    display_title, body = build_display_title(
        number, title_body, original_title, actors, maker, date, nfo_title_format,
    )

    if number and not nfo_first_text(root, ("num", "id")):
        set_element_text(root, "num", number, after_tag="title")
    set_element_text(root, "title", display_title, after_tag="num")
    set_element_text(root, "originaltitle", original_title, after_tag="title")
    if root.find("sorttitle") is not None:
        root.find("sorttitle").text = display_title

    for old in list(root.findall("openaver_title_record")):
        root.remove(old)
    if nfo_title_format != _DEFAULT_FORMAT:
        rec = ET.SubElement(root, "openaver_title_record")
        ET.SubElement(rec, "written").text = display_title
        ET.SubElement(rec, "body").text = body

    out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    # A second member of the same work can point to this exact NFO. Keep
    # its timestamp stable while updating the second member's database row.
    if out == raw:
        return out
    # Android／外接儲存上的直接 write_bytes 若中途失敗會把原 NFO 截斷。
    # 同目錄暫存 + replace 讓失敗時原檔保持不變。
    with atomic_write(
        path, mode="wb", suffix=".nfo.tmp", mobile_fallback=True
    ) as fh:
        fh.write(out)
    return out


def create_title_only_nfo(
    nfo_path,
    *,
    number,
    title_body,
    original_title,
    actors,
    maker,
    date,
    nfo_title_format,
) -> bytes:
    """Create a minimal sidecar with title-related fields only.

    This is used by the combined rename flow when a video has no NFO yet.
    It intentionally does not emit the full metadata set produced by
    ``generate_nfo``: only the number needed to resolve the display title,
    the title, the original title, and the title-preservation record (when a
    custom title format is configured).
    """
    path = Path(nfo_path)
    if path.exists():
        raise FileExistsError(str(nfo_path))

    number = _strip_illegal_xml_chars(number)
    title_body = _strip_illegal_xml_chars(title_body)
    original_title = _strip_illegal_xml_chars(original_title)
    maker = _strip_illegal_xml_chars(maker)
    date = _strip_illegal_xml_chars(date)
    actors = [_strip_illegal_xml_chars(a) for a in (actors or [])]

    display_title, body = build_display_title(
        number, title_body, original_title, actors, maker, date, nfo_title_format,
    )

    root = ET.Element("movie")
    if number:
        ET.SubElement(root, "num").text = number
    ET.SubElement(root, "title").text = display_title
    ET.SubElement(root, "originaltitle").text = original_title
    if nfo_title_format != _DEFAULT_FORMAT:
        record = ET.SubElement(root, "openaver_title_record")
        ET.SubElement(record, "written").text = display_title
        ET.SubElement(record, "body").text = body

    out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with atomic_write(
        path, mode="wb", suffix=".nfo.tmp", mobile_fallback=True
    ) as fh:
        fh.write(out)
    return out


def _locate_title_nfo(video, config: dict, path_mappings: dict, repo=None, *, conflict=None):
    """Return a checked existing path or a checked creation path with 'no_nfo'."""
    path_mappings = path_mappings or {}
    try:
        local_fs_path = uri_to_local_fs_path(video.path, path_mappings)
        media, root, source = resolve_library_media(
            local_fs_path, config, path_mappings, allow_unconfigured=True,
        )
        owning = resolve_owning_output_root(video.path, config)
        if not (source and source.readonly):
            if owning is not None:
                return None, "invalid_path"
            if problem := local_media_error(media, root, source):
                return None, problem
            return writable_nfo(
                media, root, get_video_extensions(config), video=video, repo=repo, mappings=path_mappings,
                conflict=conflict,
            )

        if not video.output_dir:
            return None, "no_nfo"
        if owning is None or owning[0] != source:
            return None, "invalid_path"
        folder, output_root = resolve_current_output_nfo_dir(video.output_dir, owning[2], path_mappings)
        media_name = Path(local_fs_path).name
        nfo_path, error = locate_output_nfo(video, media_name, folder, output_root, repo=repo,
                                            mappings=path_mappings, conflict=conflict)
        if error == "no_nfo":
            target = folder / Path(media_name).with_suffix(".nfo")
            return checked_nfo(target, folder), error
        return nfo_path, error
    except (ValueError, OSError, RuntimeError):
        return None, "invalid_path"


def _target_nfo_path(video, config: dict, path_mappings: dict):
    nfo_path, _ = _locate_title_nfo(video, config, path_mappings)
    return nfo_path


class TitleSourceError(Exception):
    """The checked sidecar cannot safely receive the pending translation."""

    def __init__(self, code, member_path=""):
        super().__init__(code)
        self.code = code
        self.member_path = member_path


def _checked_source(path, video, fmt):
    """Snapshot title fields only. Unrelated edits made during inference survive."""
    if not path.exists():
        return None, None
    try:
        raw = path.read_bytes()
        doc = ET.fromstring(sanitize_nfo_bytes(raw))
    except (OSError, ET.ParseError, ValueError) as exc:
        raise TitleSourceError("nfo_unreadable", video.path) from exc
    try:
        number = nfo_catalogue(doc) or nfo_text(doc, "id")
    except ConflictingCatalogueIds as exc:
        raise TitleSourceError("nfo_number_conflict", video.path) from exc
    if catalogue_conflict(video.number, number):
        raise TitleSourceError("nfo_number_conflict", video.path)
    title = nfo_text(doc, "title")
    original = nfo_text(doc, "originaltitle")
    record = nfo_title_record(doc)
    body = resolve_title_body(
        title, video.number or "", video.actresses, video.maker, video.release_date, fmt, record,
    ) if title else ""
    if ((title and (video.title or "").strip() not in (title, body))
            or (original and original != (video.original_title or "").strip()
                and original != (video.title or "").strip())):
        raise TitleSourceError("source_changed", video.path)
    return (number, title, original, nfo_text(doc, "sorttitle"), record), raw


def capture_title_sources(repo, members, targets, config, mappings):
    """Identify writable members before sending a request, outside the DB transaction."""
    fmt = (config.get("scraper") or {}).get("nfo_title_format", _DEFAULT_FORMAT)
    sources = {}
    owners = set()
    target_paths = {v.path for v in targets}
    shared_text = {}
    for member in members:
        path, error = _locate_title_nfo(member, config, mappings, repo)
        if member.path not in target_paths:
            if path is not None:
                owners.add(path)
            continue
        if path is None:
            raise TitleSourceError(error or "invalid_path", member.path)
        context = (member.title, member.number, tuple(member.actresses or ()))
        if shared_text.setdefault(path, context) != context:
            raise TitleSourceError("source_changed", member.path)
        fields, _ = _checked_source(path, member, fmt)
        sources[member.path] = (path, fields)
    for member_path, (path, _) in sources.items():
        if path in owners:
            raise TitleSourceError("source_changed", member_path)
    return sources


class TitleWriteBatch(NfoJournal):
    """One logical work. Validate all members, then commit their rows together."""

    def __init__(self, repo, sources):
        self.repo = repo
        self.sources = sources
        super().__init__()
        self.updates = []

    def validate(self, video, path, fmt):
        expected_path, expected = self.sources[video.path]
        if path != expected_path:
            raise TitleSourceError("source_changed", video.path)
        if path in self.written:
            # A shared sidecar is published once, with one cached mtime.
            if path.read_bytes() != self.written[path][1]:
                raise TitleSourceError("source_changed", video.path)
            return None
        current, before = _checked_source(path, video, fmt)
        if current != expected:
            raise TitleSourceError("source_changed", video.path)
        return before

    def publish(self, members, targets, config, mappings, write_one):
        # No AI call or network operation runs while holding the NFO lock.
        with hold_nfo_write():
            try:
                current = capture_title_sources(self.repo, members, targets, config, mappings)
                if current != self.sources:
                    raise TitleSourceError("source_changed")
                results = []
                for member in targets:
                    result = write_one(self, member)
                    if not result.get("success"):
                        raise TitleSourceError(result.get("error") or "nfo_write_failed", member.path)
                    results.append(result)
                if not self.current():
                    raise TitleSourceError("source_changed")
                if self.updates:
                    try:
                        ok = self.repo.update_title_group(self.updates)
                    except Exception as exc:
                        raise TitleSourceError("db_write_failed") from exc
                    if not ok:
                        raise TitleSourceError("source_changed")
                return results[0]
            except TitleSourceError as exc:
                if not self.rollback():
                    return {"success": False, "error": "nfo_rollback_failed"}
                return {"success": False, "error": exc.code, "failed_member_path": exc.member_path}
            except Exception:
                if not self.rollback():
                    return {"success": False, "error": "nfo_rollback_failed"}
                raise


def _title_owners(repo, video, sidecar, config, mappings):
    """Only synchronize parts with this exact, authorized sidecar."""
    owners = [video]
    name = Path(uri_to_local_fs_path(video.path, mappings)).name
    if not part_token(name):
        return owners
    group = resolve_group(repo, video.path, mappings)
    if group is None or not group.part_tokens:
        return owners
    for member in group.members:
        if member.path == video.path:
            continue
        target, error = _locate_title_nfo(member, config, mappings, repo)
        if not error and target == sidecar:
            if catalogue_conflict(video.number, member.number):
                raise TitleSourceError("nfo_number_conflict", member.path)
            owners.append(member)
    return owners


def _save_single_title(repo, owners, path, before, published, body, original, mtime):
    journal = NfoJournal()
    journal.written[path] = (before, published)
    try:
        if not journal.current():
            return "source_changed"
        if len(owners) == 1:
            owner = owners[0]
            ok = repo.update_titles(owner.path, body, original, mtime, expected=owner)
        else:
            ok = repo.update_title_group([
                (owner.path, body, original, mtime, owner) for owner in owners
            ])
        if ok:
            return None
        error = "source_changed"
    except Exception:
        error = "db_write_failed"
    return error if journal.rollback() else "nfo_rollback_failed"


def apply_title_writeback(
    repo,
    video,
    title: str,
    original_title: str | None,
    config: dict,
    path_mappings: dict,
    *,
    create_nfo=None,
    expected_title: str | None = None,
    expected_original_title: str | None = None,
) -> dict:
    """Write one title to its sidecar and DB, preserving other NFO fields.

    The Web caller supplies its existing full NFO writer for new files. The
    post-ingest caller creates a title-only sidecar.
    """
    fmt = (config.get("scraper") or {}).get("nfo_title_format", _DEFAULT_FORMAT)
    clean_title = strip_illegal_xml_chars(title).strip()
    if not clean_title:
        return {"success": False, "error": "title_empty"}
    batch = repo if isinstance(repo, TitleWriteBatch) else None
    if batch is not None:
        repo = batch.repo
    with hold_nfo_write():
        selected = video
        video = repo.get_by_path(video.path)
        if video is None:
            return {"success": False, "error": "not_found"}
        # Check inside the write lock. A model reply can arrive after a manual
        # edit, a different translation, or a batch update of the same title.
        if ((batch is not None and (video.id, video.number) != (selected.id, selected.number))
                or (expected_title is not None and (video.title or "") != expected_title)
                or (expected_original_title is not None
                    and (video.original_title or "") != expected_original_title)):
            return {"success": False, "error": "source_changed"}
        _, body = build_display_title(
            video.number or "", clean_title, "", video.actresses, video.maker,
            video.release_date, fmt,
        )
        if not body:
            return {"success": False, "error": "title_empty"}
        new_original = strip_illegal_xml_chars(
            original_title
            if original_title is not None
            else (video.original_title or video.title)
        )
        title_fields = dict(
            number=video.number or "",
            title_body=body,
            original_title=new_original,
            actors=video.actresses,
            maker=video.maker,
            date=video.release_date,
            nfo_title_format=fmt,
        )
        conflict = {}
        nfo_path, locate_error = _locate_title_nfo(video, config, path_mappings, repo, conflict=conflict)
        if nfo_path is None:
            return {"success": False, "error": locate_error, **conflict}
        try:
            nfo_path = checked_nfo(nfo_path, nfo_path.parent)
            shared = batch is not None and nfo_path in batch.written
            guarded = expected_title is not None or expected_original_title is not None
            before = None
            if batch is not None:
                before = batch.validate(video, nfo_path, fmt)
            else:
                owners = _title_owners(repo, video, nfo_path, config, path_mappings)
                if guarded or (video.title or "").strip():
                    _, before = _checked_source(nfo_path, video, fmt)
                elif nfo_path.exists():
                    before = nfo_path.read_bytes()
            created = locate_error == "no_nfo" and not nfo_path.exists()
            if created:
                try:
                    if create_nfo is None:
                        create_title_only_nfo(nfo_path, **title_fields)
                    elif not create_nfo(nfo_path, video, body, new_original, config):
                        return {"success": False, "error": "nfo_write_failed"}
                except FileExistsError:
                    if guarded or batch is not None:
                        return {"success": False, "error": "source_changed"}
                    # A sidecar that appeared after discovery still needs a surgical edit.
                    nfo_path = checked_nfo(nfo_path, nfo_path.parent)
                    _, before = _checked_source(nfo_path, video, fmt)
                    created = False
            if not shared:
                if not created:
                    out = rewrite_nfo_titles(nfo_path, expected_bytes=before, **title_fields)
                else:
                    out = nfo_path.read_bytes()
                if batch is not None:
                    batch.written[nfo_path] = (before, out)
        except TitleSourceError as exc:
            return {"success": False, "error": exc.code}
        except (ValueError, RuntimeError):
            return {"success": False, "error": "invalid_path"}
        except NfoNotFoundError:
            return {"success": False, "error": "no_nfo"}
        except NfoParseError:
            return {"success": False, "error": "nfo_unreadable"}
        except AndroidStoragePermissionError:
            return {"success": False, "error": "storage_permission_required"}
        except (AndroidStorageWriteError, OSError):
            return {"success": False, "error": "nfo_write_failed"}

        new_mtime = nfo_mtime_or_none(nfo_path)
        if new_mtime is None:
            new_mtime = video.nfo_mtime
        if batch is None:
            error = _save_single_title(
                repo, owners, nfo_path, before, out, body, new_original, new_mtime,
            )
            if error:
                return {"success": False, "error": error}
        else:
            batch.updates.append((video.path, body, new_original, new_mtime, video))

        result = {
            "success": True,
            "title": body,
            "original_title": new_original,
            "nfo_mtime": new_mtime,
            "nfo_updated": True,
        }
        if created:
            result["nfo_created"] = True
        return result

"""Read and update ``<plot>`` / ``<originalplot>`` in an existing NFO.

Only these two elements are changed.  The write goes through the shared atomic
writer so Android external-storage failures cannot truncate the original NFO.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional, Tuple, Union

from core.android_storage import AndroidStoragePermissionError
from core.atomic_write import atomic_write
from core.logger import get_logger
from core.nfo_journal import NfoJournal
from core.nfo_locator import (
    ConflictingCatalogueIds, catalogue_conflict, catalogue_from_root, locate_nfo_for_video,
)
from core.user_tags_write import hold_nfo_write
from core.nfo_updater import set_element_text
from core.nfo_utils import sanitize_nfo_bytes
from core.title_writeback import (
    NfoNotFoundError,
    NfoParseError,
    TitleSourceError,
    strip_illegal_xml_chars,
)


logger = get_logger(__name__)


class PlotEmptyError(Exception):
    """NFO has no non-empty ``<plot>`` element."""


class PlotChangedError(Exception):
    """The plot no longer matches the original saved by this batch."""


def _check_plot_owner(root, expected_number, conflict=None):
    # A sidecar can be replaced while waiting for a remote result. Check the
    # same bytes being edited, even when both movies have an empty/same plot.
    if expected_number is None:
        return
    try:
        declared = catalogue_from_root(root, expected_number)
    except ConflictingCatalogueIds as exc:
        raise TitleSourceError("nfo_number_conflict") from exc
    if catalogue_conflict(expected_number, declared, conflict=conflict):
        raise TitleSourceError("nfo_number_conflict")


def read_nfo_plots(nfo_path: Union[str, Path]) -> Tuple[str, str]:
    """Return ``(plot, original_plot)`` while preserving internal newlines."""
    path = Path(nfo_path)
    if not path.exists():
        raise NfoNotFoundError(str(nfo_path))
    raw = sanitize_nfo_bytes(path.read_bytes())
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise NfoParseError(str(exc)) from exc
    plot = (root.findtext("plot") or "").strip()
    original = (root.findtext("originalplot") or "").strip()
    return plot, original


def rewrite_nfo_plot(
    nfo_path: Union[str, Path],
    *,
    new_plot: str,
    new_original: Optional[str],
    expected_source: Optional[str] = None,
    expected_plots: Optional[Tuple[str, str]] = None,
    allow_empty_existing: bool = False,
    expected_bytes: bytes | None = None,
    expected_number: str | None = None,
    conflict: dict | None = None,
) -> bytes:
    """Rewrite plot fields and return the serialized XML.

    ``new_original`` uses three states: ``None`` keeps the existing value,
    ``""`` removes ``<originalplot>``, and a non-empty string replaces it.
    """
    path = Path(nfo_path)
    if not path.exists():
        raise NfoNotFoundError(str(nfo_path))

    new_plot = strip_illegal_xml_chars(new_plot)
    if new_original is not None:
        new_original = strip_illegal_xml_chars(new_original)

    raw = path.read_bytes()
    if expected_bytes is not None and raw != expected_bytes:
        raise PlotChangedError(str(nfo_path))
    raw = sanitize_nfo_bytes(raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise NfoParseError(str(exc)) from exc

    _check_plot_owner(root, expected_number, conflict)
    plot_elem = root.find("plot")
    if expected_source is not None:
        expected_plots = (expected_source, expected_source)
    if expected_plots is not None and expected_plots != (
        (root.findtext("plot") or "").strip(),
        (root.findtext("originalplot") or "").strip(),
    ):
        raise PlotChangedError(str(nfo_path))
    if not allow_empty_existing and (plot_elem is None or not (plot_elem.text or "").strip()):
        raise PlotEmptyError(str(nfo_path))

    old_plot = plot_elem.text or "" if plot_elem is not None else ""
    old_original_elem = root.find("originalplot")
    old_original = (
        old_original_elem.text or ""
        if old_original_elem is not None
        else None
    )

    plot_same = plot_elem is not None and old_plot == new_plot
    if new_original is None:
        original_same = True
    elif new_original == "":
        original_same = old_original_elem is None
    else:
        original_same = (
            old_original_elem is not None and old_original == new_original
        )
    if plot_same and original_same:
        return raw

    set_element_text(root, "plot", new_plot, after_tag="premiered")
    if new_original is None:
        pass
    elif new_original == "":
        if old_original_elem is not None:
            root.remove(old_original_elem)
    else:
        set_element_text(
            root,
            "originalplot",
            new_original,
            after_tag="plot",
        )

    out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with atomic_write(
        path,
        mode="wb",
        suffix=".nfo.tmp",
        mobile_fallback=True,
    ) as handle:
        handle.write(out)
    return out


def fill_empty_nfo_plot(
    nfo_path: Union[str, Path],
    *,
    new_plot: str,
    new_original: str,
    expected_bytes: bytes | None = None,
    expected_number: str | None = None,
) -> bool:
    """Fill ``<plot>`` only when it is missing or empty.

    Returns ``True`` when the file changed and ``False`` when another process
    already populated the plot. Existing summaries are never overwritten.
    """
    path = Path(nfo_path)
    if not path.exists():
        raise NfoNotFoundError(str(nfo_path))

    plot_text = strip_illegal_xml_chars(new_plot).strip()
    original_text = strip_illegal_xml_chars(new_original).strip()
    if not plot_text:
        raise PlotEmptyError(str(nfo_path))

    raw = path.read_bytes()
    if expected_bytes is not None and raw != expected_bytes:
        raise PlotChangedError(str(nfo_path))
    raw = sanitize_nfo_bytes(raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise NfoParseError(str(exc)) from exc

    _check_plot_owner(root, expected_number)
    plot_elem = root.find("plot")
    if plot_elem is not None and (plot_elem.text or "").strip():
        return False

    set_element_text(root, "plot", plot_text, after_tag="premiered")
    if original_text:
        set_element_text(
            root,
            "originalplot",
            original_text,
            after_tag="plot",
        )
    else:
        original_elem = root.find("originalplot")
        if original_elem is not None:
            root.remove(original_elem)

    out = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with atomic_write(
        path,
        mode="wb",
        suffix=".nfo.tmp",
        mobile_fallback=True,
    ) as handle:
        handle.write(out)
    return True


def publish_plot_targets(repo, candidate, config, mappings, source, translated, translating, cancel):
    """One result may have multiple owners or sidecars. Never publish just a prefix."""
    journal = NfoJournal()
    targets = []
    mtimes = []
    with hold_nfo_write():
        try:
            owners = repo.get_by_paths([path for _, paths in candidate.nfo_targets for path in paths])
            for name, paths in candidate.nfo_targets:
                if cancel.is_set():
                    raise PlotChangedError()
                file = Path(name)
                for path in paths:
                    video = owners.get(path)
                    if not video or catalogue_conflict(candidate.number, video.number):
                        raise PlotChangedError()
                    current, error = locate_nfo_for_video(
                        video, config, mappings, repo=repo, allow_shared_parts=True, require_media=True,
                    )
                    if error or not current or Path(current) != file:
                        raise TitleSourceError(error or "nfo_ambiguous")
                before = file.read_bytes()
                if translating:
                    expected = candidate.expected_plots.get(name, (source, source))
                    out = rewrite_nfo_plot(
                        name, new_plot=translated,
                        new_original=None if expected[1] else source,
                        expected_plots=expected, allow_empty_existing=not expected[0],
                        expected_bytes=before, expected_number=candidate.number or "",
                    )
                else:
                    if not fill_empty_nfo_plot(
                        name, new_plot=translated, new_original=source, expected_bytes=before,
                        expected_number=candidate.number or "",
                    ):
                        continue
                    out = file.read_bytes()
                journal.written[file] = (before, out)
                targets.append((name, paths))
                mtime = file.stat().st_mtime
                mtimes.extend((path, mtime) for path in paths)
            if cancel.is_set() or not journal.current():
                raise PlotChangedError()
            if mtimes:
                try:
                    if not repo.update_nfo_mtimes(mtimes):
                        raise TitleSourceError("db_write_failed")
                except Exception as exc:
                    raise TitleSourceError("db_write_failed") from exc
            return targets, ""
        except PlotChangedError:
            error = ""
        except TitleSourceError as exc:
            error = exc.code
        except AndroidStoragePermissionError:
            error = "storage_permission_required"
        except (NfoNotFoundError, FileNotFoundError):
            error = "no_nfo"
        except NfoParseError:
            error = "nfo_unreadable"
        except Exception:
            logger.warning("Failed to publish synopsis to sidecars", exc_info=True)
            error = "nfo_write_failed"
        return [], error if journal.rollback() else "nfo_rollback_failed"

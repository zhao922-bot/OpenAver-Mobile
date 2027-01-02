"""Shared membership and work identity for scan, batch jobs and library counts."""
from __future__ import annotations


def visible_rows(rows, config, *, extensions=None):
    from core.config import get_configured_gallery_dirs
    from core.gallery_scanner import video_matches_scan_filters
    from core.path_utils import is_path_under_dir
    from core.video_extensions import get_video_extensions

    gallery = config.get("gallery") or {}
    roots, mappings = get_configured_gallery_dirs(config)
    minimum = (gallery.get("min_size_mb") or 0) * 1024 * 1024
    # An explicit empty selection is empty. Some internal callers provide
    # pre-scoped rows without a gallery policy.
    limited = "directories" in gallery
    if (extensions is None and not limited and not minimum
            and not (config.get("scraper") or {}).get("video_extensions")):
        return list(rows)
    if extensions is None:
        extensions = get_video_extensions(config)
    return [
        v for v in rows
        if (not limited or any(is_path_under_dir(v.path, root) for root in roots))
        and video_matches_scan_filters(v, extensions, minimum, mappings)
    ]


def editions(rows, config, *, extensions=None):
    from core.multipart_group import logical_video_groups

    return logical_video_groups(visible_rows(rows, config, extensions=extensions), (config.get("gallery") or {}).get("path_mappings", {}))


def work_groups(groups):
    """One entry per work. Keep edition boundaries for physical sidecar access."""
    from core.mobile_works import work_identity

    grouped = {}
    for group in groups:
        key = work_identity(group)
        grouped.setdefault(key, []).append(group)
    return list(grouped.values())


def counts(groups, db_path):
    from core.mobile_media import library_index
    from core.mobile_works import group_works

    facts = library_index(db_path).snapshot() if db_path else {}
    works = group_works(groups, facts, {})
    return dict(total=len(works), versions=sum(1 + len(w.others) for w in works),
                files=sum(len(group.members) for group in groups))


def maintenance_scope(rows, config):
    """Count reachable files and bind confirmation to the exact same selection."""
    import hashlib
    import json
    from core.nfo_locator import media_path_error

    visible = visible_rows(rows, config)
    mappings = (config.get("gallery") or {}).get("path_mappings", {})
    digest = hashlib.sha256()
    eligible = []
    summary = {"filtered_files": len(rows) - len(visible)}
    for row in visible:
        if error := media_path_error(row.path, config, mappings):
            summary[error] = summary.get(error, 0) + 1
            continue
        eligible.append(row)
        digest.update(json.dumps((row.path, row.number, row.size_bytes, row.mtime)).encode())
    summary.update(scope_id=digest.hexdigest(), eligible_files=len(eligible))
    return summary, eligible


def flattened_works(versions):
    """For work counts only. Never use this list as a multipart playlist."""
    from core.multipart_group import VideoGroup

    return [VideoGroup([row for group in work for row in group.members], [])
            for work in work_groups(versions)]

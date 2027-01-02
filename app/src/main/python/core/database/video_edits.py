"""Personal data held outside the disposable video index, in the same DB backup."""
from __future__ import annotations

import hashlib
import json


def _owner(number, size, mtime):
    from core.scrapers.utils import normalize_number_impl
    number = normalize_number_impl(number or "").replace("_", "-")
    if number:
        return number
    if size and mtime:
        return f"file:{size}:{mtime:.6f}"
    return None


def archive_edits(cursor, paths=None):
    """Called under the same write transaction as pruning the rows.

    Keep the path as part of the key. Multiple parts and multiple versions may
    share a catalogue number but not the cast overrides, crop or user tags.
    """
    where = ""
    if paths is not None:
        where = " AND v.path IN (" + ",".join("?" for _ in paths) + ")"
    rows = cursor.execute("""
        SELECT v.path, v.number, v.size_bytes, v.mtime, v.user_rating, v.user_tags,
               v.cast_original, v.actresses, v.cast_source, v.crop_mode,
               v.auto_focal, v.cover_path, s.prior_edits
        FROM videos v LEFT JOIN video_scan_state s ON s.video_id = v.id
        WHERE (v.user_rating > 0 OR v.user_tags NOT IN ('', '[]') OR v.cast_original IS NOT NULL
               OR v.crop_mode != 'auto' OR s.prior_edits IS NOT NULL)
    """ + where, paths or ()).fetchall()
    snapshots = []
    for path, num, size, mtime, rating, tags, original, actors, source, mode, focal, cover, prior in rows:
        for key, saved in (json.loads(prior) if prior else {}).items():
            snapshots.append((path, key, json.dumps(saved, ensure_ascii=False)))
        owner = _owner(num, size, mtime)
        if rating or tags not in (None, "", "[]") or original is not None or mode != "auto":
            # Unidentified legacy rows can be backed up but must not auto-attach.
            saved = dict(rating=rating, tags=tags, original=original, actors=actors if original is not None else None,
                         source=source, mode=mode, focal=focal, cover=cover)
            snapshots.append((path, owner or "", json.dumps(saved, ensure_ascii=False)))
    if snapshots:
        cursor.executemany("""
            INSERT OR REPLACE INTO video_edit_archive (path, owner, edits) VALUES (?, ?, ?)
        """, snapshots)


def reclaim(cursor, video):
    owner = _owner(video.number, video.size_bytes, video.mtime)
    if not owner:
        return None
    args = (video.path, owner)
    row = cursor.execute(
        "SELECT edits FROM video_edit_archive WHERE path = ? AND owner = ?", args,
    ).fetchone()
    if not row:
        return None
    cursor.execute("DELETE FROM video_edit_archive WHERE path = ? AND owner = ?", args)
    return json.loads(row[0])


def impact(conn):
    total, favorites, cast, tags, crops = conn.execute("""
        SELECT COUNT(*), COUNT(CASE WHEN user_rating > 0 THEN 1 END),
               COUNT(cast_original), COUNT(CASE WHEN user_tags NOT IN ('', '[]') THEN 1 END),
               COUNT(CASE WHEN crop_mode = 'manual' THEN 1 END)
        FROM videos
    """).fetchone()
    archived = conn.execute("SELECT COUNT(*) FROM video_edit_archive").fetchone()[0]
    for prior, in conn.execute("SELECT prior_edits FROM video_scan_state WHERE prior_edits IS NOT NULL"):
        archived += len(json.loads(prior))
    return dict(files=total, favorites=favorites, cast=cast, tags=tags, crops=crops, archived=archived)


def reset_revision(conn):
    """Detect edits between exporting the backup and confirming a full reset."""
    digest = hashlib.sha256()
    for table in ("videos", "video_scan_state", "video_edit_archive"):
        digest.update(table.encode())
        for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            digest.update(json.dumps(tuple(row), ensure_ascii=False).encode())
    return digest.digest()

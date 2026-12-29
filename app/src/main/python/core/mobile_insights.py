"""Local, read-only analytics for the same scoped works as the mobile gallery."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.parse import unquote

from core import actress_photo, mobile_actor_cards as cards, mobile_works
from core.database import connection
from core.database.video import strongest_rating
from core.database.version_tracker import compute_etag
from core.path_utils import uri_to_local_fs_path

PROFILE = ('birth', 'height', 'cup', 'bust', 'waist', 'hip')


def disk_space(roots, mappings):
    """Do not add up free space for multiple folders on the same volume."""
    disks = {}
    for uri in sorted(roots):
        root = Path(uri_to_local_fs_path(uri, mappings))
        if not root.is_absolute() or '..' in root.parts:
            continue
        try:
            device = root.stat().st_dev
            if device not in disks:
                total, _, free = shutil.disk_usage(root)
                disks[device] = dict(total=total, free=free, folders=[])
            disks[device]['folders'].append(root.name or root.anchor)
        except (OSError, ValueError):
            disks[uri] = dict(folders=[root.name or root.anchor])
    return list(disks.values())


def _local_photos():
    # One listing of the app's own cache, never a glob per performer.
    try:
        return {p.stem for p in actress_photo.GFRIENDS_DIR.iterdir()
                if p.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp', '.avif', '.gif')}
    except OSError:
        return set()


def actor_data(db, people):
    """Profile cache, favorite profile, then explicit edits. No remote lookup."""
    photos = _local_photos()
    with closing(connection.get_connection(db)) as conn:
        conn.row_factory = sqlite3.Row
        local, profiles = {}, {}
        for prefix, target in ((cards._CARD, local), (cards._PROFILE, profiles)):
            for key, raw in conn.execute('SELECT key,value FROM app_meta WHERE key GLOB ?', (prefix+'*',)):
                try:
                    value = json.loads(raw)
                    if isinstance(value, dict):
                        target[key[len(prefix):]] = value
                except (ValueError, TypeError):
                    continue
        favorites = {row['name']: dict(row) for row in conn.execute(
            'SELECT name,birth,height,cup,bust,waist,hip FROM actresses')}
        mapping = cards.primary_names(conn)
        people = set(people) | {mapping.get(n, n) for n in favorites}
        result = {}
        for name in people:
            card = local.get(name, {})
            profile = profiles.get(name, {}).get('text')
            values = dict(profile) if isinstance(profile, dict) else {}
            values.update({k: v for k, v in favorites.get(name, {}).items() if v})
            if isinstance(card.get('values'), dict):
                values.update(card['values'])
            item = {k: values[k] for k in PROFILE if isinstance(values.get(k), (str, int)) and values[k]}
            photo = card.get('photo') or name
            if not isinstance(photo, str):
                photo = name
            has_photo = any(actress_photo.sanitize_filename(p) in photos for p in (name, photo))
            grade = card.get('grade', 1)
            result[name] = dict(item, grade=(grade if grade in (1, 2, 3) else 1) if name in favorites else 0,
                                hasPhoto=has_photo, photoName=name)
        return result


def _utc(row):
    raw = getattr(row, 'created_at', None)
    try:
        stamp = datetime.fromisoformat(str(raw))
        if not stamp.tzinfo:  # SQLite CURRENT_TIMESTAMP
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    except (OverflowError, ValueError):
        return None


def _extension(uri):
    ext = Path(unquote(uri.rsplit('/', 1)[-1])).suffix[1:].upper()
    return ext if re.fullmatch('[A-Z0-9]{1,8}', ext) else ''


def members(work):
    return [v for group in (work.lead, *work.others) for v in mobile_works.playable(group)]


def local_titles(db):
    """Share the offline name check's cache rules. Never start a lookup."""
    from core import mobile_name_online
    cache = mobile_name_online.TitleCache(db)
    try:
        stamp = cache.path.stat().st_mtime_ns
    except OSError:
        return (), lambda _: None
    pool = mobile_name_online.providers()
    return (stamp, tuple(pool)), cache.reader(pool)


def cached_original(row, lookup):
    if not row.number or (row.original_title or '').strip():
        return ''
    hit = lookup(row.number.strip().upper())
    return (hit or {}).get('title', '')


def audit_key(work, cached):
    # A probe or grade update must not discard a completed sidecar check.
    # Include the preferred edition and all files, with no paths on the wire.
    signature = tuple(
        tuple((v.id, v.path, v.mtime, v.size_bytes, v.nfo_mtime,
               v.cover_path, v.number, v.original_title) for v in mobile_works.playable(group))
        for group in (work.lead, *work.others))
    return compute_etag(0, signature, {'cached': cached})[1:25]


def record(work, facts, base, duplicate, lookup):
    row = work.lead.members[0]
    cached = cached_original(row, lookup)
    files = members(work)
    main = mobile_works.playable(work.lead)
    info = mobile_works.media_for(work.lead, facts)
    tracks = [(facts.get(v.path) or {}).get('subtitle_tracks') for v in main]
    embedded = True if any(tracks) else None if None in tracks else False
    missing = {
        'cover': not row.cover_path,
        'nfo': not row.nfo_mtime,
        'original': not (row.original_title or cached).strip(),
        'cast': not base['actresses'],
        'tags': not any(str(t).strip() for t in row.tags or ()),
        'date': not base['date'],
        'duplicate': duplicate,
        'versions': bool(work.others),
        'probe': any(facts.get(v.path) == {} for v in files),
    }
    minutes = info.get('duration_ms', 0) / 60000 or max(0, row.duration or 0)
    return dict(base, id=mobile_works.selection_id(work), auditKey=audit_key(work, cached),
                files=len(files), versions=1 + len(work.others),
                bytes=sum(max(0, v.size_bytes or 0) for v in files), minutes=minutes,
                added=min(filter(None, map(_utc, files)), default=None),
                grade=strongest_rating(g.members[0].user_rating for g in (work.lead, *work.others)),
                quality=info.get('tier', ''), codec=info.get('codec', ''), format=_extension(main[0].path),
                embedded=embedded, issues=[k for k, flag in missing.items() if flag])


def records(works, facts, serialize, lookup, context, previous):
    """Reuse a row only while all of its metadata, visibility and media agree.

    Work and its member rows are dataclasses. playable_indices is assigned by
    the gallery after grouping and must be compared separately. Never link
    consecutive caches to one another.
    """
    def number(w):
        return (w.lead.members[0].number or '').strip().upper()

    def same_files(before, work):
        if before != work:
            return False
        for a, b in zip((before.lead, *before.others), (work.lead, *work.others)):
            if getattr(a, 'playable_indices', None) != getattr(b, 'playable_indices', None):
                return False
            if any(old_facts.get(v.path) != facts.get(v.path) for v in b.members):
                return False
        return True

    old_rows = {}
    if previous and previous[0] == context:
        _, old_works, old_facts, old_rows = previous
    counts = Counter(number(w) for w in works.values() if number(w))
    rows = {}
    for key, work in works.items():
        duplicate = counts[number(work)] > 1
        cached = old_rows.get(key)
        if (cached and ('duplicate' in cached['issues']) == duplicate
                and same_files(old_works[key], work)):
            rows[key] = cached
        else:
            rows[key] = record(work, facts, serialize(work.lead.members[0]), duplicate, lookup)
    return list(rows.values()), (context, works, facts, rows)


def issues_for_actors(db, people):
    with closing(connection.get_connection(db)) as conn:
        return cards.duplicate_pairs(conn, set(people))['pairs']


def _download_parts(roots):
    """Inspect only the known app naming scheme, one directory below each source.
    Do not label interrupted tasks as orphaned or offer to delete their data.
    """
    from core import mobile_download
    folders = set()
    for root in roots:
        try:
            if not root.is_absolute() or root.resolve(strict=True) != root:
                continue
            folders.add(root)
            for child in root.iterdir():
                if not child.is_symlink() and child.is_dir() and child.resolve() == child:
                    folders.add(child)
        except (ValueError, OSError, RuntimeError):
            continue
    queue = mobile_download._instance
    known = None
    if queue is not None:
        with queue.lock:
            known = set(queue.items)
            folders.add(queue.journal.parent)
    result = dict(count=0, bytes=0, untracked=0 if known is not None else None)
    for folder in folders:
        try:
            for item in folder.glob('.openaver_*.part'):
                match = re.fullmatch(r'\.openaver_([a-f0-9]{32})\.part', item.name)
                if match and not item.is_symlink() and item.is_file():
                    result['bytes'] += item.stat().st_size
                    result['count'] += 1
                    if known is not None and match[1] not in known:
                        result['untracked'] += 1
        except (OSError, ValueError):
            continue
    return result


def _local_file(row, roots, mappings):
    from core.mobile_name_check import _in_scope
    path = Path(uri_to_local_fs_path(row.path, mappings))
    if not _in_scope(path, roots):
        raise ValueError('out of scope')
    with path.open('rb') as fh:
        if not fh.read(1):
            raise ValueError('empty')
    return path


def _sidecars(path, config, flags, folders, known):
    from core import mobile_name_check as names
    from core.video_extensions import get_video_extensions
    if path.parent not in folders:
        entries = list(path.parent.iterdir())
        extensions = get_video_extensions(config)
        folders[path.parent] = (entries, sum(p.suffix.lower() in extensions for p in entries) == 1)
    entries, single = folders[path.parent]
    fields = {}
    try:
        _, title, digest, _ = names._nfo(path, entries, single, fields=fields)
    except names.CheckError:
        flags.add('badNfo')
        return
    if not digest:
        flags.add('nfo')
    if not title.strip() and not known:
        flags.add('original')
    if not fields.get('tags'):
        flags.add('tags')


def audit(works, config, db, roots, mappings):
    """A bounded user-requested pass. Never take filesystem paths from a client."""
    from core import mobile_name_check as names, mobile_subtitles
    results, folders = {}, {}
    verified = names.confirmations(db)
    _, lookup = local_titles(db)
    for work in works:
        flags = set()
        representative = work.lead.members[0]
        cached = cached_original(representative, lookup)
        if not representative.cover_path:
            flags.add('cover')
        else:
            try:
                path = Path(uri_to_local_fs_path(representative.cover_path, mappings))
                if any(path.is_relative_to(root) for root in roots) and not names._in_scope(path, roots):
                    flags.add('cover')
            except (ValueError, OSError, RuntimeError):
                flags.add('cover')
        external = []
        for group in (work.lead, *work.others):
            rows = mobile_works.playable(group)
            valid = []
            for row in rows:
                try:
                    video = _local_file(row, roots, mappings)
                except (ValueError, OSError, RuntimeError):
                    flags.add('unreadable')
                    if group is work.lead:
                        external.append(None)
                    continue
                valid.append(row)
                if group is work.lead:
                    try:
                        external.append(bool(mobile_subtitles.list_sidecars(video)))
                    except OSError:
                        external.append(None)
                    try:
                        _sidecars(video, config, flags, folders, (row.original_title or cached).strip())
                    except (ValueError, OSError, RuntimeError):
                        flags.add('badNfo')
            if valid:
                try:
                    preview = names.preview(valid, config, verified=verified, cached_title=lookup)
                    for item in preview['records'].values():
                        if item['status'] == 'ready' or item['reason'] in ('number', 'collision'):
                            flags.add('name')
                        elif item['status'] == 'blocked' and item['reason'] in ('shared', 'busy'):
                            flags.add('reviewName')
                except (ValueError, OSError, RuntimeError, names.CheckError):
                    flags.add('reviewName')
        has_external = True if any(external) else None if None in external else False
        results[str(mobile_works.selection_id(work))] = dict(
            issues=sorted(flags), external=has_external, auditKey=audit_key(work, cached))
    return results

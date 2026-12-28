"""Explicit, preview-bound NFO repairs. No network access or media renaming."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from contextlib import closing
from pathlib import Path
from xml.parsers import expat
from xml.sax.saxutils import escape

from core import android_storage
from core.atomic_write import atomic_write
from core.database import connection
from core.mobile_name_check import CheckError, _digest, _in_scope, _MAX_NFO, _number, _title
from core.nfo_locator import checked_nfo
from core.scrapers.utils import normalize_number_impl


def _read(path):
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True) != path:
        raise CheckError('changed')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_NFO + 1)
    if len(raw) > _MAX_NFO or b'<!DOCTYPE' in raw.upper() or b'\0' in raw:
        raise CheckError('nfo')
    return raw


def _fill(raw, number, title):
    """Splice only the empty top-level tag, preserving all unrelated bytes."""
    raw.decode('utf-8-sig')
    if re.search(br'<\?xml[^>]*encoding\s*=\s*["\'](?!utf-8["\'])', raw, re.I):
        raise CheckError('nfo')
    root = ET.fromstring(raw)
    if root.tag != 'movie' or len(root.findall('originaltitle')) > 1:
        raise CheckError('nfo')
    for node in root:
        if node.tag.lower().replace('_', '') == 'originaltitle' and node.tag != 'originaltitle':
            raise CheckError('nfo')
    for name in ('num', 'id'):
        for node in root.findall(name):
            code = (node.text or '').strip()
            if code and normalize_number_impl(code) != number:
                raise CheckError('number')
    old = root.find('originaltitle')
    if old is not None and (old.text or '').strip():
        if _title(old.text, number) != title or len(old):
            raise CheckError('changed')
        return raw  # Only used when copying an identified differently named file.

    # Use the parser's byte offsets so comments, CDATA, nested elements and
    # processing instructions cannot accidentally become the edit target.
    parser = expat.ParserCreate()
    depth = 0
    start = end = -1

    def opened(name, attrs):
        nonlocal depth, start
        if depth == 1 and name == 'originaltitle':
            start = parser.CurrentByteIndex
        depth += 1

    def closed(name):
        nonlocal depth, end
        depth -= 1
        if depth == 0:
            end = parser.CurrentByteIndex

    parser.StartElementHandler = opened
    parser.EndElementHandler = closed
    parser.Parse(raw, True)
    tag = b'<originaltitle>' + escape(title).encode() + b'</originaltitle>'
    if start >= 0:
        match = re.compile(br'<originaltitle\s*(?:/>|>\s*</originaltitle\s*>)').match(raw, start)
        if not match:
            raise CheckError('nfo')
        result = raw[:start] + tag + raw[match.end():]
    elif end >= 0 and raw[end:].startswith(b'</movie'):
        newline = b'\r\n' if b'\r\n' in raw else b'\n'
        result = raw[:end] + b'  ' + tag + newline + raw[end:]
    else:
        raise CheckError('nfo')
    if ET.fromstring(result).findtext('originaltitle') != title:
        raise CheckError('nfo')
    return result


def _new(video, number, title):
    # Reuse only the library record. Never request artwork or infer an
    # original from the display name, which may already be translated.
    root = ET.Element('movie')
    for key, value in (
        ('num', number), ('title', video.title or title), ('originaltitle', title),
        ('studio', video.maker), ('label', video.label), ('director', video.director),
        ('premiered', video.release_date), ('runtime', video.duration),
    ):
        if value:
            ET.SubElement(root, key).text = str(value)
    if video.series:
        ET.SubElement(ET.SubElement(root, 'set'), 'name').text = video.series
    for name in video.actresses or []:
        ET.SubElement(ET.SubElement(root, 'actor'), 'name').text = name
    for key, items in (('tag', video.tags), ('genre', video.tags), ('user_tag', video.user_tags)):
        for value in items or []:
            ET.SubElement(root, key).text = value
    ET.indent(root, space='  ')
    result = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    ET.fromstring(result)
    return result


def _payload(source, video, number, title):
    if source is None:
        data = _new(video, number, title)
    else:
        data = _fill(_read(source), number, title)
    if len(data) > _MAX_NFO:
        raise CheckError('nfo')
    return data


def candidate(video, media, detail, info, title, origin, entries, root_file):
    """Return an internal operation, never a writable path supplied by the UI."""
    number = info['number']
    if not title or (video.original_title and _title(video.original_title, number) != title):
        return None
    source = Path(detail[3]) if detail[3] else None
    exact = source and source.stem.casefold() == media.stem.casefold()
    if exact and detail[1].strip():
        return None
    if not exact:
        # A flat library may hold unrelated NFOs. A dedicated folder must
        # have a single, positively identified sidecar or none at all.
        others = [p for p in entries if p.suffix.lower() == '.nfo' and p != source]
        if others and not root_file:
            return None
        if source and (_number(source.stem) not in ('', number) or
                       (source.name.casefold() != 'movie.nfo' and not detail[0].strip())):
            return None
    try:
        target = checked_nfo(source if exact else media.with_suffix('.nfo'), media.parent)
        if len(target.name.encode()) > 255 or (not exact and os.path.lexists(target)):
            return None
        if source and source.is_symlink():
            return None
        body = _payload(source, video, number, title)
        st = media.stat()
        identity = [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]
        key = _digest(['originaltitle', video.path])[:32]
        public = dict(
            key=key, number=number, target=target.name, title=title, source=origin,
            provider=info.get('provider', ''), cached=bool(info.get('cached')),
            kind='fill' if exact else 'copy' if source else 'create',
            previous=source.name if source and not exact else '',
        )
        return dict(
            public=public, group=info['key'], uri=video.path, media=media, target=target,
            source=source, before=detail[2], after=hashlib.sha256(body).hexdigest(),
            identity=identity, db=[video.id, video.number, video.title, video.original_title],
        )
    except (OSError, ValueError, TypeError, ET.ParseError, expat.ExpatError, CheckError):
        return None


def _publish(path, body, expected):
    """Check the destination again after writing the temporary file."""
    with atomic_write(path, mode='wb', suffix='.nfo.tmp', fsync=True, mobile_fallback=True) as out:
        out.write(body)
        if expected is None:
            if os.path.lexists(path):
                raise CheckError('changed')
        elif _read(path) != expected:
            raise CheckError('changed')
        checked_nfo(path, path.parent)


def _undo(path, checksum, backup):
    content = _read(path)
    if hashlib.sha256(content).hexdigest() != checksum:
        raise CheckError('rollback_failed')
    if backup:
        _publish(path, backup.read_bytes(), content)
    else:
        try:
            path.unlink()
        except OSError as exc:
            if not android_storage.is_access_error(exc):
                raise
            android_storage.delete(str(path))


def execute(db, snapshot, current, videos, selection):
    """Revalidate the entire selection, then publish it under the NFO write lock."""
    if not selection or len(selection) != len(set(selection)) or len(selection) > 500:
        raise CheckError('selection')
    if snapshot['scope'] != current['scope'] or snapshot['mappings'] != current['mappings']:
        raise CheckError('changed')
    by_path = {v.path: v for v in videos}
    operations = []
    targets = set()
    for key in selection:
        prior = snapshot['repairs'].get(key)
        if prior is None:
            raise CheckError('selection')
        if current['repairs'].get(key) != prior or prior['target'] in targets:
            raise CheckError('changed')
        operations.append(prior)
        targets.add(prior['target'])

    written = []
    with tempfile.TemporaryDirectory(prefix='.nfo-rollback-', dir=db.parent) as backup_dir:
        try:
            with closing(connection.get_connection(db)) as conn, conn:
                conn.execute('BEGIN IMMEDIATE')
                for op in operations:
                    video = by_path[op['uri']]
                    media, path, source = op['media'], op['target'], op['source']
                    if not _in_scope(media, current['scope'][0]) or media.parent != path.parent:
                        raise CheckError('changed')
                    st = media.stat()
                    if [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns] != op['identity']:
                        raise CheckError('changed')
                    previous = _read(source) if source else None
                    if previous is not None and hashlib.sha256(previous).hexdigest() != op['before']:
                        raise CheckError('changed')
                    data = op['public']
                    body = _payload(source, video, data['number'], data['title'])
                    if hashlib.sha256(body).hexdigest() != op['after']:
                        raise CheckError('changed')
                    backup = None
                    if source == path:
                        backup = Path(backup_dir) / data['key']
                        backup.write_bytes(previous)
                    _publish(path, body, previous if backup else None)
                    written.append((path, op['after'], backup))
                    if _read(path) != body:
                        raise CheckError('nfo')
                    result = conn.execute(
                        'UPDATE videos SET original_title = ?, nfo_mtime = ?, updated_at = CURRENT_TIMESTAMP '
                        'WHERE path = ? AND id = ? AND number IS ? AND title IS ? AND original_title IS ?',
                        (video.original_title or data['title'], path.stat().st_mtime, video.path, *op['db']),
                    )
                    if result.rowcount != 1:
                        raise CheckError('changed')
        except Exception as error:
            failed = False
            for path, checksum, backup in reversed(written):
                try:
                    _undo(path, checksum, backup)
                except Exception:
                    failed = True
            if failed:
                raise CheckError('rollback_failed') from error
            if isinstance(error, CheckError):
                raise
            raise CheckError('nfo_write_failed') from error
    return len(written)

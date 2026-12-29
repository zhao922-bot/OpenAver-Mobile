"""Local presentation filter. Never project hidden lists back to storage."""
import json
import unicodedata
from contextlib import closing
from pathlib import Path

from core.database import get_connection, init_db
from core.database.version_tracker import bump_showcase_revision

_KEY = 'mobile.hidden_tags'


def tag_key(value):
    return unicodedata.normalize('NFKC', value).strip().casefold()


def _entries(conn):
    row = conn.execute('SELECT value FROM app_meta WHERE key=?', (_KEY,)).fetchone()
    return json.loads(row[0]) if row else []


def _expand(conn, entries):
    result = {tag_key(t) for t in entries}
    if result:
        groups = []
        for name, aliases in conn.execute('SELECT primary_name,aliases FROM tag_aliases'):
            try:
                group = {tag_key(v) for v in [name, *json.loads(aliases)] if isinstance(v, str)}
            except (TypeError, ValueError):
                continue
            groups.append(group)
        # Unicode folding can connect two distinct alias groups.
        while groups:
            kept = [g for g in groups if g.isdisjoint(result)]
            if len(kept) == len(groups):
                break
            for g in groups:
                if not g.isdisjoint(result):
                    result.update(g)
            groups = kept
    return result


def hidden_tags(db_path):
    if not db_path or not Path(db_path).is_file():
        return frozenset()
    with closing(get_connection(db_path)) as conn:
        return _expand(conn, _entries(conn))


def visible(values, hidden):
    if not hidden:
        return values
    return [v for v in values if not isinstance(v, str) or tag_key(v) not in hidden]


def tag_preferences(db_path, add=(), remove=()):
    if (len(add) + len(remove) > 500 or
            any(not t.strip() or len(t.strip()) > 120 or any(c in t for c in '\r\n\x00')
                for t in (*add, *remove))):
        raise ValueError('invalid_tag')
    init_db(db_path)
    with closing(get_connection(db_path)) as conn, conn:
        if add or remove:
            conn.execute('BEGIN IMMEDIATE')
        before = _entries(conn)
        entries = {tag_key(t): t for t in before}
        for t in add:
            entries.setdefault(tag_key(t), t.strip())
        for t in remove:
            entries.pop(tag_key(t), None)
        after = list(entries.values())
        if before != after:
            conn.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)',
                         (_KEY, json.dumps(after, ensure_ascii=False)))
        effective = sorted(_expand(conn, after))
    if before != after:
        from core.similar import canonicalize
        from core.similar.ranker_cache import SimilarRankerCache
        bump_showcase_revision()
        canonicalize._invalidate_cache()
        SimilarRankerCache.invalidate()
    return dict(success=True, entries=after, effective=effective)

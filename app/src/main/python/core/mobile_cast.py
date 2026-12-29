"""Display names for the mobile library and reversible, local edition corrections."""
from contextlib import closing
import json
import logging
from typing import Optional

from pydantic import BaseModel, StrictStr

from core.cast_source import stored_source
from core.database import connection
from core import mobile_actor_cards as cards


class CastEdit(BaseModel):
    path: StrictStr
    revision: StrictStr
    names: Optional[list[StrictStr]] = None
    restore: bool = False


def display(names, mapping):
    """Keep original billing order. A person credited twice appears once."""
    return list(dict.fromkeys(mapping.get(n, n) for n in names if n))


def _snapshot(conn, paths, mapping):
    marks = ','.join('?' for _ in paths)
    data = conn.execute(
        'SELECT id,path,number,actresses,cast_original,cast_source FROM videos '
        f'WHERE path IN ({marks})', paths).fetchall()
    by_path = {r[1]: r for r in data}
    if len(data) != len(paths):
        raise cards.CardError('stale', status=409)
    rows = [tuple(by_path[path]) for path in paths]
    names = json.loads(rows[0][3] or '[]')
    shown = display(names, mapping)
    origins = {'manual' if row[4] is not None else stored_source(row[5]) for row in rows}
    origin = next(iter(origins)) if len(origins) == 1 else 'mixed'
    # Preserve the actual per-part evidence, including empty original credits.
    before = [dict(source=stored_source(row[5]), names=json.loads(row[4] or '[]'))
              for row in rows if row[4] is not None]
    return dict(success=True, names=names, display=shown, source=origin, before=before,
                primary=[mapping.get(n, n) for n in names],
                custom=any(r[4] is not None for r in rows), parts=len(rows),
                revision=cards._revision([rows, shown]))


def _validate(names):
    if names is None or len(names) > 120:
        raise cards.CardError('invalid', 'names')
    cleaned = list(dict.fromkeys(cards._name(n) for n in names))
    if any(any(ch in n for ch in ',，、') for n in cleaned):
        raise cards.CardError('invalid', 'names')
    return cleaned


def cast(db_path, paths, change=None):
    """Only update the edition resolved by the server. Preserve each part's original names."""
    with closing(connection.get_connection(db_path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE' if change else 'BEGIN')
        mapping = cards.primary_names(conn)
        snapshot = _snapshot(conn, paths, mapping)
        if change is None:
            return snapshot
        cards._check(snapshot['revision'], change.revision)
        if change.restore:
            if change.names is not None or not snapshot['custom']:
                raise cards.CardError('invalid', 'restore')
            conn.executemany(
                'UPDATE videos SET actresses=cast_original,cast_original=NULL,updated_at=CURRENT_TIMESTAMP '
                'WHERE path=? AND cast_original IS NOT NULL', [(path,) for path in paths])
        else:
            names = cards._encode(_validate(change.names))
            conn.executemany(
                "UPDATE videos SET cast_original=COALESCE(cast_original,actresses,'[]'),"
                "actresses=?,updated_at=CURRENT_TIMESTAMP WHERE path=?",
                [(names, path) for path in paths])
        result = _snapshot(conn, paths, mapping)
        conn.commit()
    try:
        from core.similar.ranker_cache import SimilarRankerCache
        SimilarRankerCache.invalidate()
    except Exception:
        logging.getLogger(__name__).exception("Failed to invalidate similarity cache")
    return result

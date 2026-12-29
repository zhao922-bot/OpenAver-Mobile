"""Mobile actor cards: user changes, locked fields and reversible identity merges.

An actress row denotes a favorite. Extra data for unstarred people is kept
separately so edits cannot accidentally add favorites. Media files and actor
images are never rewritten or removed by these operations.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import date
from types import SimpleNamespace
from urllib.parse import urlsplit

from core.database import connection
from core.database.video import FAVORITE_TIERS, strongest_rating
from core.multipart_group import group_rows
from core.path_utils import uri_to_fs_path
from core.mobile_works import work_identity

FIELDS = ('name_en', 'nickname', 'birth', 'height', 'cup', 'bust', 'waist', 'hip',
          'hometown', 'hobby', 'agency', 'debut_work', 'blog_url', 'official_url')
_MEASURES = {'height': (100, 220), 'bust': (50, 150), 'waist': (40, 120), 'hip': (50, 150)}
_CARD = 'person.card:'
_UNDO = 'person.undo:'
_PROFILE = 'person.profile:'


class CardError(ValueError):
    def __init__(self, code, field='', status=400):
        self.code, self.field, self.status = code, field, status
        super().__init__(code)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _revision(value):
    return hashlib.sha256(_encode(value).encode()).hexdigest()


def _check(actual, expected):
    if actual != expected:
        raise CardError('stale', status=409)


def _name(value):
    value = value.strip()
    if not value or len(value) > 180 or re.search(r'[\x00-\x1f/\\]', value) or value in ('.', '..'):
        raise CardError('invalid', 'name')
    return value


def _field(key, value):
    if key not in FIELDS or not isinstance(value, str) or len(value) > 500 or '\x00' in value:
        raise CardError('invalid', key)
    value = value.strip()
    if not value:
        return None
    try:
        if key in _MEASURES:
            number = value.lower().removesuffix('cm').strip()
            low, high = _MEASURES[key]
            if not re.fullmatch(r'\d{1,3}', number) or not low <= int(number) <= high:
                raise ValueError
            return f'{int(number)}cm' if key == 'height' else int(number)
        if key == 'cup':
            value = value.upper()
            if not re.fullmatch('[A-Z]', value):
                raise ValueError
        if key == 'birth' and (date.fromisoformat(value).isoformat() != value
                               or date.fromisoformat(value) > date.today()):
            raise ValueError
        if key.endswith('_url'):
            url = urlsplit(value)
            if url.scheme not in ('https', 'http') or not url.hostname or url.username:
                raise ValueError
    except ValueError:
        raise CardError('invalid', key) from None
    return value


def _meta(conn, key):
    row = conn.execute('SELECT value FROM app_meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def _write_meta(conn, key, doc):
    if doc:
        conn.execute('INSERT OR REPLACE INTO app_meta(key,value) VALUES (?,?)', (key, _encode(doc)))
    else:
        conn.execute('DELETE FROM app_meta WHERE key=?', (key,))


def local_values(conn, name, *, creating=False):
    """Applied by both legacy profile writers inside their write transaction."""
    meta = _meta(conn, _CARD + name)
    fields = meta.get('values', {})
    keys = fields.keys() if creating else meta.get('locked', [])
    return {k: fields.get(k) for k in keys if k in FIELDS}


def extras(name):
    db = connection.get_db_path()
    if not db.is_file():
        return {}
    with closing(connection.get_connection(db)) as conn:
        return _meta(conn, _CARD + name)


@contextmanager
def _session(write=False):
    db = connection.get_db_path()
    connection.init_db(db)
    with closing(connection.get_connection(db)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield conn


def _group(conn, name):
    row = conn.execute(
        'SELECT * FROM actress_aliases WHERE primary_name=? OR EXISTS '
        '(SELECT 1 FROM json_each(actress_aliases.aliases) WHERE value=?) '
        'ORDER BY (primary_name=?) DESC LIMIT 1', (name, name, name)).fetchone()
    return dict(row) if row else None


def _names(group):
    return [group['primary_name'], *json.loads(group['aliases'])] if group else []


def _state(conn, name):
    row = conn.execute('SELECT * FROM actresses WHERE name=?', (name,)).fetchone()
    return dict(name=name, favorite=dict(row) if row else None, group=_group(conn, name),
                local=_meta(conn, _CARD + name))


def _known(conn, state):
    """A visible library identity or a previously managed card, never an arbitrary name."""
    if state['favorite'] or state['local'].get('managed'):
        return True
    names = _names(state['group']) or [state['name']]
    marks = ','.join('?' for _ in names)
    return bool(conn.execute(
        'SELECT 1 FROM videos v, json_each(v.actresses) j '
        f'WHERE j.value IN ({marks}) LIMIT 1', names).fetchone())


def known(name):
    try:
        name = _name(name)
    except CardError:
        return False
    with _session() as conn:
        return _known(conn, _state(conn, name))


def cached_profile(name):
    with _session() as conn:
        return _meta(conn, _PROFILE + name)


def list_profiles():
    """Only the portrait is needed for the wall. No per-person DB connections."""
    with _session() as conn:
        return {key[len(_PROFILE):]: url for key, url in conn.execute(
            "SELECT key,json_extract(value,'$.photo_url') FROM app_meta WHERE key GLOB ?",
            (_PROFILE + '*',)) if url}


def profile_due(profile):
    # A lone image or a transient failure must not suppress text for a week.
    if not profile:
        return True
    ttl = 600 if profile.get('no_text') or not profile.get('text') else 7 * 86400
    return not 0 <= time.time() - profile.get('saved_at', 0) < ttl


def cache_profile(name, profile):
    """Store remote suggestions separately from edits, aliases and favorite rows."""
    with _session(True) as conn:
        state = _state(conn, _name(name))
        if state['favorite'] or not _known(conn, state):
            return
        prev = _meta(conn, _PROFILE + name)
        merged = {**prev, **profile, 'saved_at': int(time.time())}
        merged['text'] = {**prev.get('text', {}), **profile.get('text', {})}
        merged['no_text'] = not bool(profile.get('text'))
        _write_meta(conn, _PROFILE + name, merged)


def update_library_photo(name, **changes):
    """Photo mutators for library-only people. Never create an actress row."""
    if changes.keys() - {'photo_source', 'auto_focal', 'crop_mode'}:
        return False
    with _session(True) as conn:
        state = _state(conn, _name(name))
        if state['favorite'] or not _known(conn, state):
            return False
        local = state['local']
        if 'photo_source' in changes:
            local['photo'] = name
        _write_meta(conn, _CARD + name, {**local, **changes, 'managed': True})
        return True


def unfavorite(name):
    """Atomically demote a favorite to a cached library profile, retaining its photo."""
    with _session(True) as conn:
        state = _state(conn, _name(name))
        row, local = state['favorite'], state['local']
        if not row:
            return False
        local.pop('grade', None)
        local.update(managed=True, photo_source=row['photo_source'],
                     crop_mode=row['crop_mode'], auto_focal=row['auto_focal'])
        local.setdefault('photo', name)
        _write_meta(conn, _CARD + name, local)
        profile = _meta(conn, _PROFILE + name)
        fields = {k: row[k] for k in FIELDS if row.get(k) not in (None, '')}
        for key in ('tags', 'aliases'):
            if row.get(key):
                fields[key] = json.loads(row[key])
        profile.update(text=fields, no_text=False, primary_text_source=row.get('primary_text_source'),
                       saved_at=int(time.time()) if any(k in fields for k in FIELDS) else 0)
        _write_meta(conn, _PROFILE + name, profile)
        _store(conn, name, None)
        return True


def _aliases(state):
    name = state['name']
    group = state['group']
    members = _names(group)
    if not group and not state['local'].get('managed'):
        members = json.loads((state['favorite'] or {}).get('aliases') or '[]')
    return list(dict.fromkeys(n for n in members if isinstance(n, str) and n and n != name))


def _card(conn, state):
    local, favorite = state['local'], state['favorite']
    values = favorite or {**_meta(conn, _PROFILE + state['name']).get('text', {}),
                          **local.get('values', {})}
    return dict(name=state['name'], fields={k: values.get(k) for k in FIELDS},
                favorite=bool(favorite), locked=local.get('locked', []),
                aliases=_aliases(state), revision=_revision(state))


def info(name):
    with _session() as conn:
        state = _state(conn, _name(name))
        undo = _meta(conn, _UNDO + state['name'])
        return dict(success=True, **_card(conn, state), undo=undo.get('other', ''),
                    undo_blocked=bool(undo and undo['after'] != _revision(state)))


def _check_names(conn, names, allowed):
    for n in names:
        group = _group(conn, n)
        if group and group['primary_name'] not in allowed:
            raise CardError('alias_conflict', n, 409)
        if n not in allowed and (conn.execute('SELECT 1 FROM actresses WHERE name=?', (n,)).fetchone()
                                 or _meta(conn, _CARD + n)):
            raise CardError('alias_conflict', n, 409)


def _set_group(conn, primary, aliases, old):
    for g in old:
        if g:
            conn.execute('DELETE FROM actress_aliases WHERE primary_name=?', (g['primary_name'],))
    if aliases:
        conn.execute('INSERT INTO actress_aliases(primary_name,aliases,source) VALUES (?,?,?)',
                     (primary, _encode(aliases), 'manual'))


def _store(conn, name, row):
    # Rows are complete SQLite records, never dictionaries supplied by the caller.
    conn.execute('DELETE FROM actresses WHERE name=?', (name,))
    if row:
        cols = [r[1] for r in conn.execute('PRAGMA table_info(actresses)') if r[1] in row]
        conn.execute('INSERT INTO actresses (' + ','.join(cols) + ') VALUES ('
                     + ','.join('?' for _ in cols) + ')', [row[c] for c in cols])


def _save_card(conn, state, name, aliases, fields, locks, old_groups):
    local, favorite = state['local'], state['favorite']
    local['locked'] = sorted(locks)
    local['managed'] = True
    changes = local.setdefault('values', {})
    changes.update(fields)
    if favorite:
        favorite.update(fields)
        favorite.update(name=name, aliases=_encode(aliases))
        for k in locks:
            changes[k] = favorite.get(k)
        _store(conn, name, favorite)
    _set_group(conn, name, aliases, old_groups)
    _write_meta(conn, _CARD + name, local)


def edit(req):
    name, primary = _name(req.name), _name(req.primary if req.primary is not None else req.name)
    fields = {k: _field(k, v) for k, v in req.fields.items()}
    with _session(True) as conn:
        state = _state(conn, name)
        _check(_revision(state), req.revision)
        locks = set(req.locked if req.locked is not None else state['local'].get('locked', []))
        if locks.difference(FIELDS):
            raise CardError('invalid', 'locked')
        if not state['favorite']:
            # Locking an unchanged suggestion must pin its displayed value.
            suggestions = _meta(conn, _PROFILE + name).get('text', {})
            manual = state['local'].get('values', {})
            for key in locks:
                if key not in manual:
                    fields.setdefault(key, suggestions.get(key))
        aliases = _aliases(state) if req.aliases is None else [_name(n) for n in req.aliases]
        aliases = list(dict.fromkeys(n for n in [*aliases, name] if n != primary))
        if len(aliases) > 120:
            raise CardError('invalid', 'aliases')
        old = state['group']
        allowed = {name, *_names(old)}
        _check_names(conn, [primary, *aliases], allowed)
        if primary != name:
            if (conn.execute('SELECT 1 FROM actresses WHERE name=?', (primary,)).fetchone()
                    or _meta(conn, _CARD + primary) or
                    (primary not in allowed and conn.execute(
                        'SELECT 1 FROM videos, json_each(videos.actresses) j WHERE j.value=? LIMIT 1',
                        (primary,)).fetchone())):
                raise CardError('alias_conflict', primary, 409)
            if state['favorite']:
                state['local'].setdefault('photo', name)
                _store(conn, name, None)
            _write_meta(conn, _CARD + name, None)
            cached = _meta(conn, _PROFILE + name)
            if cached:
                _write_meta(conn, _PROFILE + primary, cached)
                _write_meta(conn, _PROFILE + name, None)
        _save_card(conn, state, primary, aliases, fields, locks, [old])
    return info(primary)


def _works(conn, names):
    markers = ','.join('?' for _ in names)
    rows = conn.execute('SELECT DISTINCT v.path, v.number FROM videos v, json_each(v.actresses) j '
                        f'WHERE j.value IN ({markers})', tuple(names))
    videos = [SimpleNamespace(path=r[0], number=r[1]) for r in rows]
    groups = group_rows(videos, lambda v: uri_to_fs_path(v.path))
    return {work_identity(g) for g in groups}


def list_extras():
    """Read overrides in one query, even for a large wall of actors."""
    with _session() as conn:
        return {key[len(_CARD):]: json.loads(value)
                for key, value in conn.execute("SELECT key,value FROM app_meta WHERE key GLOB ?", (_CARD + '*',))}


def clear_grade(conn, name):
    # Unstarring a person should not erase their manual profile or locks.
    key = _CARD + name
    local = _meta(conn, key)
    if 'grade' in local:
        del local['grade']
        _write_meta(conn, key, local)


def grade(name, tier):
    name = _name(name)
    value = FAVORITE_TIERS.get(tier)
    if not value:
        raise CardError('invalid', 'tier')
    with _session(True) as conn:
        state = _state(conn, name)
        if not state['favorite']:
            raise CardError('missing', status=404)
        _write_meta(conn, _CARD + name, {**state['local'], 'grade': value})
    return dict(success=True, grade=value)


def choices():
    with _session() as conn:
        names = {row[0] for row in conn.execute('SELECT name FROM actresses')}
        mapping = {}
        for group in conn.execute('SELECT primary_name,aliases FROM actress_aliases'):
            members = _names(group)
            shown = next((n for n in members if n in names), members[0])
            for n in members:
                mapping[n] = shown
        for (n,) in conn.execute('SELECT DISTINCT j.value FROM videos v, json_each(v.actresses) j '
                                 "WHERE j.type='text' AND j.value != ''"):
            names.add(mapping.get(n, n))
        return dict(success=True, names=sorted(names))


def _preview(conn, name, other):
    if name == other:
        raise CardError('same', status=409)
    sides = [_state(conn, n) for n in (name, other)]
    cards, works = [], []
    for side in sides:
        c = _card(conn, side)
        rows = _works(conn, [side['name'], *c['aliases']])
        if not rows and not side['favorite'] and not side['local']:
            raise CardError('missing', status=404)
        cards.append(dict(c, count=len(rows)))
        works.append(rows)
    # The preview binds both identities and their affected works. Swapping
    # which card wins does not invalidate an otherwise unchanged comparison.
    revision = _revision({s['name']: [s, sorted(w)] for s, w in zip(sides, works)})
    return sides, dict(success=True, keep=cards[0], other=cards[1],
                       affected=len(works[0] | works[1]), revision=revision)


def preview(name, other):
    with _session() as conn:
        return _preview(conn, _name(name), _name(other))[1]


def merge(req):
    name, other = _name(req.name), _name(req.other)
    with _session(True) as conn:
        (keep, drop), check = _preview(conn, name, other)
        _check(check['revision'], req.revision)
        before = _encode([keep, drop])
        a, b = check['keep'], check['other']
        aliases = list(dict.fromkeys(n for n in [*a['aliases'], other, *b['aliases']] if n != name))
        groups = [keep['group'], drop['group']]
        owners = {name, other, *[g['primary_name'] for g in groups if g]}
        _check_names(conn, aliases, owners)
        fields, locks = {}, set(a['locked'])
        for key in FIELDS:
            value = a['fields'][key]
            if not value and key not in locks:
                value = b['fields'][key]
                if key in b['locked']:
                    locks.add(key)
            if value is not None or key in locks or keep['favorite'] or drop['favorite']:
                fields[key] = value
        if keep['favorite'] or drop['favorite']:
            keep['local']['grade'] = strongest_rating(
                side['local'].get('grade', 1) for side in (keep, drop) if side['favorite'])
        if drop['favorite'] and (not keep['favorite'] or not keep['favorite']['photo_source']):
            keep['local'].setdefault('photo', drop['local'].get('photo', other))
        if not keep['favorite']:
            keep['favorite'] = drop['favorite']
        _store(conn, other, None)
        _write_meta(conn, _CARD + other, None)
        _save_card(conn, keep, name, aliases, fields, locks, groups)
        _write_meta(conn, _UNDO + name, dict(other=other, before=json.loads(before),
                                              after=_revision(_state(conn, name))))
    return info(name)


def undo(req):
    name = _name(req.name)
    with _session(True) as conn:
        saved = _meta(conn, _UNDO + name)
        if not saved:
            raise CardError('missing', status=404)
        state = _state(conn, name)
        _check(_revision(state), req.revision)
        _check(saved['after'], req.revision)
        keep, drop = saved['before']
        other = _state(conn, drop['name'])
        if other['favorite'] or other['local']:
            raise CardError('stale', status=409)
        conn.execute('DELETE FROM actress_aliases WHERE primary_name=?', (name,))
        for original in (keep, drop):
            n = original['name']
            _store(conn, n, original['favorite'])
            _write_meta(conn, _CARD + n, original['local'])
            g = original['group']
            if g:
                conn.execute('INSERT OR REPLACE INTO actress_aliases'
                             '(primary_name,aliases,source,created_at,updated_at) VALUES (?,?,?,?,?)',
                             (g['primary_name'], g['aliases'], g['source'], g['created_at'], g['updated_at']))
        _write_meta(conn, _UNDO + name, None)
    return info(name)

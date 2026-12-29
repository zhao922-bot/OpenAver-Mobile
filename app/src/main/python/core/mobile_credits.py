"""Fill only missing production credits from the selected synopsis card."""
from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from xml.etree import ElementTree as ET

from core import mobile_title_review
from core.cast_source import credit_source
from core.database import get_connection
from core.logger import get_logger
from core.nfo_read import nfo_actor_names, nfo_first_text, nfo_series_name, nfo_text
from core.nfo_updater import add_actor, set_element_text, parse_nfo
from core.plot_backfill import clean_summary_text
from core.scraper import normalize_number
from core.title_writeback import strip_illegal_xml_chars
from core.user_tags_write import hold_nfo_write

logger = get_logger(__name__)
_FIELDS = ('actresses', 'maker', 'director', 'series', 'label', 'release_date', 'duration')
_XML_TAG = {'maker': 'studio', 'release_date': 'premiered', 'duration': 'runtime'}
_PREFIX = 'credits.v1.'
_TTL = 24 * 3600


class MissingPlot(Exception):
    """A card supplied usable credits but no synopsis."""


class RecentChecks:
    """Remember only successful, incomplete responses for one day, never errors.

    One load and a batched write per job. A change to the source, number, or
    missing fields invalidates a receipt. Explicit detail requests ignore it.
    """
    def __init__(self, db_path):
        self.db_path = db_path
        self.recent = set()
        self.saved = {}
        try:
            with closing(get_connection(db_path)) as conn:
                self.recent = {r[0] for r in conn.execute(
                    'SELECT key FROM app_meta WHERE key GLOB ? AND CAST(value AS INTEGER) BETWEEN ? AND ?',
                    (_PREFIX + '*', int(time.time()) - _TTL, int(time.time())))}
        except sqlite3.Error:
            logger.warning('Credit check history unavailable')

    @staticmethod
    def key(row, movie, missing):
        evidence = (row.id, movie.number, movie.plot_source, sorted(missing))
        if 'title' in missing:
            evidence += (row.title, row.original_title)
        return _PREFIX + sha256(repr(evidence).encode()).hexdigest()

    def remember(self, row, movie, missing):
        if missing:
            self.saved[self.key(row, movie, missing)] = str(int(time.time()))

    def flush(self):
        if not self.saved:
            return
        try:
            with closing(get_connection(self.db_path)) as conn, conn:
                conn.execute('DELETE FROM app_meta WHERE key GLOB ? AND CAST(value AS INTEGER) < ?',
                             (_PREFIX + '*', int(time.time()) - _TTL))
                conn.executemany('INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)', self.saved.items())
            self.saved.clear()
        except sqlite3.Error:
            logger.warning('Could not save credit check history')


def _text(value):
    return strip_illegal_xml_chars(value).strip() if isinstance(value, str) else ''


def _incoming(card):
    actors = card.get('actors')
    names = list(dict.fromkeys(filter(None, map(_text, actors)))) if isinstance(actors, list) else []
    minutes = card.get('duration')
    return dict(actresses=names, maker=_text(card.get('maker')), director=_text(card.get('director')),
                series=_text(card.get('series')), label=_text(card.get('label')),
                release_date=_text(card.get('date')),
                duration=minutes if type(minutes) is int and 0 < minutes < 100000 else None)


def _local(root):
    if root is None:
        return {}
    return dict(actresses=nfo_actor_names(root), maker=nfo_first_text(root, ('maker', 'studio')),
                director=nfo_text(root, 'director'), series=nfo_series_name(root) or nfo_text(root, 'set'),
                label=nfo_text(root, 'label'), release_date=nfo_first_text(root, ('release', 'premiered', 'year')),
                duration=nfo_text(root, 'runtime'))


@dataclass
class _Plan:
    index: dict = field(default_factory=dict)
    sidecar: dict = field(default_factory=dict)
    missing: set = field(default_factory=set)
    needs_plot: bool = False
    requires_card: bool = False

    @property
    def changed(self):
        return (self.index.keys() | self.sidecar.keys()) - {'cast_source'}


def plan(movie, row, root, card=None, *, replace=False):
    """Never replace either of two conflicting populated values."""
    result = _Plan()
    local = _local(root)
    incoming = _incoming(card) if card else {}
    for key in _FIELDS:
        if key == 'actresses' and getattr(row, '_cast_edited', False):
            continue
        db, disk = getattr(row, key), local.get(key)
        if isinstance(db, str):
            db = db.strip()
        value = disk or db or incoming.get(key)
        if not value:
            result.missing.add(key)
            continue
        if not db:
            if key == 'duration':
                if not str(value).isascii() or not str(value).isdecimal() or len(str(value)) > 5 or int(value) <= 0:
                    continue  # Preserve nonstandard runtime strings in third-party NFOs.
                value = int(value)
            result.index[key] = value
            if key == 'actresses':
                result.index['cast_source'] = 'nfo' if disk else credit_source('scrape', movie.plot_source)
        # The normal NFO generator already copies a populated library field
        # when creating a file. Do not count it as newly retrieved metadata.
        if not disk and (root is not None or not db):
            result.sidecar[key] = value
    result.needs_plot = replace or root is None or not nfo_text(root, 'plot')
    review = not replace and card is None and mobile_title_review.needs_review(movie, row)
    if review and movie.checks and not movie.review_all_titles:
        review = movie.checks.key(row, movie, {'title'}) not in movie.checks.recent
    result.requires_card = result.needs_plot or review or bool(
        result.missing and (movie.checks is None or
                            movie.checks.key(row, movie, result.missing) not in movie.checks.recent))
    return result


def _merge(root, additions):
    for name, value in additions.items():
        if name == 'actresses':
            for actor in value:
                add_actor(root, actor)
        elif name == 'series':
            container = root.find('set')
            if container is None:
                container = ET.SubElement(root, 'set')
            set_element_text(container, 'name', value)
        else:
            set_element_text(root, _XML_TAG.get(name, name), str(value))


def _record_suggestions(movie, row, card, nfo, root, state, missing_plot):
    if not card:
        return
    try:
        mobile_title_review.offer(movie, row, card, nfo, root)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        # An unusable optional title must not report a committed synopsis as failed.
        logger.warning('Could not prepare title suggestion (%s)', type(exc).__name__)
        return
    if movie.checks and not missing_plot:
        movie.checks.remember(row, movie, state.missing)
        if row.path not in movie.title_candidates:
            movie.checks.remember(row, movie, {'title'})


def publish(movie, row, nfo, new_output, card, *, replace=False):
    """Commit NFO and index together, sharing existing storage and rollback handling."""
    from core.element_backfill import _FieldError, _NeedCard
    from core.element_rescrape import _publish

    if card is not None:
        number = _text(card.get('number'))
        if not number or normalize_number(number) != normalize_number(movie.number):
            raise _FieldError('plots.error_not_found')
    with hold_nfo_write():
        existing, root = movie._read_text(nfo)
        if root is not None:
            local_id = nfo_first_text(root, ('num', 'id'))
            if local_id and normalize_number(local_id) != normalize_number(movie.number):
                raise _FieldError('scanner.shared_detail_asset')
        state = plan(movie, row, root, card, replace=replace)
        if card is None and state.requires_card:
            raise _NeedCard
        plot = strip_illegal_xml_chars(clean_summary_text((card or {}).get('_summary'))) if state.needs_plot else ''
        missing_plot = state.needs_plot and not plot
        if not plot and not state.changed:
            _record_suggestions(movie, row, card, nfo, root, state, missing_plot)
            if missing_plot:
                raise _FieldError('plots.error_no_summary')
            if str(nfo) in movie.plot_targets:
                movie.plot_targets[str(nfo)].append(row.path)
            if str(nfo) in movie.updated_plot_nfos:
                movie.sync_mtime(row, nfo)
            return False

        with TemporaryDirectory() as tempdir:
            temp = Path(tempdir)
            files = {}
            if plot or state.sidecar:
                staged = temp / nfo.name
                if root is None:
                    movie.ensure_nfo(row, staged, asset_path=nfo)
                    _, root = parse_nfo(str(staged))
                    if root is None:
                        raise _FieldError('plots.error_nfo_write_failed')
                _merge(root, state.sidecar)
                if plot:
                    original = nfo_text(root, 'originalplot')
                    set_element_text(root, 'plot', plot, after_tag='premiered')
                    if replace or not original:
                        set_element_text(root, 'originalplot', plot, after_tag='plot')
                staged.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True))
                files[nfo] = staged
            if new_output and (nfo.parent.exists() or nfo.parent.is_symlink()):
                raise _FieldError('scanner.shared_detail_asset')

            def commit():
                mtime = (nfo if files else existing).stat().st_mtime
                movie.repo.replace_detail_element(row.path, 'plot', plot, mtime, new_output, details=state.index)

            _publish(files, temp, movie.cancel, commit)
        _record_suggestions(movie, row, card, nfo, root, state, missing_plot)
        if files:
            movie.updated_plot_nfos.add(str(nfo))
        if plot:
            movie.plot_changed = True
            if replace or not original or original == plot:
                movie.source_plot = plot
                movie.plot_targets[str(nfo)] = [row.path]
        elif str(nfo) in movie.plot_targets:
            movie.plot_targets[str(nfo)].append(row.path)
        movie.details_filled.update(state.changed)
        if missing_plot:
            raise MissingPlot
        return True

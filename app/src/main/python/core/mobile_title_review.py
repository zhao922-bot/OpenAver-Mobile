"""Short-lived, local suggestions. Only a user's checked fields can be written."""
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from time import monotonic
from unicodedata import normalize
from uuid import uuid4
from xml.etree import ElementTree as ET

from core.database import VideoRepository
from core.gallery_scanner import VideoScanner
from core.i18n import get_config_locale
from core.mobile_name_check import CheckError, _title, gallery_scope, remote_title
from core.multipart_group import VideoGroup
from core.nfo_locator import catalogue_from_root
from core.nfo_read import nfo_text
from core.nfo_title_format import build_display_title
from core.nfo_updater import parse_nfo, set_element_text
from core.path_utils import uri_to_local_fs_path
from core.plot_backfill import candidate_number
from core.scraper import normalize_number, source_display_name
from core.title_language import title_matches_target_language
from core.user_tags_write import hold_nfo_write

_LOCK = RLock()
_PENDING = OrderedDict()
_LATEST = {}
_LIFETIME = 4 * 3600
_LIMIT = 4096


@dataclass(frozen=True)
class _Offer:
    at: float
    index: tuple
    scope: tuple
    media: tuple
    nfo_path: Path
    disk_titles: tuple | None
    public: dict


def _remove(key):
    offer = _PENDING.pop(key)
    if _LATEST.get(offer.index) == key:
        del _LATEST[offer.index]


def clear():
    with _LOCK:
        _PENDING.clear()
        _LATEST.clear()


def _expire():
    cutoff = monotonic() - _LIFETIME
    while _PENDING and (len(_PENDING) > _LIMIT or next(iter(_PENDING.values())).at < cutoff):
        _remove(next(iter(_PENDING)))


def _identity(row):
    return row.id, row.path, row.number, row.title, row.original_title


def _index(movie, row):
    return movie.repo.db_path, _identity(row), movie.plot_source


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_ino, stat.st_mtime_ns


def _disk(root):
    if root is None:
        return None
    if root.tag != 'movie' or any(len(root.findall(t)) > 1 for t in ('title', 'originaltitle')):
        raise CheckError('changed')
    return (nfo_text(root, 'title'), nfo_text(root, 'originaltitle'),
            catalogue_from_root(root))


def _clip(value):
    return value.endswith(('…', '...')) or 177 <= len(value.encode('utf-8')) <= 180


def needs_review(movie, row):
    """Find r110's 180-byte cut, including titles stored without the catalogue prefix."""
    if movie.review_all_titles:
        return bool(movie.number)
    with _LOCK:
        _expire()
        key = _LATEST.get(_index(movie, row))
        if key:
            movie.title_candidates[row.path] = _PENDING[key].public
            return False
    number = normalize_number(movie.number or '')
    if not number:
        return False
    stem = Path(uri_to_local_fs_path(row.path, movie.mappings)).stem
    return any(_clip(value) or (_clip(stem) and _title(stem, number) == _title(value, number))
               for value in (row.title, row.original_title) if value)


def _comparison(value):
    # Ignore source-specific typography without changing what is eventually saved.
    return ''.join(c for c in normalize('NFKC', value).casefold() if c.isalnum())


def _extends(current, proposal):
    before = _comparison(current)
    after = _comparison(proposal)
    return bool(before and len(after) > len(before) and after.startswith(before))


def _suggest(raw, current, number):
    candidate = _title(raw, number)
    if not candidate or candidate.endswith(('…', '...')):
        return ''
    if _comparison(current).startswith(_comparison(candidate)):
        return ''
    return candidate


def _keep_display(movie, row, current, saved_original, original, proposed):
    """A matching original verifies the movie, even when its display name differs."""
    if not current or not proposed:
        return False
    same_original = original and _comparison(saved_original) == _comparison(original)
    if _extends(current, proposed) and (_clip(current) or not same_original):
        return False
    if same_original:
        return True
    # Older translations may have no original, or only a clipped one. In that
    # case repair the original separately, without reverting the localized title.
    locale = get_config_locale(movie.config)
    return bool(original and title_matches_target_language(current, locale, row.actresses)
                and not title_matches_target_language(original, locale, row.actresses))


def offer(movie, row, card, nfo, root):
    if not card:
        return
    movie.title_candidates.pop(row.path, None)
    number = normalize_number(movie.number)
    if not number or normalize_number(card.get('number') or '') != number:
        return
    index = _index(movie, row)
    with _LOCK:
        previous = _LATEST.get(index)
        if previous:
            _remove(previous)
    # An explicitly translated title may be offered for display only.
    titles = {key: value for key in ('original_title', 'originaltitle', 'title')
              if isinstance((value := card.get(key)), str) and not value.rstrip().endswith(('…', '...'))}
    original = remote_title(dict(titles, number=number), number)
    display = titles.get('title', '')
    old = (_title(row.title, number), _title(row.original_title, number))
    new_title = _suggest(display or original, old[0], number)
    new_original = _suggest(original, old[1], number)
    if _keep_display(movie, row, old[0], old[1], original, new_title):
        new_title = ''
    if not new_title and not new_original:
        return
    path = Path(uri_to_local_fs_path(row.path, movie.mappings))
    try:
        media = _stamp(path)
        disk = _disk(root)
    except (CheckError, OSError):
        return
    if disk and disk[2] and normalize_number(disk[2]) != number:
        return
    clipped = _extends(old[0], new_title) or _extends(old[1], new_original)
    key = uuid4().hex
    data = dict(key=key, number=number, file=path.name, file_path=row.path,
                title=row.title or '', original=row.original_title or '',
                suggested_title=new_title, suggested_original=new_original,
                provider=source_display_name(movie.plot_source), suspect=clipped)
    if disk:
        if disk[0] and _title(disk[0], number) != old[0]:
            data['disk_title'] = disk[0]
        if disk[1] and _title(disk[1], number) != old[1]:
            data['disk_original'] = disk[1]
    with _LOCK:
        _PENDING[key] = _Offer(monotonic(), index, gallery_scope(movie.config), media, nfo, disk, data)
        _LATEST[index] = key
        _expire()
    movie.title_candidates[row.path] = data


def _stage(movie, row, root, nfo, data, title, original, staged):
    if root is None:
        movie.ensure_nfo(row, staged, asset_path=nfo)
        _, root = parse_nfo(str(staged))
        if root is None:
            raise CheckError('failed')
    new_original = data['suggested_original'] if original else row.original_title
    new_title = row.title
    if title:
        fmt = (movie.config.get('scraper') or {}).get('nfo_title_format', '[{num}]{title}')
        display, new_title = build_display_title(
            data['number'], data['suggested_title'], '', row.actresses, row.maker, row.release_date, fmt)
        if not new_title:
            raise CheckError('invalid')
        set_element_text(root, 'title', display, after_tag='num')
        if root.find('sorttitle') is not None:
            set_element_text(root, 'sorttitle', display)
        for record in list(root.findall('openaver_title_record')):
            root.remove(record)
        if fmt != '[{num}]{title}':
            record = ET.SubElement(root, 'openaver_title_record')
            ET.SubElement(record, 'written').text = display
            ET.SubElement(record, 'body').text = new_title
    if original:
        set_element_text(root, 'originaltitle', new_original, after_tag='title')
    staged.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True))
    return new_title, new_original


def apply(db, config, key, *, title, original):
    """Re-read the sidecar after all task fields completed. Preserve unrelated edits."""
    from core.element_backfill import _WRITE_LOCK
    from core.element_rescrape import DetailMovie, _publish

    with _WRITE_LOCK, hold_nfo_write():
        with _LOCK:
            _expire()
            proof = _PENDING.get(key)
        if proof is None or db != proof.index[0] or proof.scope != gallery_scope(config):
            raise CheckError('plan_expired')
        data = proof.public
        if (not (title or original) or (title and not data['suggested_title'])
                or (original and not data['suggested_original'])):
            raise CheckError('selection')
        repo = VideoRepository(db)
        row = repo.get_by_path(proof.index[1][1])
        if not row or _identity(row) != proof.index[1] or normalize_number(candidate_number(row)) != data['number']:
            raise CheckError('changed')
        movie = DetailMovie(repo, config, VideoGroup([row], []), False, Event(),
                            VideoScanner(config.get('gallery', {}).get('path_mappings') or {}))
        media = Path(uri_to_local_fs_path(row.path, movie.mappings))
        if not media.is_file() or media.is_symlink() or _stamp(media) != proof.media:
            raise CheckError('changed')
        nfo, readonly = movie.paths(row, 'plot', None, defer_output=True)
        if proof.nfo_path not in (nfo, movie.shared_seed) or (readonly and not row.output_dir):
            raise CheckError('changed')
        movie._check_ownership(row, 'plot', nfo, readonly)
        _, root = movie._read_text(nfo)
        if _disk(root) != proof.disk_titles:
            raise CheckError('changed')
        with TemporaryDirectory() as tempdir:
            temp = Path(tempdir)
            staged = temp / nfo.name
            new_title, new_original = _stage(movie, row, root, nfo, data, title, original, staged)

            def commit():
                if not repo.update_titles(row.path, new_title, new_original, nfo.stat().st_mtime, expected=row):
                    raise CheckError('changed')

            _publish({nfo: staged}, temp, movie.cancel, commit)
        with _LOCK:
            if key in _PENDING:
                _remove(key)
        return dict(success=True, title=new_title, original_title=new_original)

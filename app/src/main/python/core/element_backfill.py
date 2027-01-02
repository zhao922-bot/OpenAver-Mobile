"""Fill explicitly selected library fields from a single source per field."""
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock
from typing import NamedTuple

from core import cf_handoff, dmm_prefetched, enricher, mobile_credits, thumbnail_cache
from core.android_storage import AndroidStoragePermissionError
from core.cf_transport import CfChallengeRequired, CfTransportUnavailable, get_cf_transport
from core.config import get_configured_gallery_dirs
from core.cover_attributes import effective_tags
from core.cover_layout import resolve_cover_target
from core.database import VideoRepository, get_connection
from core.element_sources import ELEMENTS
from core.gallery_scanner import VideoScanner
from core.i18n import get_config_locale, t
from core.library_titles import rows_in_library_dirs
from core.media_io import ensure_directory, write_bytes
from core.logger import get_logger
from core.multipart_group import VideoGroup, logical_video_groups
from core.nfo_locator import (
    ConflictingCatalogueIds, catalogue_conflict, catalogue_from_root, locate_nfo_for_video,
    managed_output_peers,
)
from core.nfo_read import nfo_merged_tags
from core.nfo_updater import parse_nfo
from core.path_utils import is_path_under_dir, to_file_uri, uri_to_local_fs_path
from core.plot_backfill import candidate_number, clean_summary_text
from core.plot_writeback import fill_empty_nfo_plot
from core.readonly_paths import _build_old_base, _resolve_movie_dir, _format_data, resolve_owning_output_root
from core.video_extensions import get_video_extensions
from core.scraper import normalize_number, search_jav_single_source, source_display_name
from core.scrapers.dmm import DMMScraper, _MAX_DETAILS
from core.scrapers.models import Video
from core.scrapers.source_health import failure_key
from core.scrapers.utils import matches_source_number, same_catalogue_number
from core.source_activity import record_detail, record_image
from core.title_language import plot_needs_translation
from core.title_writeback import strip_illegal_xml_chars

logger = get_logger(__name__)
# Two simultaneous fill requests may choose different sources. Recheck the
# live row and filesystem under this lock before committing either result.
_WRITE_LOCK = RLock()
_CF_WAIT_SECONDS = 300.0
_CF_POLL_SECONDS = 0.5


_FIELD_VALUES = {
    'cover': ('cover', 'api.cover_not_found'),
    'plot': ('_summary', 'plots.error_no_summary'),
    'samples': ('sample_images', 'samples.error_no_sample_images'),
    'tags': ('tags', 'scanner.tag_source_no_tags'),
}


class _NeedCard(Exception):
    pass


class _FieldError(Exception):
    """A localization key suitable for showing in a field result."""


class _SampleState(NamedTuple):
    folder: Path
    images: dict
    previous: list
    slots: dict
    missing: set
    ready: bool


def _strings(values):
    if not isinstance(values, list):
        return []
    cleaned = (strip_illegal_xml_chars(value).strip() for value in values if isinstance(value, str))
    return list(dict.fromkeys(filter(None, cleaned)))


def _tags(values):
    # Match replace_nfo_tags so the index and the sidecar keep the same spelling.
    tags = {}
    for tag in _strings(values):
        tags.setdefault(tag.lower(), tag)
    return list(tags.values())


def _card_value(card, key, error):
    if card is None:
        raise _NeedCard
    value = card.get(key)
    if key == 'sample_images':
        value = enricher._sample_pairs(value if isinstance(value, list) else [],
                                       card.get('preview_sample_images'), card.get('url', ''))
    elif key == 'tags':
        value = _tags(value)
    elif key == '_summary':
        value = strip_illegal_xml_chars(clean_summary_text(value))
    if not value:
        raise _FieldError(error)
    return value


def _lookup(number, source):
    if not number:
        raise _FieldError('scanner.source_rename_missing_number')
    try:
        card = search_jav_single_source(number, source=source, surface_access_errors=True)
    except (CfChallengeRequired, CfTransportUnavailable):
        raise
    except Exception as exc:
        logger.warning('Element lookup failed at %s (%s)', source, type(exc).__name__)
        raise _FieldError(failure_key(exc)) from exc
    if not card:
        raise _FieldError('plots.error_not_found')
    ids = {card[key] for key in ('source', '_source') if card.get(key)}
    if ids != {source}:
        raise _FieldError('scanner.batch_unknown_source')
    # Guard every field before downloading artwork or writing even a partial NFO.
    if card.get('number') and not matches_source_number(number, card['number'], source):
        raise _FieldError('scanner.source_number_mismatch')
    record_detail(source)
    return card


class _JobLookups:
    """Bounded, task-local cache. The prefetch pair can use two different sites."""
    def __init__(self):
        self._lock = RLock()
        self._cards = OrderedDict()
        self._limited = set()

    def paused(self, source):
        with self._lock:
            return source in self._limited

    def __call__(self, number, source):
        key = (normalize_number(number), source)
        # DMM's projected fields belong only to their current prefetch window.
        projected = source == 'dmm' and dmm_prefetched.lookup(key[0])[0]
        cacheable = not projected and not source.startswith(('custom:', 'metatube:'))
        with self._lock:
            if cacheable and key in self._cards:
                self._cards.move_to_end(key)
                return self._cards[key]
            if source in self._limited and not projected:
                raise _FieldError('scanner.source_rate_limited')
        try:
            card = _lookup(number, source)
        except _FieldError as exc:
            if str(exc) == 'scanner.source_rate_limited':
                with self._lock:
                    self._limited.add(source)
            raise
        if cacheable:
            with self._lock:
                self._cards[key] = card
                if len(self._cards) > 64:
                    self._cards.popitem(last=False)
        return card


def _existing_nfo(nfo):
    """Match legacy Android provider names before a .nfo write can migrate one."""
    if nfo.exists() or not nfo.parent.is_dir():
        return nfo
    aliases = re.compile(re.escape(nfo.name) + r'(?: \((?:[1-9]|[12][0-9]|3[0-2])\))?\.xml', re.IGNORECASE)
    matches = [path for path in nfo.parent.iterdir() if aliases.fullmatch(path.name)]
    if not matches:
        return nfo
    if len(matches) != 1 or matches[0].is_symlink() or not matches[0].is_file():
        raise _FieldError('plots.error_nfo_unreadable')
    return matches[0]


def _fingerprint(text):
    return sha256(text.encode('utf-8')).hexdigest()[:32]


def _order_samples(pairs, previous, occupied):
    """Keep matching URLs in the same numbered slots when a retry changes order."""
    if not previous:
        return pairs
    positions = {key: i for i, key in enumerate(previous) if key}
    ordered = [None] * max(len(pairs), len(previous))
    remaining = []
    for pair in pairs:
        index = positions.get(_fingerprint(enricher._sample_identity(pair[0]))) if pair[0] else None
        if index is None:
            remaining.append(pair)
        else:
            ordered[index] = pair
    # A truncated response must not hide an earlier failure or move a later
    # success into a hole. A missing URL still counts as a failed slot.
    remaining = iter(remaining)
    for i, pair in enumerate(ordered):
        if pair is None:
            # Never assign a new URL to an existing file of known identity.
            # Empty pairs retain the prior fingerprint and skip the local file.
            reserved = i + 1 in occupied and i < len(previous) and previous[i]
            ordered[i] = ('', '') if reserved else next(remaining, ('', ''))
    ordered.extend(remaining)
    return ordered


class _Movie:
    def __init__(self, repo, config, group, shared_folder, cancel, scanner, *, backfill_tags=False,
                 plot_source='', checks=None, review_all_titles=False, lookups=None):
        self.repo = repo
        self.config = config
        self.group = group
        self.owners = {row.path: (row.id, candidate_number(row)) for row in group.members}
        self.shared_seed = None
        self.number = next(filter(None, map(candidate_number, group.members)), '')
        self.mappings = config.get('gallery', {}).get('path_mappings', {})
        self.manager = config.get('scraper', {}).get('external_manager', 'off')
        self.shared_folder = shared_folder
        self.scanner = scanner
        self.backfill_tags = backfill_tags
        self.cancel = cancel
        self.cards = {}
        self.lookups = lookups or _JobLookups()
        self.sample_source = ''
        self.sample_attempts = set()
        self.recovered_samples = set()
        self.updated_plot_nfos = set()
        self.updated_tag_nfos = set()
        self.source_plot = ''
        self.plot_source = plot_source
        self.checks = checks
        self.review_all_titles = review_all_titles
        self.details_filled = set()
        self.title_candidates = {}
        self.plot_changed = False
        self.preflight = {}

    def _uri(self, file):
        return to_file_uri(str(file), self.mappings)

    def _content_tags(self, row, values):
        """Keep the whole list unless this file accounts for every tag by itself."""
        tags = _tags(values)
        if not tags:
            return []
        video = uri_to_local_fs_path(row.path, self.mappings)
        inferred = {t.lower() for t in effective_tags(Path(video).name, [])}
        other = {t.lower() for t in tags} - inferred
        # Look for an external subtitle only if it could change the decision.
        if other == {'中文字幕'} and enricher._resolve_subtitle_and_tags(video, {})[0]:
            return []
        return tags if other else []

    def _check_card(self, element, card):
        if element == 'plot' and self.plot_source and card is not None:
            return  # A synopsis card can supply credits even if its plot is empty.
        _card_value(card, *_FIELD_VALUES[element])

    def image_target_valid(self, path):
        # Artwork can finish well after the metadata lookup. Check again
        # before publishing its bytes to a library path.
        current = self.repo.get_by_path(path)
        if current is None:
            return False
        try:
            self._validate_owner(current)
        except _FieldError:
            return False
        return True

    def _validate_owner(self, row):
        # A rescan/edit can replace a row at the same path during the lookup.
        expected_id, expected_number = self.owners[row.path]
        current = candidate_number(row)
        if (row.id != expected_id or
                (current != expected_number and not same_catalogue_number(current, expected_number)) or
                (current and self.number and not same_catalogue_number(current, self.number))):
            raise _FieldError('scanner.source_number_changed')

    def _validate_shared_owners(self):
        # A provider lookup may outlive a rescan of a different part. A valid
        # current row alone no longer authorizes writing the common sidecar.
        peers = self.repo.get_by_paths(list(self.owners))
        if len(peers) != len(self.owners):
            raise _FieldError('scanner.source_number_changed')
        for peer in peers.values():
            self._validate_owner(peer)

    def paths(self, row, element, card, *, defer_output=False, directory_index=None):
        self._validate_owner(row)
        video = Path(uri_to_local_fs_path(row.path, self.mappings))
        owning = resolve_owning_output_root(row.path, self.config)
        stem = video.stem
        if owning:
            _, output_root, output_uri = owning
            if not output_uri or (row.output_dir and not is_path_under_dir(row.output_dir, output_uri)):
                raise _FieldError('samples.error_output_root_missing')
            scraper = self.config.get('scraper', {})
            stem = _build_old_base(row, str(video), scraper) or video.stem
            if row.output_dir:
                folder = Path(uri_to_local_fs_path(row.output_dir, self.mappings))
            else:
                self._check_card(element, card)
                meta = dict(number=self.number, title=row.title, actors=row.actresses,
                            maker=row.maker, date=row.release_date)
                folder, _ = _resolve_movie_dir(
                    self.repo, row.path, row, output_root, output_uri,
                    _format_data(meta, str(video), scraper), scraper, set(), self.mappings,
                )
            if not folder.resolve().is_relative_to(Path(output_root).resolve()):
                raise _FieldError('samples.error_output_root_missing')
            if row.output_dir and not defer_output and not folder.is_dir():
                self._check_card(element, card)
                ensure_directory(folder)
        else:
            if not video.is_file():
                raise _FieldError('samples.error_file_not_found')
            folder = video.parent
        nfo = folder / (stem + '.nfo')
        if element != 'samples':
            allow_shared = element in ('plot', 'tags')
            located, error = locate_nfo_for_video(
                row, self.config, self.mappings, repo=self.repo, allow_shared_parts=allow_shared,
                group=self.group if self.group.part_tokens else None, directory_index=directory_index,
            )
            if error and error != 'no_nfo' and (defer_output or element != 'cover' or error in ('nfo_ambiguous', 'nfo_number_conflict')):
                raise _FieldError('plots.error_nfo_unreadable')
            if (allow_shared and located and not owning and
                    Path(located).stem.casefold() != video.stem.casefold()):
                if _existing_nfo(nfo) != nfo:
                    # A legacy private sidecar takes precedence over the shared one.
                    located = None
                elif self.group.part_tokens:
                    self._validate_shared_owners()
            if located:
                nfo = Path(located)
        if (element != 'samples' and nfo.is_symlink()) or nfo.parent.resolve() != folder.resolve():
            raise _FieldError('plots.error_nfo_unreadable')
        return nfo, bool(owning)

    def ensure_nfo(self, row, nfo, asset_path=None):
        if nfo.exists():
            return
        existing = _existing_nfo(nfo)
        if existing != nfo:
            write_bytes(nfo, existing.read_bytes())
            return
        # A synopsis can create the NFO before the requested tag lookup. Keep
        # that field empty until its own source succeeds, including on retry.
        # For skipped fields keep the existing library values as before.
        meta = enricher._video_to_meta(row)
        if self.backfill_tags:
            meta['tags'] = []
        asset_path = asset_path or nfo
        created = enricher._write_nfo(
            str(nfo), self.number, meta, write_nfo=True,
            overwrite_existing=False, has_subtitle=False, user_tags=row.user_tags or [],
            external_manager=self.manager, has_poster=asset_path.with_name(asset_path.stem + '-poster.jpg').is_file(),
            has_fanart=asset_path.with_name(asset_path.stem + '-fanart.jpg').is_file(),
            nfo_title_format=self.config.get('scraper', {}).get('nfo_title_format', '[{num}]{title}'),
        )
        if not created:
            raise _FieldError('plots.error_nfo_write_failed')

    def sync_mtime(self, row, nfo):
        mtime = nfo.stat().st_mtime
        if row.nfo_mtime != mtime and not self.repo.update_nfo_mtime(row.path, mtime):
            raise _FieldError('plots.error_db_write_failed')

    def text_input(self, nfo):
        existing = _existing_nfo(nfo)
        return self.shared_seed if self.shared_seed and not existing.exists() else existing

    def _read_text(self, nfo):
        root = None
        existing = self.text_input(nfo)
        if existing.is_file():
            _, root = parse_nfo(str(existing))
            if root is None:
                raise _FieldError('plots.error_nfo_unreadable')
            # The file may have changed since it was located. Verify the
            # document actually used by the writer, including legacy files.
            try:
                declared = catalogue_from_root(root, self.number)
            except ConflictingCatalogueIds as exc:
                raise _FieldError('scanner.source_number_mismatch') from exc
            if catalogue_conflict(self.number, declared):
                raise _FieldError('scanner.source_number_mismatch')
        return existing, root

    def fill_text(self, element, row, nfo, card):
        existing, root = self._read_text(nfo)
        if element == 'plot':
            if root is not None and (root.findtext('plot') or '').strip():
                if str(nfo) in self.updated_plot_nfos:
                    self.sync_mtime(row, nfo)
                return False
            plot = _card_value(card, '_summary', 'plots.error_no_summary')
            original = (root.findtext('originalplot') or '').strip() if root is not None else ''
            self.ensure_nfo(row, nfo)
            changed = fill_empty_nfo_plot(nfo, new_plot=plot, new_original=original or plot)
            if changed:
                self.updated_plot_nfos.add(str(nfo))
            if changed and (not original or original == plot):
                self.source_plot = plot
            self.sync_mtime(row, nfo)
            return changed

        disk_tags = self._content_tags(row, nfo_merged_tags(root)) if root is not None else []
        if not disk_tags:
            # A database-only tag may be left over from a search download.
            # Publish the selected source and its index together, or neither.
            from core.element_rescrape import publish_field
            value = _card_value(card, *_FIELD_VALUES['tags'])
            return publish_field(self, row, 'tags', value, card, nfo, None, backfill=True)
        # When parts share a sidecar, the first part just published the
        # selected source. Bring every other part's stale index up to date.
        if nfo not in self.updated_tag_nfos and self._content_tags(row, row.tags):
            return False
        # Restore an incomplete index from an already tagged NFO without
        # rewriting that NFO or attributing the local values to the provider.
        video = uri_to_local_fs_path(row.path, self.mappings)
        _, tags = enricher._resolve_subtitle_and_tags(video, {'tags': disk_tags})
        if row.tags != tags and not self.repo.update_tags_if_changed(row.path, tags):
            raise _FieldError('scanner.tag_source_db_failed')
        self.sync_mtime(row, existing)
        return True

    def has_other_movies(self, folder):
        if self.shared_folder:
            return True
        members = {Path(uri_to_local_fs_path(r.path, self.mappings)) for r in self.group.members}
        extensions = get_video_extensions(self.config)
        return any(p.suffix.lower() in extensions and p not in members and p.is_file()
                   for p in folder.iterdir())

    def _has_indexed_cover(self, row):
        if not row.cover_path:
            return False
        cover = Path(uri_to_local_fs_path(row.cover_path, self.mappings))
        return cover.is_file() and bool(cover.stat().st_size)

    def _local_cover(self, nfo, readonly):
        thumb = None
        if nfo.is_file():
            _, root = parse_nfo(str(nfo))
            if root is not None:
                thumb = root.findtext('thumb')
        cover = self.scanner.find_cover_image(str(nfo), thumb)
        if cover and not readonly and self.has_other_movies(nfo.parent):
            if Path(cover).stem.casefold() not in {
                nfo.stem.casefold(), (nfo.stem + '-poster').casefold(), (nfo.stem + '-fanart').casefold(),
            }:
                cover = self.scanner._resolve_thumb_path(thumb, nfo.parent) if thumb else ''
        return cover if cover and Path(cover).is_file() and Path(cover).stat().st_size else None

    def fill_cover(self, row, nfo, readonly, card):
        cover = self._local_cover(nfo, readonly)
        downloaded = False
        if not cover:
            url = _card_value(card, 'cover', 'api.cover_not_found')
            cover = resolve_cover_target(str(nfo.with_suffix('')), self.manager)
            if (Path(cover).is_symlink() or not enricher._write_cover(str(nfo), url, True, False,
                    external_manager=self.manager, preview_cover_url=card.get('preview_cover_url', ''),
                    target_valid=lambda: self.image_target_valid(row.path))
                    or not Path(cover).is_file() or not Path(cover).stat().st_size):
                raise _FieldError('api.cover_not_found')
            downloaded = True
        uri = to_file_uri(cover, self.mappings)
        if not self.repo.update_cover_path_and_reset_focal(row.path, uri, row.cover_path):
            raise _FieldError('plots.error_db_write_failed')
        if downloaded:
            self.image_published(card)
        try:
            thumbnail_cache.invalidate(row.path)
        except OSError:
            logger.warning('Thumbnail cache invalidation failed for %s', row.path, exc_info=True)
        return True

    @staticmethod
    def image_published(card):
        source = card.get('source') or card.get('_source')
        if source:
            record_image(source)

    def _sample_key(self, folder):
        identity = json.dumps([self._uri(folder), self.sample_source, self.number])
        return 'samples.v1.' + _fingerprint(identity)

    def _sample_plan(self, folder):
        # The index only contains successful paths. It cannot distinguish a
        # complete one-image gallery from a failed trailing download.
        try:
            with closing(get_connection(self.repo.db_path)) as conn:
                row = conn.execute('SELECT value FROM app_meta WHERE key=?', (self._sample_key(folder),)).fetchone()
            if row:
                slots = json.loads(row[0])
                if isinstance(slots, list) and all(isinstance(key, str) for key in slots):
                    return slots
        except (sqlite3.Error, ValueError, TypeError):
            logger.warning('Could not read sample slot history', exc_info=True)
        return []

    def save_sample_plan(self, folder, pairs, previous=()):
        # Retain URL fingerprints only. In particular, never persist proxy URLs.
        slots = [_fingerprint(enricher._sample_identity(url)) if url else previous[i] if i < len(previous) else ''
                 for i, (url, _) in enumerate(pairs)]
        if slots == previous:
            return
        try:
            with closing(get_connection(self.repo.db_path)) as conn:
                conn.execute('INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)',
                             (self._sample_key(folder), json.dumps(slots)))
                conn.commit()
        except sqlite3.Error:
            logger.warning('Could not save sample slot history', exc_info=True)

    def _local_samples(self, row, folder, *, candidates=None):
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise _FieldError('samples.error_sample_write_failed')
        images = {}
        if folder.is_dir():
            for path in folder.iterdir():
                if path.is_symlink():
                    raise _FieldError('samples.error_sample_write_failed')
                if candidates is not None:
                    candidates.add(path)  # includes zero-byte placeholders
            for path in sorted(VideoScanner._iter_extrafanart_images(folder)):
                if enricher._is_valid_sample_file(str(path)):
                    images[path] = self._uri(path)
        # Retain local user images outside extrafanart, including older relative
        # index entries. Only the canonical numbered files are download targets.
        base = Path(uri_to_local_fs_path(row.path, self.mappings)).parent
        for uri in _strings(row.sample_images):
            if uri.startswith(('https://', 'http://')):
                continue
            path = base / uri_to_local_fs_path(uri, self.mappings)
            if candidates is not None:
                candidates.add(path)
            if path not in images and path.is_file() and enricher._is_valid_sample_file(str(path)):
                images[path] = uri
        return images

    def _sync_samples(self, row, images, *, recovering=False):
        uris = list(images.values())
        indexed = set(_strings(row.sample_images))
        if not uris or (len(uris) == len(row.sample_images or []) and set(uris) == indexed):
            return False
        # Do not count dropping stale entries as progress before a retry, or
        # remove their references if the request fails without adding anything.
        if recovering:
            if indexed.issuperset(uris):
                return False
            # Keep the only evidence of a missing legacy slot until the lookup
            # can account for it, even when recovering other local images.
            base = Path(uri_to_local_fs_path(row.path, self.mappings)).parent
            for uri in _strings(row.sample_images):
                if uri.startswith(('https://', 'http://')):
                    continue
                path = base / uri_to_local_fs_path(uri, self.mappings)
                if path not in images and not path.exists():
                    uris.append(uri)
        if not self.repo.update_sample_images(row.path, uris):
            raise _FieldError('samples.error_db_write_failed')
        self.recovered_samples.add(row.path)
        row.sample_images = uris
        return True

    @staticmethod
    def _sample_slots(candidates, images, folder):
        # Look for explicit holes in pre-upgrade galleries too. Only use the
        # slot numbers for comparison, never allocate based on a filename.
        slots = {}
        expected = set()
        for path in sorted(candidates):
            if path.parent != folder:
                continue
            match = re.fullmatch(r'fanart([1-9][0-9]*)\.(?:jpe?g|png|webp|gif|tbn)', path.name, re.IGNORECASE)
            if match:
                slot = int(match[1])
                expected.add(slot)
                if path in images:
                    slots.setdefault(slot, path)
        return slots, expected

    def _sample_state(self, row, nfo, readonly):
        if not readonly and self.has_other_movies(nfo.parent):
            raise _FieldError('samples.error_multi_video_folder')
        if readonly and managed_output_peers(self.repo, row, nfo.parent.resolve(), self.mappings):
            raise _FieldError('scanner.shared_detail_asset')
        folder = nfo.parent / 'extrafanart'
        candidates = set()
        images = self._local_samples(row, folder, candidates=candidates)
        previous = self._sample_plan(folder)
        # Recover the local index even if an online retry later fails. Multipart
        # members share the disk set and should only attempt each download once.
        slots, expected = self._sample_slots(candidates, images, folder)
        missing = expected.difference(slots)
        complete = previous and not missing and all(i in slots for i in range(1, len(previous) + 1))
        user_gallery = images and not expected and not previous and len(images) >= len(_strings(row.sample_images))
        ready = folder in self.sample_attempts or complete or user_gallery
        return _SampleState(folder, images, previous, slots, missing, bool(ready))

    def fill_samples(self, row, nfo, readonly, card):
        folder, images, previous, slots, missing, ready = self._sample_state(row, nfo, readonly)
        if ready:
            return self._sync_samples(row, images)
        changed = self._sync_samples(row, images, recovering=True) if card is None else False
        pairs = _order_samples(_card_value(card, *_FIELD_VALUES['samples']), previous, slots)
        # Preserve a missing tail even when a successful write replaces the
        # legacy path index. Avoid allocating based on arbitrary file numbers.
        while len(pairs) + 1 in missing:
            pairs.append(('', ''))
        self.sample_attempts.add(folder)
        self.save_sample_plan(folder, pairs, previous)
        downloaded = set()
        try:
            result = enricher._write_sample_pairs(str(nfo), pairs, self.mappings,
                base_url=card.get('url', ''), cancel_event=self.cancel,
                existing_slots=slots, on_download=downloaded.add,
                target_valid=lambda: self.image_target_valid(row.path))
        finally:
            # Cancellation or a storage error may follow a successful write.
            # Index those files and stamp only confirmed, still-visible downloads.
            if downloaded:
                if not self.image_target_valid(row.path):
                    raise enricher.ImageTargetChanged
                published = self._local_samples(row, folder)
                self._sync_samples(row, published, recovering=any(i > len(pairs) for i in missing))
                if downloaded.intersection(published):
                    self.image_published(card)
                    self.recovered_samples.add(row.path)
                    changed = True
                if not downloaded.issubset(published):
                    raise _FieldError('samples.error_sample_write_failed')
        if not result.uris:
            raise _FieldError('samples.error_sample_download_failed')
        failed = result.failed + sum(index > len(pairs) for index in missing)
        if failed:
            if changed:
                raise _PartialSamples(failed)
            raise _FieldError('samples.error_sample_download_failed')
        if not downloaded:
            changed |= self._sync_samples(row, images)
        return changed

    def prepare(self, sources, directory_index=None):
        # The batch query has already loaded these rows. Only take a fresh row
        # and re-read files under the write lock for fields that may change.
        if len(self.group.members) != 1:
            return  # Multipart editions may publish to one shared sidecar.
        row = self.group.members[0]
        try:
            if 'cover' in sources and self._has_indexed_cover(row):
                self.preflight['cover'] = 'skip'
            selected = [key for key in ('plot', 'tags') if key in sources]
            if not selected:
                return
            try:
                nfo, _ = self.paths(row, selected[0], None, defer_output=True, directory_index=directory_index)
            except _NeedCard:
                self.preflight.update(dict.fromkeys(selected, 'fetch'))
                return
            _, root = self._read_text(nfo)
            if 'plot' in selected:
                if self.plot_source:
                    state = mobile_credits.plan(self, row, root)
                    self.preflight['plot'] = 'fetch' if state.requires_card else 'local' if state.changed else 'skip'
                else:
                    exists = root is not None and (root.findtext('plot') or '').strip()
                    self.preflight['plot'] = 'skip' if exists else 'fetch'
            if 'tags' in selected:
                present = root is not None and self._content_tags(row, nfo_merged_tags(root))
                self.preflight['tags'] = ('fetch' if not present else
                                          'skip' if self._content_tags(row, row.tags) else 'local')
        except (OSError, sqlite3.Error, _FieldError, ValueError):
            pass  # Report diagnostics through the regular field handler.

    def prefetch_pair(self, sources, pool):
        """Overlap two different, already needed sites for this movie only.

        DMM has its own batch path. Verification, custom providers, filesystem
        checks and all writes stay on the request thread. No title look-ahead.
        """
        if not self.number or self.cancel.is_set():
            return
        allowed = {'javbus', 'jav321', 'javdb', 'fc2', 'd2pass', 'heyzo', 'avsox'}
        ids = list(dict.fromkeys(sid for field, sid in sources.items()
                                 if self.preflight.get(field) == 'fetch' and sid in allowed))
        if len(ids) != 2:
            return

        def request(sid):
            if self.cancel.is_set():
                return None
            try:
                return self.lookups(self.number, sid)
            except (_FieldError, CfChallengeRequired, CfTransportUnavailable) as exc:
                return exc

        other = pool.submit(copy_context().run, request, ids[1])
        self.cards[ids[0]] = request(ids[0])
        self.cards[ids[1]] = other.result()

    def needs_dmm_card(self, element, path):
        """Read-only preflight. apply() will recheck the live state before any write."""
        if self.preflight.get(element) in ('skip', 'local'):
            return False
        # Unlike a single lookup, DMM takes a window of IDs in advance.
        # Revalidate missing rows before including them in the remote batch.
        with _WRITE_LOCK:
            row = self.repo.get_by_path(path)
            if not row:
                return False
            if element == 'cover' and self._has_indexed_cover(row):
                return False
            try:
                nfo, readonly = self.paths(row, element, None, defer_output=True)
            except _NeedCard:
                return True
            if element == 'cover':
                return not self._local_cover(nfo, readonly)
            if element == 'samples':
                self.sample_source = 'dmm'
                return not self._sample_state(row, nfo, readonly).ready
            _, root = self._read_text(nfo)
            if root is None:
                return True
            if element == 'plot':
                if self.plot_source:
                    return mobile_credits.plan(self, row, root).requires_card
                return not (root.findtext('plot') or '').strip()
            return not self._content_tags(row, nfo_merged_tags(root))

    def apply(self, element, path, card):
        with _WRITE_LOCK:
            if self.cancel.is_set():
                raise enricher.SampleBackfillCancelled()
            row = self.repo.get_by_path(path)
            if row is None:
                raise _FieldError('samples.error_file_not_found')
            if element == 'cover' and self._has_indexed_cover(row):
                return False
            credits = element == 'plot' and self.plot_source
            nfo, readonly = self.paths(row, element, card, defer_output=bool(credits))
            if credits:
                new_output = self._uri(nfo.parent) if readonly and not row.output_dir else None
                return mobile_credits.publish(self, row, nfo, new_output, card)
            if readonly and not row.output_dir:
                # The allocator selected an unused directory. Publish its first
                # asset and the binding together, including partial sample sets.
                from core.element_rescrape import publish_field
                value = _card_value(card, *_FIELD_VALUES[element])
                return publish_field(self, row, element, value, card, nfo,
                                     to_file_uri(str(nfo.parent), self.mappings), backfill=True)
            if element == 'cover':
                return self.fill_cover(row, nfo, readonly, card)
            if element == 'samples':
                return self.fill_samples(row, nfo, readonly, card)
            return self.fill_text(element, row, nfo, card)

    def fill_member(self, element, source, path, *, allow_lookup=True):
        if element == 'samples':
            self.sample_source = source
        mode = self.preflight.get(element)
        if mode == 'skip':
            return False
        if mode != 'fetch':
            try:
                return self.apply(element, path, None)
            except _NeedCard:
                pass
        if not allow_lookup:
            raise _NeedCard
        if self.cancel.is_set():
            raise enricher.SampleBackfillCancelled()
        if source not in self.cards:
            try:
                self.cards[source] = self.lookups(self.number, source)
            except _FieldError as exc:
                self.cards[source] = exc
        card = self.cards[source]
        if isinstance(card, (CfChallengeRequired, CfTransportUnavailable)):
            del self.cards[source]
            raise card
        if isinstance(card, _FieldError):
            raise card
        return self.apply(element, path, card)


class _PartialSamples(Exception):
    pass


def _verification_message(state, source, locale):
    key = cf_handoff.failure_label(state)
    return t('runtime.scanner.' + key, locale, source=source_display_name(source))


def _wait_for_cf(source, index, total, identity, cancel, locale, generation=None):
    """Join the shell's outstanding verification for this site, if any."""
    name = source_display_name(source)
    transport = get_cf_transport()
    origin = cf_handoff.CF_SITE_ORIGINS.get(source)
    if transport is None or origin is None:
        return False, _verification_message('unavailable', source, locale)
    if source == 'jable':
        from core.scrapers.jable import detail_url_for
        try:
            origin = detail_url_for(identity['number'])
        except ValueError:
            return False, t('runtime.scanner.source_rename_missing_number', locale)
    if cancel.is_set():
        return False, ''
    try:
        ticket = cf_handoff.verification(transport, source, origin, poll=_CF_POLL_SECONDS,
                                         timeout=_CF_WAIT_SECONDS, generation=generation)
    except CfTransportUnavailable:
        return False, _verification_message('unavailable', source, locale)
    try:
        message = t('runtime.scanner.tag_source_cf_required', locale, source=name)
        yield {'type': 'progress', 'current': index - 1, 'total': total, **identity, 'message': message, 'cf_wait': True}
        yield {'type': 'log', 'level': 'info', 'message': message}
        outcome = ticket.wait(cancel)
    finally:
        ticket.release()
    if outcome == 'ready':
        yield {'type': 'log', 'level': 'info', 'message': t('runtime.scanner.tag_source_cf_ready', locale, source=name)}
        return True, ''
    return False, '' if outcome == 'cancelled' else _verification_message(outcome, source, locale)


def _prefetch_dmm_fields(movies, elements, cancel):
    """Send only IDs which need a user-selected DMM field, never a directory or title."""
    required = {}
    for movie in movies:
        if not movie.number:
            continue
        for element in elements:
            for row in movie.group.members:
                if cancel.is_set():
                    return {}
                try:
                    if movie.needs_dmm_card(element, row.path):
                        needed = required.setdefault(normalize_number(movie.number), set())
                        needed.add(element)
                        if element == 'plot' and movie.plot_source == 'dmm':
                            needed.add('details')
                        break
                except (OSError, sqlite3.Error, _FieldError, ValueError):
                    movie.preflight.pop(element, None)
                    continue  # Normal processing owns the per-field diagnostic.
    if len(required) < 2:
        return {}
    try:
        outcomes = DMMScraper().search_many(required, required_fields=required, cancel_event=cancel)
    except Exception as exc:
        logger.warning('DMM field prefetch unavailable (%s)', type(exc).__name__)
        return {}
    # A schema downgrade may have removed a selected field. Keep the regular
    # per-title lookup in that case, including its HTML tag fallback.
    attrs = {'cover': 'cover_url', 'samples': 'sample_images', 'plot': 'summary', 'tags': 'tags'}
    filtered = dmm_prefetched.Outcomes({
        key: video for key, video in outcomes.items()
        if not isinstance(video, Video) or all(getattr(video, attrs[f]) for f in required[key] if f in attrs)
    })
    filtered.blocked_status = getattr(outcomes, 'blocked_status', None)
    return filtered


def backfill_events(db_path, config, sources, cancel, *, file_path=None, include_details=False,
                    review_all_titles=False, scope_id=None):
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='metadata-site') as pool:
        yield from _events(db_path, config, sources, cancel, file_path, include_details, pool, review_all_titles, scope_id)


def _events(db_path, config, sources, cancel, file_path, include_details, pool, review_all_titles, scope_id=None):
    locale = get_config_locale(config)
    summary = {'success': 0, 'failed': 0, 'skipped': 0, 'total': 0, 'failed_items': [],
               'fields_filled': dict.fromkeys(ELEMENTS, 0), 'translation_count': 0}
    groups = []
    if not db_path.exists() and not cancel.is_set():
        yield {'type': 'error', 'message': t('runtime.plots.db_missing', locale)}
        return
    if not cancel.is_set():
        repo = VideoRepository(db_path)
        directories, mappings = get_configured_gallery_dirs(config)
        movie_type = _Movie
        if file_path is None:
            from core.mobile_library import visible_rows, maintenance_scope
            rows = repo.get_all()
            if scope_id:
                scope, rows = maintenance_scope(rows, config)
                if scope["scope_id"] != scope_id:
                    yield {"type": "error", "code": "scope_changed",
                           "message": t("runtime.scanner.maintenance_scope_changed", locale)}
                    return
            else:
                rows = visible_rows(rows, config)
            groups = logical_video_groups(rows, mappings)
        else:
            from core.element_rescrape import DetailMovie
            row = repo.get_by_path(file_path)
            if not row or not rows_in_library_dirs([row], directories):
                yield {'type': 'error', 'message': t('runtime.samples.error_file_not_found', locale)}
                return
            groups = [VideoGroup([row], [])]
            movie_type = DetailMovie
        scanner = VideoScanner(mappings)
    folders = Counter(group.members[0].path.rsplit('/', 1)[0] for group in groups)
    total = len(groups)
    failed_cf_sources = {}
    plot_source = sources.get('plot') if include_details else ''
    checks = mobile_credits.RecentChecks(db_path) if plot_source and groups else None
    if plot_source:
        summary.update(details_filled={}, details_count=0, title_candidates=[])
    dmm_fields = [field for field, sid in sources.items() if sid == 'dmm'] if file_path is None else []
    outcomes = {}
    backfill_tags = file_path is None and 'tags' in sources
    if backfill_tags:
        summary['tag_results'] = dict(source=source_display_name(sources['tags']), fetched=0, kept=0, failed=0)

    lookups = _JobLookups()

    def make_movie(group):
        folder = group.members[0].path.rsplit('/', 1)[0]
        return movie_type(repo, config, group, folders[folder] > 1, cancel, scanner,
                          backfill_tags=backfill_tags, plot_source=plot_source, checks=checks, lookups=lookups,
                          review_all_titles=bool(review_all_titles and plot_source and file_path is None))

    # Only read-only planning may reuse a directory listing. apply() must
    # locate the current sidecar again after any network round trip.
    directories_seen = OrderedDict()

    def prepare(movie):
        movie.prepare(sources, directories_seen)
        if len(directories_seen) > 16:
            directories_seen.popitem(last=False)

    prepared = {}
    for index, group in enumerate(groups, 1):
        if cancel.is_set():
            break
        path = group.members[0].path
        number = next(filter(None, map(candidate_number, group.members)), '')
        identity = {'number': number, 'file_path': path}
        label = number or path.rsplit('/', 1)[-1]
        yield {'type': 'progress', 'current': index - 1, 'total': total, **identity, 'message': label}
        if dmm_fields and total > 1 and (index - 1) % _MAX_DETAILS == 0:
            window = [] if lookups.paused('dmm') else groups[index - 1:index - 1 + _MAX_DETAILS]
            for offset, selected_group in enumerate(window, index):
                if cancel.is_set():
                    break
                prepared[offset] = make_movie(selected_group)
                prepare(prepared[offset])
            outcomes = _prefetch_dmm_fields(prepared.values(), dmm_fields, cancel)
            if cancel.is_set():
                break
        movie = prepared.pop(index, None)
        if movie is None:
            movie = make_movie(group)
            if file_path is None:
                prepare(movie)
        if total > 1:
            movie.prefetch_pair(sources, pool)
        for element, source in sources.items():
            changed = False
            failures = []
            for row in group.members:
                if cancel.is_set():
                    break
                retried_after_cf = False
                sessions = cf_handoff.get_broker().sessions if source in cf_handoff.CF_SITE_ORIGINS else None
                shell_key = cf_handoff.current_key.get()
                while True:
                    generation = sessions.generation(shell_key, source) if sessions else None
                    try:
                        with dmm_prefetched.bound(outcomes if source == 'dmm' else {}):
                            changed |= movie.fill_member(element, source, row.path,
                                                         allow_lookup=source not in failed_cf_sources)
                        break
                    except _NeedCard:
                        failures.append(failed_cf_sources[source])
                        break
                    except enricher.SampleBackfillCancelled:
                        break
                    except mobile_credits.MissingPlot:
                        changed = True
                        failures.append(t('runtime.plots.error_no_summary', locale))
                        break
                    except _PartialSamples as exc:
                        changed = True
                        failures.append(f'{row.path}: {exc} × ' + t('runtime.samples.error_sample_write_failed', locale))
                        break
                    except CfTransportUnavailable as exc:
                        msg = _verification_message(cf_handoff.failure_state(exc), source, locale)
                        failed_cf_sources[source] = msg
                        failures.append(msg)
                        break
                    except CfChallengeRequired:
                        if sessions:
                            sessions.observe(shell_key, source, 'required', generation=generation)
                        if retried_after_cf:
                            msg = t('runtime.scanner.tag_source_cf_rejected', locale, source=source_display_name(source))
                            failed_cf_sources[source] = msg
                            failures.append(msg)
                            break
                        retried_after_cf = True
                        ready, cf_msg = yield from _wait_for_cf(source, index, total, identity, cancel, locale, generation)
                        if ready:
                            continue
                        if cf_msg:
                            failed_cf_sources[source] = cf_msg
                            failures.append(cf_msg)
                        break
                    except enricher.ImageTargetChanged:
                        failures.append(t('runtime.scanner.source_number_changed', locale, number=movie.number))
                        break
                    except (OSError, _FieldError) as exc:
                        key = str(exc) if isinstance(exc, _FieldError) else 'scanner.generate_failed'
                        if isinstance(exc, AndroidStoragePermissionError):
                            key = 'samples.error_storage_permission_required'
                        name = source_display_name(source)
                        failures.append(t('runtime.' + key, locale, number=movie.number, name=name, source=name))
                        break
                    except Exception:
                        logger.exception('Failed to fill %s for %s', element, row.path)
                        failures.append(t('runtime.scanner.generate_failed', locale))
                        break
                if element == 'samples' and row.path in movie.recovered_samples:
                    changed = True
                if cancel.is_set():
                    break
            if element == 'plot' and movie.source_plot and plot_needs_translation(
                movie.source_plot, locale, proper_terms=movie.group.members[0].actresses or [],
            ):
                # The library preview reads current NFOs. Never archive a second copy here.
                summary['translation_count'] += 1
            if cancel.is_set() and not (changed or failures):
                break
            item = {**identity, 'element': element, 'source': source}
            error = ' / '.join(dict.fromkeys(failures))
            if backfill_tags and element == 'tags':
                result = 'failed' if error else 'fetched' if movie.updated_tag_nfos else 'kept'
                item['tag_result'] = result
                summary['tag_results'][result] += 1
            if element == 'plot' and movie.details_filled:
                item['details_filled'] = sorted(movie.details_filled)
                summary['details_count'] += 1
                counts = summary['details_filled']
                for key in movie.details_filled:
                    counts[key] = counts.get(key, 0) + 1
            if changed:
                summary['success'] += int(not error)
                if element != 'plot' or not plot_source or movie.plot_changed:
                    summary['fields_filled'][element] += 1
            if error:
                summary['failed'] += 1
                summary['failed_items'].append({**item, 'error': error})
            skipped = not (changed or error)
            summary['skipped'] += int(skipped)
            yield {'type': 'result-item', **item, 'current': index, 'total': total,
                   'success': changed and not error, 'partial': bool(changed and error),
                   'skipped': skipped, 'error': error, 'message': error or label}
        if plot_source:
            summary['title_candidates'].extend(movie.title_candidates.values())
    if checks:
        checks.flush()
    if backfill_tags:
        counts = summary['tag_results']
        logger.info('[Metadata] batch tags source=%s fetched=%s kept=%s failed=%s cancelled=%s',
                    sources['tags'].split(':', 1)[0], counts['fetched'], counts['kept'],
                    counts['failed'], cancel.is_set())
    summary['total'] = summary['success'] + summary['skipped'] + summary['failed']
    yield {'type': 'done', 'cancelled': cancel.is_set(), 'summary': summary,
           'message': t('runtime.scanner.done', locale)}

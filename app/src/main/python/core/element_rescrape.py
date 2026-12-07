"""Replace selected fields of one video, staging each field before publication."""
import os
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from core import android_storage, enricher, thumbnail_cache
from core.config import STEM_IMAGE_MODES
from core.cover_layout import resolve_cover_target
from core.element_backfill import _Movie, _PartialSamples, _FieldError, _card_value, _FIELD_VALUES, _WRITE_LOCK, logger
from core.media_io import delete_file, ensure_directory, write_bytes
from core.nfo_locator import locate_nfo_for_video, managed_output_peers
from core.nfo_read import nfo_merged_tags
from core.nfo_updater import parse_nfo, replace_nfo_tags
from core.path_utils import uri_to_local_fs_path
from core.plot_writeback import rewrite_nfo_plot
from core.readonly_source import is_path_readonly, readonly_source_prefixes, writable_source_prefixes
from core.video_extensions import get_video_extensions


def _publish(files, temp, cancel, commit):
    """Publish one field's files and index. Undo published files on failure."""
    backups = {}
    changed = []
    new_dirs = set()
    for target in files:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise _FieldError('scanner.generate_failed')
        if target.exists():
            backup = temp / f'backup-{len(backups)}'
            copy2(target, backup)
            backups[target] = backup
    try:
        for target, staged in files.items():
            enricher._raise_if_cancelled(cancel)
            if staged is not None:
                for directory in target.parents:
                    if directory.exists():
                        break
                    new_dirs.add(directory)
                ensure_directory(target.parent)
                changed.append(target)
                write_bytes(target, staged.read_bytes())
            else:
                changed.append(target)
                delete_file(target)
        enricher._raise_if_cancelled(cancel)
        commit()
    except Exception:
        for target in reversed(changed):
            try:
                if target not in backups:
                    delete_file(target)
                else:
                    backup = backups[target]
                    write_bytes(target, backup.read_bytes())
                    stat = backup.stat()
                    try:
                        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                    except OSError as exc:
                        if not android_storage.is_access_error(exc):
                            raise
            except OSError:
                logger.exception('Could not restore rescrape backup for %s', target)
        for directory in sorted(new_dirs, key=lambda path: len(path.parts), reverse=True):
            try:
                if directory.is_dir() and not any(directory.iterdir()):
                    try:
                        directory.rmdir()
                    except OSError as exc:
                        if not android_storage.is_access_error(exc):
                            raise
                        android_storage.delete(str(directory))
            except OSError:
                logger.warning('Could not remove empty rescrape directory %s', directory, exc_info=True)
        raise


class DetailMovie(_Movie):
    def _fs(self, uri):
        return Path(uri_to_local_fs_path(uri, self.mappings))

    def _check_ownership(self, row, element, nfo, readonly):
        video = self._fs(row.path)
        if not video.is_file():
            raise _FieldError('samples.error_file_not_found')
        gallery = self.config.get('gallery', {})
        if is_path_readonly(self._uri(nfo.resolve()), readonly_source_prefixes(gallery, self.mappings),
                            writable_source_prefixes(gallery, self.mappings)):
            raise _FieldError('samples.error_output_root_missing')
        if readonly and row.output_dir:
            other_rows = managed_output_peers(self.repo, row, nfo.parent.resolve(), self.mappings)
            if element == 'samples' and other_rows:
                raise _FieldError('scanner.shared_detail_asset')
            for other in other_rows:
                located, error = locate_nfo_for_video(other, self.config, self.mappings, repo=self.repo)
                if error or Path(located) == nfo:
                    raise _FieldError('scanner.shared_detail_asset')

        # NFOs/canonical covers are stem-scoped; extrafanart is folder-scoped.
        # Include unindexed physical neighbors and indexed same-stem versions.
        extensions = get_video_extensions(self.config)
        if not readonly:
            aliases = [self._uri(video.with_suffix(ext)) for ext in extensions]
            if any(p != row.path for p in self.repo.get_by_paths(aliases)):
                raise _FieldError('scanner.shared_detail_asset')
        covers = _cover_targets(self, nfo) if element == 'cover' else ()
        if any(self.repo.other_video_uses_cover(row.path, self._uri(p), str(p)) for p in covers):
            raise _FieldError('scanner.shared_detail_asset')
        if not nfo.parent.is_dir():
            return
        for neighbor in nfo.parent.iterdir():
            if neighbor == video or neighbor.suffix.lower() not in extensions or not neighbor.is_file():
                continue
            if element == 'samples' or neighbor.stem.casefold() == nfo.stem.casefold():
                raise _FieldError('scanner.shared_detail_asset')
            stem = neighbor.stem.casefold()
            for cover in covers:
                if cover.stem.casefold() in {stem, stem + '-poster', stem + '-fanart', 'cover', 'folder', 'fanart', 'poster'}:
                    raise _FieldError('scanner.shared_detail_asset')

    def apply(self, element, path, card):
        value = _card_value(card, *_FIELD_VALUES[element])
        with _WRITE_LOCK:
            enricher._raise_if_cancelled(self.cancel)
            row = self.repo.get_by_path(path)
            if not row:
                raise _FieldError('samples.error_file_not_found')
            nfo, readonly = self.paths(row, element, card, defer_output=True)
            self._check_ownership(row, element, nfo, readonly)
            new_output = self._uri(nfo.parent) if readonly and not row.output_dir else None
            return publish_field(self, row, element, value, card, nfo, new_output)


def _text(movie, row, element, value, nfo, temp):
    staged = temp / nfo.name
    if nfo.exists():
        copy2(nfo, staged)
    else:
        movie.ensure_nfo(row, staged, asset_path=nfo)
    if element == 'plot':
        rewrite_nfo_plot(staged, new_plot=value, new_original=value, allow_empty_existing=True)
    else:
        if not replace_nfo_tags(str(staged), value):
            raise _FieldError('scanner.tag_source_nfo_failed')
        _, root = parse_nfo(str(staged))
        value = nfo_merged_tags(root)
    return {nfo: staged}, value


def _cover_targets(movie, nfo):
    base = nfo.with_suffix('')
    target = Path(resolve_cover_target(str(base), movie.manager))
    existing = movie.scanner.find_cover_image(str(nfo)) if nfo.parent.is_dir() else None
    if existing and Path(existing).stem == nfo.stem:
        target = nfo.with_suffix('.jpg')
    if movie.manager in STEM_IMAGE_MODES:
        return (target, nfo.with_name(base.name + '-fanart.jpg'), nfo.with_name(base.name + '-poster.jpg'))
    return (target,)


def _cover(movie, row, value, card, nfo, temp, backfill):
    staged = temp / 'cover.jpg'
    staged_nfo = temp / 'cover.nfo'
    if not enricher._write_cover(str(staged_nfo), value, True, True,
                                preview_cover_url=card.get('preview_cover_url', '')):
        raise _FieldError('api.cover_not_found')
    if not enricher._is_valid_sample_file(str(staged)):
        raise _FieldError('api.cover_not_found')
    targets = _cover_targets(movie, nfo)
    files = {targets[0]: staged}
    if len(targets) > 1 and not backfill:
        images = enricher._write_external_images(str(staged_nfo), movie.manager, True,
                                                 number=movie.number, maker=row.maker)
        if not all(images.get(kind) for kind in ('fanart', 'poster')):
            raise _FieldError('api.cover_not_found')
        files[targets[1]] = temp / 'cover-fanart.jpg'
        files[targets[2]] = temp / 'cover-poster.jpg'
    return files, movie._uri(targets[0])


def _samples(movie, value, card, nfo, temp, backfill):
    folder = nfo.parent / 'extrafanart'
    if folder.is_symlink():
        raise _FieldError('samples.error_sample_write_failed')
    result = enricher._write_extrafanart(str(temp / 'video'), value, True, {},
        preview_sample_images=card.get('preview_sample_images'), base_url=card.get('url', ''),
        cancel_event=movie.cancel)
    if not result.uris or (result.failed and not backfill):
        raise _FieldError('samples.error_sample_download_failed')
    images = [Path(uri_to_local_fs_path(uri, {})) for uri in result.uris]
    files = {folder / image.name: image for image in images}
    uris = [movie._uri(path) for path in files]
    if folder.exists() and not backfill:
        for old in movie.scanner._iter_extrafanart_images(folder):
            files.setdefault(old, None)
    return files, uris, result.failed


def publish_field(movie, row, element, value, card, nfo, new_output, *, backfill=False):
    failed = 0
    with TemporaryDirectory() as tempdir:
        temp = Path(tempdir)
        if element in ('plot', 'tags'):
            files, value = _text(movie, row, element, value, nfo, temp)
        elif element == 'cover':
            files, value = _cover(movie, row, value, card, nfo, temp, backfill)
        else:
            files, value, failed = _samples(movie, value, card, nfo, temp, backfill)

        def commit():
            mtime = nfo.stat().st_mtime if element in ('plot', 'tags') else None
            movie.repo.replace_detail_element(row.path, element, value, mtime, new_output)

        _publish(files, temp, movie.cancel, commit)
    if element == 'plot':
        movie.source_plot = value
        movie.plot_targets[str(nfo)] = [row.path]
    elif element == 'tags':
        movie.updated_tag_nfos.add(nfo)
    elif element == 'cover':
        try:
            thumbnail_cache.invalidate(row.path)
        except OSError:
            logger.warning('Thumbnail cache invalidation failed for %s', row.path, exc_info=True)
    if failed:
        raise _PartialSamples(failed)
    return True

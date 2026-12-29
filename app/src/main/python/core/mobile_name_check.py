"""Compare video and directory names with original titles, in any script.

Keep display titles and NFO contents intact. A preview grants no authority to
write a path provided by the caller. Rebuild each selected operation before use.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

from core.atomic_write import atomic_write
from core.config import iter_gallery_sources
from core.multipart_tokens import TECH_LABEL, release_tail
from core.nfo_utils import sanitize_nfo_bytes
from core.path_utils import uri_to_fs_path
from core.rename_combined_plan import (
    build_combined_rename_plan,
    validate_combined_rename_plan,
    _combined_plan_id,
    _combined_plan_summary,
    _mark_combined_conflicts,
)
from core.rename_file_plan import _DirectoryCache
from core.rename_names import (
    SIDECAR_EXTENSIONS,
    _fit_filename_stem,
    _number_pattern,
    _sidecar_matches,
    canonicalize_source_stem,
    multipart_token,
)
from core.scrapers.utils import extract_number, normalize_number_impl
from core.video_extensions import SAFE_PROXY_EXTENSIONS, get_video_extensions

_KANA = re.compile(r'[ぁ-ゖァ-ヺｦ-ﾝ]')
_SAFE_NUMBER = re.compile(r'[A-Z0-9][A-Z0-9_-]{2,39}')
_PART = re.compile(
    rf'(?:{TECH_LABEL})*'
    r'(?P<sep>[-_. ]+| *[\[(【（])(?P<kind>cd|disc|disk|dvd|part|pt|r)[-_. ]?'
    r'(?P<index>[0-9]{1,3}|(?<=part)[a-i])(?P<end>[\])】）]?)'
    rf'(?:{TECH_LABEL})*$',
    re.I,
)
_MAX_NFO = 2 * 1024 * 1024


class CheckError(Exception):
    pass


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _confirmation(number, paths):
    # A new filename, replacement video or changed timestamp invalidates the
    # receipt. Store no title, path or catalogue number in the private file.
    signatures = []
    for path in sorted(paths, key=str):
        stat = path.stat()
        signatures.append((str(path), stat.st_size, stat.st_mtime_ns))
    return _digest([number, signatures])


def confirmations(db):
    try:
        data = json.loads(db.with_suffix('.verified-names.json').read_text('utf-8'))
        if isinstance(data, list):
            return {s for s in data if isinstance(s, str) and re.fullmatch('[0-9a-f]{64}', s)}
    except (ValueError, OSError):
        pass
    return set()


def remember_applied(db, snapshot, selection):
    """Record only confirmed corrections without another local source, after commit."""
    added = set()
    for key in selection:
        row = snapshot['records'][key]
        if row['source'] not in ('manual', 'online'):
            continue
        paths = [Path(v['new_video_path']) for v in snapshot['changes'][key]['videos']]
        # Only suppress a stale local suggestion while both the renamed files
        # and their original-title evidence are unchanged.
        added.add(_digest([_confirmation(row['number'], paths), row['evidence']]))
    if added:
        with atomic_write(db.with_suffix('.verified-names.json'), mode='w', encoding='utf-8') as fp:
            json.dump(sorted(confirmations(db) | added), fp)


def _number(text):
    raw = extract_number(str(text or '') + '.mp4')
    result = normalize_number_impl(raw) if raw else ''
    return result if _SAFE_NUMBER.fullmatch(result) else ''


def _title(value, number):
    value = str(value or '').strip()
    if not value or len(value) > 1000 or '://' in value:
        return ''
    declared = _number(value)
    if declared and declared != number:
        return ''
    leading = _number_pattern(number).match(value.lstrip('[【('))
    if leading:
        value = value.lstrip('[【(')[leading.end() :].lstrip(']】) -_　')
    value = ''.join(c for c in value if unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    return value.strip(' .-_')


def remote_title(metadata, number):
    """Require the same catalogue ID and evidence of an original title."""
    if not isinstance(metadata, dict):
        return ''
    if normalize_number_impl(str(metadata.get('number') or '').strip()) != number:
        return ''
    for field in ('original_title', 'originaltitle', 'title'):
        raw = metadata.get(field)
        if not isinstance(raw, str):
            continue
        value = _title(raw, number)
        if value and any(c.isalnum() for c in value) and (field != 'title' or _KANA.search(value)):
            return value
    return ''


def _nfo(path, entries, single, *, fields=None):
    matches = [
        p for p in entries if p.suffix.lower() == '.nfo' and p.stem.casefold() == path.stem.casefold()
    ]
    if not matches and single:
        matches = [p for p in entries if p.name.lower() == 'movie.nfo']
    if not matches and single:
        # If the video alone was renamed, its NFO can still have the original
        # filename. Require an unambiguous number inside the sidecar itself.
        nf = [p for p in entries if p.suffix.lower() == '.nfo']
        if len(nf) == 1 and _number(path.stem) and _number(nf[0].stem) in ('', _number(path.stem)):
            matches = nf
    if not matches:
        return '', '', '', ''
    if len(matches) != 1 or matches[0].is_symlink() or not matches[0].is_file():
        raise CheckError('nfo')
    with matches[0].open('rb') as f:
        raw = f.read(_MAX_NFO + 1)
    if len(raw) > _MAX_NFO or b'<!DOCTYPE' in raw.upper():
        raise CheckError('nfo')
    try:
        node = ET.fromstring(sanitize_nfo_bytes(raw))
    except (ET.ParseError, ValueError, LookupError):
        raise CheckError('nfo') from None
    number = node.findtext('num') or node.findtext('id') or ''
    if node.tag != 'movie' or len(node.findall('originaltitle')) > 1:
        raise CheckError('nfo')
    if (
        matches[0].stem.casefold() != path.stem.casefold()
        and matches[0].name.lower() != 'movie.nfo'
        and not number.strip()
    ):
        return '', '', '', ''
    if fields is not None:
        fields['tags'] = any((item.text or '').strip() for key in ('tag', 'genre')
                             for item in node.findall(key))
    return (
        number,
        node.findtext('originaltitle') or '',
        hashlib.sha256(raw).hexdigest(),
        str(matches[0]),
    )


def _unique(values, error):
    choices = {v for v in values if v}
    if len(choices) > 1:
        raise CheckError(error)
    return next(iter(choices), '')


def _part(stem):
    """Keep the spelling, separator and zero padding of an external part marker."""
    match = _PART.search(stem)
    if not match:
        return None, release_tail(stem)
    end = {'[': ']', '(': ')', '【': '】', '（': '）'}.get(match['sep'][-1], '')
    raw = match['index'].lower()
    if match['kind'].lower() == 'r' and not re.fullmatch(r'0?[1-9]', raw):
        return None, ''
    index = int(raw) if raw.isdigit() else ord(raw) - ord('a') + 1
    if end != match['end'] or not index:
        raise CheckError('shared')
    return (match['kind'].lower(), index), match.group()


def _suffixes(paths, folder, canonical):
    parts = [_part(p.stem) for p in paths]
    if len(parts) > 1:
        numbers = [key for key, _ in parts]
        if not all(numbers) or len({k[0] for k in numbers}) != 1 or len(set(numbers)) != len(parts):
            raise CheckError('shared')
    official, official_tail = _part(canonical)
    # A title like "春の旅 Part2" is already complete. Distinguish its own
    # suffix from a second, file-specific disc number.
    if len(parts) == 1 and parts[0][0] == official and (official or parts[0][1] == official_tail):
        parts[0] = None, ''
    for p, (_, suffix) in zip(paths, parts):
        token = multipart_token(p.name)
        if token and not suffix and token != multipart_token(canonical + '.mp4'):
            raise CheckError('shared')
    folder_id, folder_tail = _part(folder.name) if folder else (None, '')
    if folder_id == official and (official or folder_tail == official_tail):
        folder_tail = ''
    elif folder_id and (len(parts) != 1 or parts[0][0] != folder_id):
        raise CheckError('shared')
    return [tail for _, tail in parts], folder_tail


def _in_scope(path, roots):
    if not path.is_absolute() or '..' in path.parts:
        return False
    if not any(path.is_relative_to(root) for root in roots):
        return False
    return path.resolve(strict=True) == path and path.is_file() and not path.is_symlink()


def _inspect(
    rows,
    paths,
    roots,
    readonly,
    config,
    info,
    suggestions,
    verified,
    directories,
    online,
    *,
    repairs,
    catalog_only=False,
    cached_title=None,
):
    suggested = suggestions.get(info['key'])
    folder = paths[0].parent
    root_file = folder in roots
    if not all(_in_scope(p, roots) for p in paths):
        raise CheckError('location')
    if not root_file and any(s.is_relative_to(folder) for s in roots):
        raise CheckError('location')
    if root_file:
        entries = directories.sidecar_paths(folder, paths[0].stem)
    else:
        known = set(paths)
        types = SAFE_PROXY_EXTENSIONS | set(get_video_extensions(config))
        entries = []
        with os.scandir(folder) as children:
            for child in children:
                p = Path(child.path)
                if child.is_symlink() or (p.suffix.lower() in types and p not in known):
                    raise CheckError('shared')
                if child.is_dir(follow_symlinks=False) and p.name.lower() not in (
                    'extrafanart',
                    'extrathumbs',
                    '.actors',
                    'actors',
                ):
                    raise CheckError('shared')
                if p.name.lower().endswith(('.part', '.crdownload', '.aria2', '.download')):
                    raise CheckError('busy')
                entries.append(p)
        entries.sort(key=lambda p: p.name)
    if len(rows) > 1 and not all(_PART.search(p.stem) for p in paths):
        raise CheckError('shared')
    folder_number = _number(folder.name) if not root_file else ''
    file_numbers = [_number(p.stem) for p in paths]
    details = []
    broken_nfo = False
    for p in paths:
        try:
            details.append(_nfo(p, entries, len(rows) == 1 and not root_file))
        except CheckError:
            # An unreadable sidecar must not prevent a read-only comparison
            # of an otherwise unambiguous number. Never rename it automatically.
            details.append(('', '', '', ''))
            broken_nfo = True
    codes = [folder_number, *file_numbers]
    evidence_by_source = {'folder': [folder_number], 'file': file_numbers, 'catalog': [], 'nfo': []}
    invalid_number = False
    for v, (n, _, _, _) in zip(rows, details):
        for field, raw in (('catalog', v.number), ('nfo', n)):
            if raw:
                value = normalize_number_impl(str(raw).strip())
                if not _SAFE_NUMBER.fullmatch(value):
                    invalid_number = True
                    continue
                evidence_by_source[field].append(value)
                invalid_number |= value != _number(value)
                codes.append(value)
    if invalid_number or len(set(filter(None, codes))) > 1:
        # Never send the raw contents of malformed NFO fields to the UI.
        info['number_evidence'] = {
            field: ' / '.join(dict.fromkeys(filter(None, values)))
            for field, values in evidence_by_source.items() if any(values)
        }
        raise CheckError('number')
    number = _unique(codes, 'number')
    if not number or not all(
        code or n or v.number for code, (n, _, _, _), v in zip(file_numbers, details, rows)
    ):
        raise CheckError('number')
    info['number'] = number
    info['_candidate'] = number
    if catalog_only:
        # Before a network query revalidate the scope, sidecars and identifiers
        # but defer the expensive rename simulation until the actual preview.
        return None
    if online and 'numbers' in online and number not in online['numbers']:
        return None

    # A translated <title>, a plausible-looking Japanese filename or an
    # identically named folder is never proof of the original title.
    evidence = _digest(sorted((d[2], v.original_title or '') for d, v in zip(details, rows)))
    confirmed = False
    if online is None and verified and not suggested:
        signature = _confirmation(number, paths)
        confirmed = _digest([signature, evidence]) in verified
    try:
        if broken_nfo:
            raise CheckError('nfo')
        original = _unique([_title(d[1], number) for d in details], 'nfo')
        if not original and any(d[1].strip() for d in details):
            raise CheckError('nfo')
        local_title = original or _unique([_title(v.original_title, number) for v in rows], 'nfo')
        local_source = 'nfo' if original else 'library'
    except CheckError:
        if online is None:
            raise
        local_title = local_source = ''

    if online is not None:
        answer = online['answers'].get(number, {})
        if not answer.get('title'):
            info.update(status='missing', reason=answer.get('reason', 'not_checked'))
            return None
        title, origin = answer['title'], 'online'
        info['provider'] = answer['provider']
        info['cached'] = bool(answer.get('cached'))
    else:
        title, origin = local_title, local_source
        if not title and not suggested and verified and signature in verified:
            confirmed = True  # Compatibility with earlier manual confirmations.

    def stamp():
        checks = []
        for p in entries:
            st = p.lstat()
            checks.append((p.name, st.st_size, st.st_mtime_ns, st.st_ino))
        return _digest(
            [
                checks,
                details,
                [
                    (
                        v.path,
                        v.number,
                        v.title,
                        v.original_title,
                        v.size_bytes,
                        v.cover_path,
                        v.sample_images,
                    )
                    for v in rows
                ],
            ]
        )

    if not title:
        info['stamp'] = stamp()
        if not suggested and cached_title:
            # Bind a fallback to this exact reviewed row. A subsequent apply
            # rechecks the same evidence, never a later remote/cache response.
            hit = cached_title(number)
            if hit:
                suggested = dict(hit, number=number, source='online', stamp=info['stamp'])
                if not confirmed:
                    suggestions[info['key']] = suggested
        if not suggested:
            if confirmed:
                return None
            if readonly:
                raise CheckError('readonly')
            info.update(
                status='missing',
                reason='empty_original' if any(d[2] for d in details) else 'no_original',
            )
            return None
        if suggested['number'] != number or suggested['stamp'] != info['stamp']:
            raise CheckError('changed')
        title, origin = suggested['title'], suggested['source']
        if suggested.get('provider'):
            info['provider'] = suggested['provider']
            info['cached'] = bool(suggested.get('cached'))

    canonical, _, _ = canonicalize_source_stem(number, title)
    if not canonical or not canonical.startswith(number + ' '):
        raise CheckError('number')
    if confirmed:
        # The receipt may reflect a manual correction different from an
        # older online hit. Do not propose that hit as an NFO repair.
        if any(p.stem not in (canonical, canonical + _part(p.stem)[1]) for p in paths):
            return None
    if root_file:
        extensions = SAFE_PROXY_EXTENSIONS | set(get_video_extensions(config))
        same_stem = any(
            p != paths[0] and p.stem.casefold() == paths[0].stem.casefold()
            and p.suffix.lower() in extensions for p in entries
        )
        if same_stem:
            raise CheckError('shared')
    if not readonly and not broken_nfo:
        for v, p, detail in zip(rows, paths, details):
            if detail[1].strip() and Path(detail[3]).stem.casefold() == p.stem.casefold():
                continue
            if root_file and not detail[3] and (
                any(n.suffix.lower() == '.nfo' for n in directories.repair_paths(folder, number))
                or directories.sidecar_paths(folder, 'movie.nfo')
            ):
                continue
            from core.mobile_nfo_repair import candidate
            operation = candidate(v, p, detail, info, title, origin, entries, root_file)
            if operation:
                repairs[operation['public']['key']] = operation
    if confirmed:
        return None
    info.update(original_name=canonical, source=origin)
    if online is not None and local_title:
        local = canonicalize_source_stem(number, local_title)[0]
        if local and local != canonical:
            info.update(local_name=local, local_source=local_source)
    if broken_nfo:
        raise CheckError('nfo')
    tails, folder_tail = _suffixes(paths, None if root_file else folder, canonical)
    # The file needs room for its extension, part marker and longest sidecar.
    # A folder can contain a longer prefix, including the full original.
    budget = len(folder_tail.encode('utf-8'))
    extensions = SAFE_PROXY_EXTENSIONS | set(get_video_extensions(config))
    video_stems = {p.stem for p in entries if p.suffix.lower() in extensions}
    for p, tail in zip(paths, tails):
        for sibling in entries:
            if sibling == p or (
                sibling.suffix.lower() in SIDECAR_EXTENSIONS
                and _sidecar_matches(p.stem, sibling.name, video_stems=video_stems)
            ):
                suffix = sibling.name[len(p.stem) :]
                budget = max(budget, len((tail + suffix).encode('utf-8')))
    base = _fit_filename_stem(canonical, budget)
    max_folder = _fit_filename_stem(canonical, len(folder_tail.encode('utf-8')))
    if not base or not max_folder or not base.startswith(number + ' ') or base == number + ' …':
        raise CheckError('length')

    # Compare the actual components, without stripping punctuation or treating
    # two unrelated titles with kana as equivalent. Keep a valid full title
    # even when another component has a smaller byte budget.
    stems = {}
    for v, p, tail in zip(rows, paths, tails):
        stems[v.path] = p.stem if p.stem == canonical + tail else base + tail
    directory = not root_file and folder.name not in (base + folder_tail, max_folder + folder_tail)
    files = any(stems[v.path] != p.stem for v, p in zip(rows, paths))
    info['limited'] = base != canonical
    if not files and not directory:
        if info['limited']:
            info.update(status='limited', reason='at_limit')
        elif online is not None or info.get('cached'):
            info['status'] = 'matched'
        return None
    if readonly:
        raise CheckError('readonly')
    if 'stamp' not in info:
        info['stamp'] = stamp()
    if origin in ('manual', 'online'):
        info['evidence'] = evidence
    # For a newly corrected pair keep the same stem where possible. Never
    # shorten an already valid directory just to make room for a file suffix.
    folder_names = {v.path: base + folder_tail for v in rows} if directory else {}
    if not root_file:
        directories.remember_listing(folder, entries)
    result = build_combined_rename_plan(
        rows,
        source_id='original_names',
        source_roots=[str(folder if root_file else folder.parent)],
        stem_overrides=stems,
        folder_names=folder_names,
        directory_cache=directories,
        config=config,
        path_mappings=config.get('gallery', {}).get('path_mappings') or {},
    )
    if len(result['items']) != 1:
        raise CheckError('shared')
    change = result['items'][0]
    if change['status'] == 'unchanged':
        return None
    if (
        change['status'] != 'ready'
        or change.get('move_files')
        or any(v.get('title_update') or v.get('nfo_create') for v in change['videos'])
    ):
        raise CheckError('collision')
    for v in change['videos']:
        for op in v['operations']:
            if Path(op['old_path']).is_symlink() or os.path.lexists(op['new_path']):
                raise CheckError('collision')
    if directory and os.path.lexists(change['new_folder_path']):
        raise CheckError('collision')
    info.update(
        source=origin,
        status='ready',
        reason='',
        new_folder=change['new_name'],
        files=[dict(old=v['old_name'], new=v['new_name']) for v in change['videos']],
        companions=sum(op['kind'] != 'video' for v in change['videos'] for op in v['operations']),
    )
    return change


def gallery_scope(config):
    roots, readonly = [], []
    gallery = config.get('gallery') or {}
    for s in iter_gallery_sources(gallery):
        root = Path(uri_to_fs_path(s.path))
        if not root.is_absolute():
            continue
        roots.append(root)
        if s.readonly:
            readonly.append(root)
    return tuple(roots), tuple(readonly)


def preview(
    videos, config, suggestions=None, *, verified=None, refresh=None, online=None, catalog_only=False,
    cached_title=None,
):
    suggestions = dict(suggestions or {})
    verified = verified or set()
    checked = 0
    gallery = config.get('gallery') or {}
    scope = gallery_scope(config)
    roots, readonly = scope
    groups = defaultdict(list)
    for row in videos:
        p = Path(uri_to_fs_path(row.path))
        if not any(p.is_relative_to(r) for r in roots):
            continue
        checked += 1
        groups[p if p.parent in roots else p.parent].append((p, row))
    records, changes, directories = {}, {}, _DirectoryCache()
    repairs = {}
    if refresh:
        repairs = {k: v for k, v in refresh[0]['repairs'].items() if v['group'] != refresh[1]}
    catalog = {}
    if refresh and refresh[0]['scope'] != scope:
        raise CheckError('changed')
    for group in groups.values():
        group.sort(key=lambda pair: pair[0].name)
        paths, rows = zip(*group)
        folder = paths[0].parent
        k = _digest([v.path for v in rows])[:32]
        if refresh and refresh[1] != k:
            # A lookup revisits only the selected title. Keep other rows of
            # the preview and recheck collisions without changing the old plan.
            prior = refresh[0]
            if k in prior['catalog']:
                catalog[k] = prior['catalog'][k]
            if k in prior['records']:
                records[k] = prior['records'][k].copy()
            if k in prior['changes']:
                changes[k] = deepcopy(prior['changes'][k])
            continue
        info = dict(
            key=k,
            number=_number(paths[0].stem),
            source='',
            reason='',
            status='unchanged',
            original_name='',
            limited=False,
            old_folder=folder.name,
            new_folder=folder.name,
            files=[dict(old=p.name, new=p.name) for p in paths],
            companions=0,
        )
        try:
            read_only = any(folder.is_relative_to(r) for r in readonly)
            change = _inspect(
                rows,
                paths,
                roots,
                read_only,
                config,
                info,
                suggestions,
                verified,
                directories,
                online,
                repairs=repairs,
                catalog_only=catalog_only,
                cached_title=cached_title,
            )
            if change:
                changes[k] = change
        except (CheckError, OSError, RuntimeError, ValueError) as exc:
            info.update(status='blocked', reason=str(exc) if isinstance(exc, CheckError) else 'location')
        if '_candidate' in info:
            catalog[k] = info.pop('_candidate')
        if info['status'] != 'unchanged':
            records[k] = info
    # Detect duplicate targets across the entire preview, even for a subset.
    _mark_combined_conflicts(list(changes.values()))
    for k, item in list(changes.items()):
        if item['status'] != 'ready':
            records[k].update(status='blocked', reason='collision')
            del changes[k]
    return dict(
        plan_id=uuid.uuid4().hex,
        checked=checked,
        catalog=catalog,
        online=online,
        records=records,
        changes=changes,
        repairs=repairs,
        suggestions=suggestions,
        verified=verified,
        scope=scope,
        mappings=gallery.get('path_mappings') or {},
    )


def missing_numbers(snapshot):
    return {
        row['number'] for row in snapshot['records'].values()
        if row['status'] == 'missing' and row['reason'] in ('empty_original', 'no_original')
    }


def public(snapshot):
    numbers = set(snapshot['catalog'].values())
    online = snapshot['online']
    report = {}
    if online is not None:
        report['online'] = online['stats']
        report['retry_count'] = sum(
            not online['answers'].get(n, {}).get('title') for n in numbers & online.get('numbers', numbers)
        )
    return dict(
        success=True,
        plan_id=snapshot['plan_id'],
        checked=snapshot['checked'],
        catalog_count=len(numbers),
        missing_count=len(missing_numbers(snapshot)),
        nfo_repairs=[item['public'] for item in snapshot['repairs'].values()],
        items=[
            {k: v for k, v in row.items() if k not in ('stamp', 'evidence')}
            for row in snapshot['records'].values()
        ],
        **report,
    )


def _verify_selection(snapshot, current, selection, status):
    if not selection or len(set(selection)) != len(selection) or len(selection) > 500:
        raise CheckError('selection')
    for key in selection:
        record = snapshot['records'].get(key)
        if not record or record['status'] != status:
            raise CheckError('selection')
        if current['records'].get(key) != record or snapshot['mappings'] != current['mappings']:
            raise CheckError('changed')


def lookup(snapshot, videos, config, selection, search, manual=None):
    # Only numbers bound to a matching local row can be sent to a provider.
    if len(selection) != 1 or snapshot['online'] is not None:
        raise CheckError('selection')
    key = selection[0]
    current = preview(
        videos, config, snapshot['suggestions'], verified=snapshot['verified'], refresh=(snapshot, key)
    )
    prior = snapshot['records'].get(key, {})
    # A user may replace a cached suggestion with a manual or newly fetched
    # title. Never allow a lookup to override a real local title or a block.
    status = 'missing'
    if prior.get('cached') and prior.get('status') in ('ready', 'matched', 'limited'):
        status = prior['status']
    _verify_selection(snapshot, current, selection, status)
    row = current['records'][key]
    number = row['number']
    provider = ''
    cached = False
    if manual is not None:
        title = _title(manual, number)
        if not title or not any(c.isalnum() for c in title):
            raise CheckError('invalid')
    else:
        answer = search(number)
        if answer.get('reason') in ('offline', 'version_rejected'):
            raise CheckError(answer['reason'])
        title = answer.get('title')
        if not title:
            if prior.get('cached'):
                raise CheckError('notFound')
            return current
        provider = answer['provider']
        cached = bool(answer.get('cached'))
    current['suggestions'][key] = dict(
        number=number,
        title=title,
        stamp=row['stamp'],
        source='manual' if manual is not None else 'online',
        provider=provider,
        cached=cached,
    )
    return preview(
        videos, config, current['suggestions'], verified=snapshot['verified'], refresh=(current, key)
    )


def checked_plan(snapshot, videos, config, selection):
    current = preview(
        videos, config, snapshot['suggestions'], verified=snapshot['verified'], online=snapshot['online']
    )
    _verify_selection(snapshot, current, selection, 'ready')
    items = [current['changes'][k] for k in selection]
    if _combined_plan_id(items, 'original_names') != _combined_plan_id(
        [snapshot['changes'][k] for k in selection], 'original_names'
    ):
        raise CheckError('changed')
    plan = dict(
        plan_id=snapshot['plan_id'],
        items=items,
        summary=_combined_plan_summary(items, []),
        path_mappings=current['mappings'],
        source='original_names',
    )
    if not validate_combined_rename_plan(plan):
        raise CheckError('changed')
    return plan


def file_edit_plan(repo, config, file_path, name, rename_folder=False):
    """Build a names-only plan for one local edition. Never trust client paths as targets."""
    from core.mobile_download import MAX_DOWNLOAD_STEM_BYTES, safe_stem, DownloadError
    from core.multipart_group import logical_video_groups
    from core.nfo_locator import locate_nfo_for_video

    row = repo.get_by_path(file_path)
    roots, readonly = gallery_scope(config)
    if not row or not roots:
        raise CheckError('location')
    original = Path(uri_to_fs_path(file_path))
    folder = original.parent
    if not _in_scope(original, roots):
        raise CheckError('location')
    if any(original.is_relative_to(r) for r in readonly) or row.output_dir:
        raise CheckError('readonly')
    if rename_folder and any(r.is_relative_to(folder) for r in roots):
        raise CheckError('location')
    if not name or len(name.encode('utf8')) > MAX_DOWNLOAD_STEM_BYTES:
        raise CheckError('length')
    try:
        if name != safe_stem(name):
            raise CheckError('invalid')
    except DownloadError as exc:
        raise CheckError('invalid') from exc
    number = normalize_number_impl(row.number) if row.number else _number(original.stem)
    requested = _number(name)
    if number and requested and number != requested:
        raise CheckError('number')
    mappings = (config.get('gallery') or {}).get('path_mappings') or {}
    extensions = SAFE_PROXY_EXTENSIONS | set(get_video_extensions(config))
    children = list(folder.iterdir())
    physical = {p for p in children if p.suffix.lower() in extensions and p.is_file()}
    if original not in physical:
        raise CheckError('location')
    # Include the full physical multipart group, but never a different edition.
    from core.path_utils import to_file_uri
    peers = repo.get_by_paths([to_file_uri(str(p), mappings) for p in physical])
    group = next((g for g in logical_video_groups(list(peers.values()), mappings)
                  if any(member.path == row.path for member in g.members)), None)
    if not group:
        raise CheckError('location')
    rows = sorted(group.members, key=lambda v: v.path)
    paths = [Path(uri_to_fs_path(v.path)) for v in rows]
    if any(not _in_scope(p, roots) or p.parent != folder for p in paths):
        raise CheckError('location')
    if any(v.output_dir for v in rows):
        raise CheckError('readonly')
    if rename_folder and physical != set(paths):
        raise CheckError('shared')
    for p in children:
        if p.is_symlink() and (rename_folder or any(p.name.startswith(q.stem) for q in paths)):
            raise CheckError('shared')
        if rename_folder and p.is_dir() and p.name.lower() not in (
                'extrafanart', 'extrathumbs', '.actors', 'actors'):
            raise CheckError('shared')
        if rename_folder and p.suffix.lower() in ('.part', '.crdownload', '.aria2', '.download'):
            raise CheckError('busy')
    if rename_folder:
        # Do not move stale, indexed neighbors with a directory implicitly.
        if any(v.path not in peers and Path(uri_to_fs_path(v.path)).is_relative_to(folder)
               for v in repo.get_all()):
            raise CheckError('shared')
    if any(p.stem.casefold() in {q.stem.casefold() for q in paths} for p in physical.difference(paths)):
        raise CheckError('shared')
    # The editor can be prefilled from a part name. Do not append its CD1 to every part.
    selected_token, _ = _part(original.stem)
    incoming, tail = _part(name)
    if selected_token and incoming:
        if selected_token != incoming:
            raise CheckError('shared')
        if len(rows) > 1:
            name = name[:-len(tail)].rstrip()
    if not name:
        raise CheckError('invalid')
    suffixes, folder_tail = _suffixes(paths, folder if rename_folder else None, name)
    stems = {v.path: name + suffix for v, suffix in zip(rows, suffixes)}
    if any(len(s.encode('utf8')) > MAX_DOWNLOAD_STEM_BYTES for s in stems.values()):
        raise CheckError('length')
    folder_names = {v.path: name + folder_tail for v in rows} if rename_folder else {}
    plan = build_combined_rename_plan(
        rows, source_id='manual_file', source_roots=[str(folder.parent if rename_folder else folder)],
        stem_overrides=stems, folder_names=folder_names, config=config, path_mappings=mappings,
    )
    if len(plan['items']) != 1:
        raise CheckError('shared')
    item = plan['items'][0]
    if item['status'] == 'unchanged':
        raise CheckError('unchanged')
    if item['status'] != 'ready' or item.get('move_files') or not validate_combined_rename_plan(plan):
        raise CheckError('collision')
    if item['folder_action'] == 'rename' and os.path.lexists(item['new_folder_path']):
        raise CheckError('collision')
    files, stamps, companions = [], [], []
    def stamp(p):
        st = p.stat()
        return [str(p), st.st_size, st.st_mtime_ns, st.st_ino]
    for part in item['videos']:
        old, new = Path(part['old_video_path']), Path(part['new_video_path'])
        v = peers[part['db_old_uri']]
        if old not in paths or new.stem != stems[v.path] or old.suffix != new.suffix:
            raise CheckError('length')
        if part.get('title_update') or part.get('nfo_create') or (new != old and os.path.lexists(new)):
            raise CheckError('collision')
        located, problem = locate_nfo_for_video(v, config, mappings, repo=repo)
        if problem and problem != 'no_nfo':
            raise CheckError('shared')
        if not located and not v.original_title and v.title == old.stem:
            part['filename_title'] = new.stem
        if not v.number and requested:
            part['filename_number'] = requested
        stamps.append([v.id, v.title, v.original_title, v.number, stamp(old)])
        files.append(dict(old=old.name, new=new.name))
        for op in part['operations']:
            before = Path(op['old_path'])
            if before.is_symlink() or os.path.lexists(op['new_path']):
                raise CheckError('collision')
            if op['kind'] != 'video':
                stamps.append(stamp(before))
                companions.append(dict(old=before.name, new=Path(op['new_path']).name))
    if rename_folder:
        stamps.append(sorted(p.name for p in children))
    signature = _digest([plan['plan_id'], stamps, mappings])
    summary = dict(old_folder=folder.name, new_folder=item['new_name'], files=files,
                   companions=len(companions), sidecars=companions)
    return plan, signature, summary

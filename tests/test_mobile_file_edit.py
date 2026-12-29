"""Personal file names stay local. Only a fresh, previously reviewed plan may run."""
import pytest

from core.path_utils import to_file_uri
from test_mobile_names import library  # noqa: F401


def preview(post, movie, stem, folder=False):
    return post('file-preview', file_path=to_file_uri(str(movie)), title=stem, rename_folder=folder)


def apply(post, report):
    return post('file-apply', plan_id=report['plan_id'], confirmed=True)


def test_download_folder_correction_carries_its_sidecars_and_identity(library):
    root, repo, add, calls, post, _ = library
    old = add('ABC-123 途中', db_original='原名', display='编辑过的片名')
    uri = to_file_uri(str(old))
    original = repo.get_by_path(uri)
    nfo = old.with_suffix('.nfo').read_bytes()
    name = 'ABC-123 完整的影片名称'
    plan = preview(post, old, name, True)
    assert plan['success'] and plan['new_folder'] == name
    assert plan['files'] == [{'old': old.name, 'new': name+'.mp4'}]
    assert plan['companions'] == 3 and old.exists()
    assert not post('file-apply', plan_id=plan['plan_id'])['success']
    result = apply(post, plan)
    updated = root / name / (name + '.mp4')
    new = to_file_uri(str(updated))
    assert result['success'] and result['paths'] == {uri: new}
    assert not old.exists() and updated.read_bytes() == b'video'
    assert updated.with_suffix('.nfo').read_bytes() == nfo
    assert updated.with_suffix('.zh.srt').read_bytes() == b'subtitle'
    row = repo.get_by_path(new)
    assert row.id == original.id and row.cover_path.endswith('-poster.jpg')
    assert (row.title, row.original_title, row.tags) == ('编辑过的片名', '原名', original.tags)
    assert not calls and not apply(post, plan)['success']


def test_unindexed_number_free_transfer_has_editable_name_and_safe_second_edit(library):
    root, repo, add, calls, post, _ = library
    old = add('剪辑', original=None, display='剪辑', number='')
    target = old.with_name('ABC-123 完整版.mp4')
    result = apply(post, preview(post, old, target.stem))
    assert result['success'] and target.exists()
    row = repo.get_by_path(to_file_uri(str(target)))
    assert row.title == target.stem and row.number == 'ABC-123'
    assert apply(post, preview(post, target, 'ABC-123 第二次修改'))['success']
    assert target.with_name('ABC-123 第二次修改.mp4').exists() and not calls
    assert not list(root.rglob('*.nfo'))


def test_multi_movie_directory_file_only_and_collision_protection(library):
    root, repo, add, calls, post, _ = library
    old = add('ABC-123 显示不全', folder='collection')
    other = add('XYZ-221 其他影片', folder='collection', number='XYZ-221')
    assert preview(post, old, 'ABC-123 Full', True)['error'] == 'shared'
    plan = preview(post, old, 'ABC-123 Full')
    occupied = old.with_name('ABC-123 Full.nfo')
    occupied.write_bytes(b'other owner')
    assert not apply(post, plan)['success']
    assert old.exists() and occupied.read_bytes() == b'other owner'
    assert apply(post, preview(post, old, 'ABC-123 Longer'))['success']
    assert other.exists() and old.with_name('ABC-123 Longer.mp4').exists()
    assert not calls


def test_plan_rejects_stale_file_and_readonly_library(library):
    root, repo, add, calls, post, config = library
    old = add()
    plan = preview(post, old, 'ABC-123 当日', True)
    old.write_bytes(b'older')
    assert not apply(post, plan)['success'] and old.exists()
    config['gallery']['directories'] = [{'path': str(root), 'readonly': True}]
    assert not preview(post, old, 'ABC-123 当日')['success']


@pytest.mark.parametrize('stem', ['../out', 'a/b', 'a\\b', '...', '.nomedia', 'ABC-123 '+'你'*83, 'XXX-456 mismatched'])
def test_invalid_name_never_publishes(library, stem):
    root, repo, add, calls, post, config = library
    old = add()
    assert not preview(post, old, stem)['success']
    assert old.exists()


def test_repair_keeps_multiple_parts_together(library):
    root, repo, add, calls, post, _ = library
    old = add('ABC-123 test-CD1', folder='ABC-123 test')
    second = add('ABC-123 test-CD2', folder=old.parent.name)
    name = 'ABC-123 完整'
    plan = preview(post, old, name, True)
    assert plan['success'] and len(plan['files']) == 2
    assert apply(post, plan)['success']
    assert not second.exists()
    for suffix in ['-CD1', '-CD2']:
        assert (root / name / (name+suffix+'.mp4')).read_bytes() == b'video'


def test_no_unexpected_inclusion_when_folder_or_sidecar_changes(library):
    root, repo, add, calls, post, _ = library
    old = add()
    plan = preview(post, old, 'ABC-123 完整', True)
    (old.parent/'other.mp4').write_bytes(b'not indexed')
    assert not apply(post, plan)['success'] and old.exists()


def test_reversible_db_failure_and_direct_root_edit(library, monkeypatch):
    root, repo, add, calls, post, _ = library
    old = add(folder='.')
    assert not preview(post, old, 'ABC-123 1', True)['success']
    plan = preview(post, old, 'ABC-123 1')
    assert plan['success'] and plan['new_folder'] == root.name
    monkeypatch.setattr(type(repo), 'apply_rename_batch', lambda *args, **kwargs: False)
    assert not apply(post, plan)['success']
    assert old.exists() and old.with_suffix('.nfo').exists()
    assert not old.with_name('ABC-123 1.mp4').exists()


def test_r110_truncation_can_be_repaired_without_reimporting(library, monkeypatch):
    """Old download name and implicit second title, followed by an SD card sidecar."""
    import threading
    import xml.etree.ElementTree as ET
    from core import element_backfill
    from core.title_writeback import apply_title_writeback
    from core.gallery_scanner import VideoScanner

    root, repo, add, calls, post, config = library
    original = '海の向こう' * 12 + ' 完結'
    full = 'ABC-123 ' + original
    cutoff = full.encode('utf8')[:180].decode('utf8', 'ignore')
    assert cutoff != full and len(full.encode('utf8')) <= 242
    old = add(cutoff, original=cutoff, display='My display', db_original=cutoff)
    uri = to_file_uri(str(old))
    row = repo.get_by_path(uri)
    saved = apply_title_writeback(repo, row, 'My display', original, config, {})
    assert saved['success'] and old.is_file()
    monkeypatch.setattr(element_backfill, 'search_jav_single_source', lambda number, source, **kw: {
        'number': number, 'source': source, 'actors': ['Artist'], 'maker': 'Test producer',
        'director': 'Director', 'series': 'Collection', 'label': 'Label', '_summary': 'New plot',
        'title': 'Unused', 'tags': ['Unwanted'],
    })
    result = list(element_backfill.backfill_events(repo.db_path, config, {'plot': 'jav321'},
                                                   threading.Event(), include_details=True))[-1]
    assert result['summary']['details_count'] == 1
    review = preview(post, old, full, True)
    assert review['success'] and old.exists()
    assert apply(post, review)['success']
    target = root / full / (full + '.mp4')
    new = to_file_uri(str(target))
    updated = repo.get_by_path(new)
    assert (updated.id, updated.title, updated.original_title) == (row.id, 'My display', original)
    assert updated.actresses == ['Artist'] and updated.tags == ['收藏']
    assert not repo.get_by_path(uri) and not calls
    sidecar = ET.parse(target.with_suffix('.nfo'))
    assert sidecar.findtext('originaltitle') == original and sidecar.findtext('tag') == '自定'
    assert target.read_bytes() == b'video' and target.with_suffix('.zh.srt').read_bytes() == b'subtitle'
    rescanned = VideoScanner().scan_file(str(target))
    assert rescanned.originaltitle == original and rescanned.actor == 'Artist'

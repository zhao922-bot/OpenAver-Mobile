"""The original-name check compares every video without translating or guessing titles."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.database import Video, VideoRepository, connection
from core.path_utils import to_file_uri
from core import mobile_download
from web.routers import scanner


@pytest.fixture
def library(tmp_path, monkeypatch):
    from core import mobile_name_online as online

    monkeypatch.setattr(online, 'providers', lambda: ('javbus', 'javdb'))
    root = tmp_path / 'Movies'
    root.mkdir()
    db = tmp_path / 'videos.db'
    connection.init_db(db)
    repo = VideoRepository(db)
    config = {'gallery': {'directories': [str(root)]}}

    def add(
        stem='ABC-123 中文译名',
        *,
        folder=None,
        number='ABC-123',
        original='海の約束',
        db_original='',
        display='中文译名',
        nfo_number=None,
        ext='.mp4',
    ):
        d = root / (folder or stem)
        d.mkdir(exist_ok=True)
        p = d / (stem + ext)
        p.write_bytes(b'video')
        cover = d / (stem + '-poster.jpg')
        cover.write_bytes(b'cover')
        p.with_suffix('.zh.srt').write_bytes(b'subtitle')
        if original is not None:
            p.with_suffix('.nfo').write_text(
                f'<movie><num>{nfo_number or number}</num><title>{display}</title>'
                f'<originaltitle>{original}</originaltitle><tag>自定</tag></movie>',
                encoding='utf8',
            )
        repo.upsert(
            Video(
                path=to_file_uri(str(p)),
                number=number,
                title=display,
                original_title=db_original,
                cover_path=to_file_uri(str(cover)),
                size_bytes=5,
                tags=['收藏'],
            )
        )
        return p

    calls = []

    def lookup(number, **kwargs):
        calls.append(number)
        return {'number': number, 'title': number + ' 春の風', 'source': 'fixture'}

    monkeypatch.setattr(scanner, 'get_db_path', lambda: db)
    monkeypatch.setattr(scanner, 'load_config', lambda: config)
    monkeypatch.setattr(scanner, 'search_jav', lookup)
    monkeypatch.setattr(mobile_download, '_instance', None)
    app = FastAPI()
    app.include_router(scanner.router)
    with TestClient(app) as client:

        def post(action, previous=None, keys=None, **more):
            payload = dict(more)
            if previous:
                payload['plan_id'] = previous['plan_id']
                payload['selection'] = (
                    keys if keys is not None else [x['key'] for x in previous['items']]
                )
            r = client.post('/api/gallery/name-check/' + action, json=payload)
            assert r.status_code == 200, r.text
            return r.json()

        yield root, repo, add, calls, post, config


def test_translated_metadata_is_read_only_and_attached_files_follow(library):
    root, repo, add, calls, post, _ = library
    old = add(original='[ABC-123] 海の約束', db_original='古いタイトル')
    before = old.with_suffix('.nfo').read_bytes()
    identity = repo.get_by_path(to_file_uri(str(old))).id
    check = post('preview')
    assert check['success'] and check['checked'] == 1
    (row,) = check['items']
    assert row['source'] == 'nfo' and row['status'] == 'ready'
    assert old.exists() and row['new_folder'] == 'ABC-123 海の約束'
    assert row['files'] == [{'old': old.name, 'new': 'ABC-123 海の約束.mp4'}]
    assert not calls and not (root / row['new_folder']).exists()
    result = post('apply', check)
    assert result['success'] and result['updated'] == 1
    new = root / 'ABC-123 海の約束' / 'ABC-123 海の約束.mp4'
    assert new.read_bytes() == b'video' and not old.exists()
    assert new.with_suffix('.zh.srt').read_bytes() == b'subtitle'
    assert new.with_suffix('.nfo').read_bytes() == before
    card = repo.get_by_path(to_file_uri(str(new)))
    assert card.id == identity and card.cover_path == to_file_uri(
        str(new.parent / (new.stem + '-poster.jpg'))
    )
    assert (card.title, card.original_title, card.tags) == ('中文译名', '古いタイトル', ['收藏'])
    assert post('preview')['items'] == [] and not calls
    assert not post('apply', check)['success']


def test_the_language_of_a_name_cannot_verify_the_title(library):
    root, repo, add, calls, post, _ = library
    add('ABC-123 海の約束')
    add('OSK-410 京都物語', number='OSK-410', original='京都物語')
    add('TST-012 北の海', number='TST-012', original=None)
    check = post('preview')
    assert check['checked'] == 3 and not calls
    (unknown,) = check['items']
    assert unknown['number'] == 'TST-012' and unknown['status'] == 'missing'
    assert not post('apply', check)['success']


@pytest.mark.parametrize('which', ['file', 'folder'])
def test_only_the_incorrect_component_changes_after_manual_verification(library, which):
    root, repo, add, calls, post, _ = library
    preferred = 'ABC-123 夏の光'
    cn = 'ABC-123 中文译名'
    old = add(
        cn if which == 'file' else preferred, folder=preferred if which == 'file' else cn, original=None
    )
    unknown = post('preview')
    assert unknown['items'][0]['status'] == 'missing'
    preview = post('lookup', unknown, title='夏の光')
    (row,) = preview['items']
    assert row['source'] == 'manual' and not calls
    assert row['files'][0]['new'] == preferred + '.mp4' and row['new_folder'] == preferred
    assert post('apply', preview)['success']
    assert (root / preferred / (preferred + '.mp4')).exists() and not old.exists()
    assert not list(root.rglob('*.nfo'))
    assert not post('preview')['items']


@pytest.mark.parametrize(
    'stem',
    [
        'ABC-123 海の約東',
        'ABC-123 海の約',
        'ABC-123 海の約束 追加',
        'ABC-123 海の約束！',
        'ABC-123 別の作品',
        'ABC-123 The Promise',
        'ABC-123',
        'abc_123-海の約束',
        'ABC-123 海の約束（中文）',
        '古い名前',
        'ABC-123 海の約…',
    ],
)
def test_all_noncanonical_names_are_found_even_when_the_pair_agrees(library, stem):
    root, repo, add, calls, post, _ = library
    path = add(stem)
    preview = post('preview')
    (item,) = preview['items']
    assert item['status'] == 'ready' and item['source'] == 'nfo'
    assert item['new_folder'] == item['original_name'] == 'ABC-123 海の約束'
    assert item['files'][0]['new'] == 'ABC-123 海の約束.mp4'
    assert path.exists() and not calls
    assert post('apply', preview)['success']
    assert (root / 'ABC-123 海の約束/ABC-123 海の約束.mp4').exists()
    assert post('preview')['items'] == []


@pytest.mark.parametrize('wrong', ['file', 'folder'])
def test_independently_correct_already_japanese_names(library, wrong):
    root, repo, add, calls, post, _ = library
    right, other = 'ABC-123 海の約束', 'ABC-123 空の約束'
    old = add(other if wrong == 'file' else right, folder=other if wrong == 'folder' else right)
    check = post('preview')
    (item,) = check['items']
    assert (item['old_folder'] != item['new_folder']) == (wrong == 'folder')
    assert (item['files'][0]['old'] != item['files'][0]['new']) == (wrong == 'file')
    assert post('apply', check)['success']
    assert not old.exists() and (root / right / (right + '.mp4')).exists() and not calls


@pytest.mark.parametrize('title', ['京都物語', 'TOKYO NIGHT', '夜の光'])
def test_an_explicit_original_does_not_have_to_contain_kana(library, title):
    root, repo, add, calls, post, _ = library
    add('ABC-123 他の名前', original=title)
    add('DEF-456 他の名前', number='DEF-456', original=None, db_original=title)
    check = post('preview')
    assert {r['source'] for r in check['items']} == {'library', 'nfo'}
    assert all(r['new_folder'] == r['number'] + ' ' + title for r in check['items'])
    assert post('apply', check)['success'] and post('preview')['items'] == [] and not calls


def test_a_display_title_and_a_kana_sibling_are_not_evidence(library):
    root, repo, add, calls, post, _ = library
    add('ABC-123 新しい名前', folder='ABC-123 旧い名前', original='', display='日本語の表示名')
    check = post('preview')
    (item,) = check['items']
    assert item['status'] == 'missing' and not calls
    assert not post('apply', check)['success']
    assert post('lookup', check, title='別の名前')['items'][0]['source'] == 'manual'


def test_exact_lookup_can_verify_a_matching_name_without_writing_anything(library):
    root, repo, add, calls, post, _ = library
    p = add('ABC-123 春の風', original=None)
    check = post('preview')
    assert check['items'][0]['status'] == 'missing' and not calls
    assert post('lookup', check)['items'] == [] and calls == ['ABC-123']
    assert p.exists() and not list(root.rglob('*.nfo'))


def test_long_originals_already_at_each_byte_limit_are_visible_but_not_renamable(library):
    from core.rename_names import _fit_filename_stem

    root, repo, add, calls, post, _ = library
    title = 'やまの風' * 32
    expected = 'ABC-123 ' + title
    stem = _fit_filename_stem(expected, len('-poster.jpg'))
    folder = _fit_filename_stem(expected, 0)
    assert stem != folder
    p = add(stem, folder=folder, original=title)
    check = post('preview')
    (item,) = check['items']
    assert item['status'] == 'limited' and item['original_name'] == expected
    assert item['new_folder'] == folder and item['files'][0]['new'] == p.name
    assert not post('apply', check)['success'] and p.exists() and not calls


def test_a_modified_truncated_title_is_not_excused_by_its_length(library):
    from core.rename_names import _fit_filename_stem

    root, repo, add, calls, post, _ = library
    title = 'ひかりの旅' * 25
    expected = 'ABC-123 ' + title
    stem = _fit_filename_stem(expected, len('-poster.jpg'))
    folder = _fit_filename_stem(expected, 0)
    p = add(stem.replace('旅', '雨', 1), folder=folder, original=title)
    check = post('preview')
    (item,) = check['items']
    assert item['status'] == 'ready' and item['limited']
    assert item['files'][0]['new'] == stem + '.mp4' and item['new_folder'] == folder
    assert post('apply', check)['success'] and not p.exists()
    assert post('preview')['items'][0]['status'] == 'limited'


def test_official_punctuation_and_part_numbers_survive_validation(library):
    root, repo, add, calls, post, _ = library
    title = '海の約束:朝/夜?'
    canon = 'ABC-123 海の約束：朝／夜？'
    for part in ['-CD1', '-CD2']:
        add(canon + part, folder=canon, original=title, ext='.MKV')
    assert post('preview')['items'] == [] and not calls


def test_a_new_original_supersedes_a_previously_confirmed_manual_name(library):
    root, repo, add, calls, post, _ = library
    add('ABC-123 別の映画', original=None)
    preview = post('lookup', post('preview'), title='夜の空')
    assert post('apply', preview)['success'] and not post('preview')['items']
    file = root / 'ABC-123 夜の空/ABC-123 夜の空.mp4'
    file.with_suffix('.nfo').write_text(
        '<movie><num>ABC-123</num><originaltitle>星の空</originaltitle></movie>', encoding='utf8'
    )
    (item,) = post('preview')['items']
    assert item['source'] == 'nfo' and item['new_folder'] == 'ABC-123 星の空' and not calls


def test_read_only_library_shows_differences_without_enabling_any_rename(library):
    root, repo, add, calls, post, cfg = library
    old = add('ABC-123 夏の終り', original='夏の終わり')
    add('BCD-234 春の風', number='BCD-234', original='春の風')
    cfg['gallery']['directories'] = [dict(path=str(root), readonly=True)]
    preview = post('preview')
    assert preview['checked'] == 2
    (item,) = preview['items']
    assert item['status'] == 'blocked' and item['reason'] == 'readonly'
    assert item['original_name'] == 'ABC-123 夏の終わり'
    assert not post('apply', preview)['success'] and old.exists() and not calls


def test_a_separately_named_matching_nfo_can_verify_a_single_movie(library):
    root, repo, add, calls, post, cfg = library
    p = add('ABC-123 Wrong title')
    nfo = p.with_suffix('.nfo').rename(p.parent / 'ABC-123 海の約束.nfo')
    before = nfo.read_bytes()
    preview = post('preview')
    (item,) = preview['items']
    assert item['status'] == 'ready' and item['source'] == 'nfo'
    assert post('apply', preview)['success'] and not calls
    assert (root / 'ABC-123 海の約束' / nfo.name).read_bytes() == before


def test_missing_original_does_not_let_different_kana_titles_verify_each_other(library):
    root, repo, add, calls, post, _ = library
    add('ABC-123 風の歌', folder='ABC-123 風の唄', original=None)
    (item,) = post('preview')['items']
    assert item['status'] == 'missing' and not calls


def test_no_parent_rename_for_a_movie_directly_in_the_library_root(library):
    root, repo, add, calls, post, _ = library
    old = add('ABC-123 海の冒険', folder='.')
    check = post('preview')
    (item,) = check['items']
    assert item['new_folder'] == root.name == item['old_folder']
    assert post('apply', check)['success']
    assert (root / 'ABC-123 海の約束.mp4').is_file() and not old.exists() and not calls


def test_flat_library_lists_a_directory_once_even_for_many_mismatches(library, monkeypatch):
    from pathlib import Path

    root, repo, add, calls, post, _ = library
    for i in range(12):
        code = f'AAA-{100 + i}'
        add(code + ' 古い名前', folder='.', number=code, original='星の空')
    read = Path.iterdir
    scans = []

    def count(folder):
        if folder == root:
            scans.append(folder)
        return read(folder)

    monkeypatch.setattr(Path, 'iterdir', count)
    check = post('preview')
    assert len(check['items']) == 12 and all(i['status'] == 'ready' for i in check['items'])
    assert scans == [root]


def test_verifying_one_title_does_not_reread_all_nfos_and_apply_rechecks(library, monkeypatch):
    from core import mobile_name_check

    root, repo, add, calls, post, _ = library
    untouched = add('ABC-123 妙な題名')
    target = add('BBB-333 星の空', original=None, number='BBB-333')
    snap = post('preview')
    observed = []
    nfo = mobile_name_check._nfo

    def read(path, *args):
        observed.append(path)
        return nfo(path, *args)

    monkeypatch.setattr(mobile_name_check, '_nfo', read)
    chosen = next(i['key'] for i in snap['items'] if i['status'] == 'missing')
    checked = post('lookup', snap, [chosen], title='雲の海')
    assert len(checked['items']) == 2 and all(i['status'] == 'ready' for i in checked['items'])
    assert set(observed) == {target} and not calls
    untouched.with_suffix('.nfo').write_text('<movie/>', encoding='utf8')
    assert not post('apply', checked)['success']
    assert untouched.exists() and target.exists()


def test_changing_one_multipart_name_keeps_the_valid_part_and_its_suffix(library):
    root, repo, add, calls, post, _ = library
    good = 'ABC-123 海の約束'
    first = add(good + '-CD1', folder=good)
    second = add('ABC-123 海の約東-CD2', folder=good)
    snapshot = post('preview')
    (row,) = snapshot['items']
    assert row['status'] == 'ready' and row['new_folder'] == good
    assert sum(f['old'] != f['new'] for f in row['files']) == 1
    assert post('apply', snapshot)['success'] and not calls
    assert first.exists() and not second.exists() and (first.parent / (good + '-CD2.mp4')).exists()
    assert post('preview')['items'] == []


@pytest.mark.parametrize('tail', [
    '-CD01', '_part-02', '.pt10', ' [Disc 2]', ' (DVD1)', '-CD1',
    '-part01-4k', '-R2-8K', '-partB-H265-1080p', '-4K', '-C', '_1', '-A',
])
def test_single_part_suffix_is_preserved_in_file_and_its_dedicated_folder(library, tail):
    root, repo, add, calls, post, _ = library
    old = add('ABC-123 違う名前' + tail, ext='.MKV')
    expected = 'ABC-123 海の約束' + tail
    check = post('preview')
    (item,) = check['items']
    assert item['status'] == 'ready' and item['new_folder'] == expected
    assert item['files'][0]['new'] == expected + '.MKV'
    assert post('apply', check)['success'] and not old.exists()
    assert (root / expected / (expected + '.MKV')).exists()
    assert post('preview')['items'] == [] and not calls


@pytest.mark.parametrize('name', ['海の約束 Part2', 'Part2 海の約束', '京都の旅 (DVD1)'])
def test_part_markers_in_the_official_title_are_not_duplicated(library, name):
    root, repo, add, calls, post, _ = library
    p = add('ABC-123 ' + name, original=name)
    assert post('preview')['items'] == [] and p.exists() and not calls


@pytest.mark.parametrize('tails,ready', [(('-CD01', '-CD02'), True), (('-CD01', '-CD1'), False)])
def test_padded_parts_and_duplicate_numbers_are_distinguished(library, tails, ready):
    root, repo, add, calls, post, _ = library
    paths = [add('ABC-123 海の歌' + tail, folder='ABC-123 海の歌') for tail in tails]
    check = post('preview')
    if not ready:
        assert check['items'][0]['status'] == 'blocked'
        assert not post('apply', check)['success'] and all(p.exists() for p in paths)
        return
    assert check['items'][0]['new_folder'] == 'ABC-123 海の約束'
    assert post('apply', check)['success']
    assert {p.name for p in root.rglob('*.mp4')} == {
        'ABC-123 海の約束-CD01.mp4',
        'ABC-123 海の約束-CD02.mp4',
    }
    assert post('preview')['items'] == [] and not calls


def test_verified_only_after_success_and_invalidated_by_an_external_change(library):
    root, repo, add, calls, post, _ = library
    add('ABC-123 北の風', original=None)
    checked = post('lookup', post('preview'), title='月の光')
    assert not list(root.parent.glob('*.verified-names.json'))
    assert post('apply', checked)['success']
    receipts = list(root.parent.glob('*.verified-names.json'))
    assert len(receipts) == 1 and 'ABC-123' not in receipts[0].read_text('utf8')
    assert post('preview')['items'] == []
    (root / 'ABC-123 月の光/ABC-123 月の光.mp4').write_bytes(b'changed')
    assert post('preview')['items'][0]['status'] == 'missing'


def test_missing_nfo_offline_first_lookup_only_selected_then_apply_only_selected(library):
    root, repo, add, calls, post, _ = library
    a = add(original=None)
    b = add('DEF-333 另一个译名', number='DEF-333', original=None)
    prev = post('preview')
    assert [x['status'] for x in prev['items']] == ['missing', 'missing'] and not calls
    k = next(x['key'] for x in prev['items'] if x['number'] == 'ABC-123')
    assert not post('lookup', prev, ['not-previewed'])['success'] and not calls
    suggestions = post('lookup', prev, [k])
    assert calls == ['ABC-123'] and a.exists() and b.exists()
    row = next(x for x in suggestions['items'] if x['key'] == k)
    assert row['source'] == 'online' and row['new_folder'] == 'ABC-123 春の風'
    assert not post('apply', suggestions, [])['success']
    assert post('apply', suggestions, [k])['success']
    assert b.exists() and not a.exists() and calls == ['ABC-123'] and not list(root.rglob('*.nfo'))


@pytest.mark.parametrize(
    'metadata',
    [
        None,
        {'number': 'XYZ-999', 'title': '春の風'},
        {'number': 'ABC-123', 'title': '又一个译名'},
        {'number': 'ABC-123', 'title': 'XYZ-999 春の風'},
    ],
)
def test_lookup_refuses_wrong_number_and_unconfirmed_titles(library, monkeypatch, metadata):
    root, repo, add, calls, post, _ = library
    old = add(original=None)
    monkeypatch.setattr(scanner, 'search_jav', lambda *a, **kw: metadata)
    preview = post('lookup', post('preview'))
    assert preview['items'][0]['status'] == 'missing'
    assert not post('apply', preview)['success'] and old.exists()


@pytest.mark.parametrize('change', ['cover', 'target', 'nfo', 'readonly', 'extra', 'db', 'download'])
def test_changed_preview_cannot_move_any_file(library, change):
    root, repo, add, calls, post, cfg = library
    old = add()
    snap = post('preview')
    if change == 'cover':
        (old.parent / (old.stem + '-poster.jpg')).write_bytes(b'updated')
    if change == 'target':
        (root / 'ABC-123 海の約束').mkdir()
    if change == 'nfo':
        old.with_suffix('.nfo').write_bytes(b'<movie/>')
    if change == 'readonly':
        cfg['gallery']['directories'] = [dict(path=str(root), readonly=True)]
    if change == 'extra':
        (old.parent / 'other.mp4').write_bytes(b'other')
    if change == 'db':
        card = repo.get_by_path(to_file_uri(str(old)))
        card.number = 'ZZZ-111'
        repo.upsert(card)
    if change == 'download':
        (old.parent / '.openaver_deadbeef.part').touch()
    assert not post('apply', snap)['success']
    assert old.read_bytes() == b'video' and not calls


def test_conflict_does_not_block_unrelated_safe_items_or_overwrite(library):
    root, repo, add, calls, post, _ = library
    a = add(nfo_number='XYZ-999')
    b = add('DEF-333 新名字', number='DEF-333', original='あした')
    c = add('DEF-444 未整理', number='DEF-444', original='そら')
    blocker = root / 'DEF-444 そら'
    blocker.mkdir()
    d = add('MVX-555 中文', number='MVX-555', original='山の頂')
    (d.parent / 'extra.mp4').touch()
    preview = post('preview')
    ready = [x for x in preview['items'] if x['status'] == 'ready']
    assert len(ready) == 1 and ready[0]['number'] == 'DEF-333'
    assert len([x for x in preview['items'] if x['status'] == 'blocked']) == 3
    conflict, = [x for x in preview['items'] if x['reason'] == 'number']
    assert conflict['number_evidence'] == {
        'folder': 'ABC-123', 'file': 'ABC-123', 'catalog': 'ABC-123', 'nfo': 'XYZ-999'
    }
    assert post('apply', preview, [ready[0]['key']])['success']
    assert a.exists() and c.exists() and d.exists() and blocker.is_dir() and not b.exists()


def test_parts_stay_together_and_failed_database_write_rolls_names_back(library, monkeypatch):
    root, repo, add, calls, post, _ = library
    f = 'ABC-123 中文译名'
    old = [add(f + '-cd' + k, folder=f) for k in ('1', '2')]
    check = post('preview')
    (group,) = check['items']
    assert group['new_folder'] == 'ABC-123 海の約束' and len(group['files']) == 2
    assert {v['new'] for v in group['files']} == {'ABC-123 海の約束-cd1.mp4', 'ABC-123 海の約束-cd2.mp4'}
    monkeypatch.setattr(VideoRepository, 'apply_rename_batch', lambda *a: False)
    result = post('apply', check)
    assert not result['success'] and all(p.exists() for p in old)
    assert all(p.with_suffix('.nfo').exists() for p in old) and not (root / group['new_folder']).exists()


@pytest.mark.parametrize('outcome', ['ok', 'db_error', 'final_log_error'])
def test_manual_local_title_retargets_download_history_only_on_commit(library, monkeypatch, outcome):
    from pathlib import Path
    from core import rename_combined_plan

    succeed = outcome != 'db_error'
    root, repo, add, calls, post, config = library
    old = add(original=None)
    q = mobile_download.DownloadQueue(root.parent, lambda: config)
    monkeypatch.setattr(mobile_download, '_instance', q)
    q.items['a' * 32] = dict(
        id='a' * 32,
        state='done',
        root=str(root),
        name=old.stem,
        path=to_file_uri(str(old)),
        ext='.mp4',
        speed=0,
        error='',
        total=5,
        received=5,
        resumable=False,
        url='',
        owned=True,
    )
    q._save()
    preview = post('lookup', post('preview'), title='夜の散歩')
    assert preview['items'][0]['source'] == 'manual' and old.exists() and not calls
    if not succeed:
        monkeypatch.setattr(VideoRepository, 'apply_rename_batch', lambda *_: False)
    if outcome == 'final_log_error':
        old_write = Path.write_text
        old_atomic = rename_combined_plan.atomic_write

        def fail_final_log(path, data, *args, **kwargs):
            if path.suffix == '.json' and '"execution_status": "completed"' in data:
                raise OSError('storage full')
            return old_write(path, data, *args, **kwargs)

        def fail_final_atomic(path, *args, **kwargs):
            if Path(path).suffix == '.json' and Path(path).is_file():
                raise OSError('storage full')
            return old_atomic(path, *args, **kwargs)

        monkeypatch.setattr(Path, 'write_text', fail_final_log)
        monkeypatch.setattr(rename_combined_plan, 'atomic_write', fail_final_atomic)
    applied = post('apply', preview)
    assert applied['success'] == succeed
    if succeed:
        assert applied['log_saved'] == (outcome == 'ok')
    again = mobile_download.DownloadQueue(root.parent, lambda: config)
    for queue in [q, again]:
        (job,) = queue.command('list', {})['items']
        basename = 'ABC-123 夜の散歩' if succeed else old.stem
        assert job['name'] == basename
        assert job['path'] == to_file_uri(str(root / basename / (basename + '.mp4')))
    assert old.exists() != succeed


def test_pending_download_cannot_be_orphaned_by_directory_rename(library, monkeypatch):
    root, repo, add, calls, post, config = library
    old = add()
    q = mobile_download.DownloadQueue(root.parent, lambda: config)
    monkeypatch.setattr(mobile_download, '_instance', q)
    q.items['b' * 32] = dict(
        id='b' * 32, state='paused', root=str(root), name=old.stem, ext='.mp4', private_stage=True
    )
    ready = post('preview')
    result = post('apply', ready)
    assert not result['success'] and result['error'] == 'busy' and old.exists()


def test_long_japanese_title_honours_utf8_budget_without_losing_sidecars(library):
    root, repo, add, calls, post, _ = library
    add(original='あいうえお' * 90)
    preview = post('preview')
    name = preview['items'][0]['new_folder']
    assert name.startswith('ABC-123 あ') and name.endswith('…')
    assert len((name + '-poster.jpg').encode('utf8')) <= 255
    assert post('apply', preview)['success']
    assert (root / name / (name + '-poster.jpg')).exists()


@pytest.fixture
def batch(library, monkeypatch):
    from core import mobile_name_online as online

    monkeypatch.setattr(online, 'INTERVAL', 0)
    monkeypatch.setattr(online, 'jobs', online.Jobs())
    return library


def _start(post, preview, action='online-start'):
    info = post(action, plan_id=preview['plan_id'], confirmed=True)
    assert info['success'], info
    return info['job_id']


def _finish(post, job):
    import time

    for _ in range(200):
        info = post('online-status', job_id=job)
        assert info['success'], info
        if info['state'] not in ('running', 'cancelling'):
            result = post('online-result', job_id=job)
            assert result['success'], result
            return result
        time.sleep(0.01)
    pytest.fail('title check did not finish')


def test_online_consent_is_bound_to_previous_catalog_and_never_accepts_custom_codes(library):
    root, repo, add, calls, post, cfg = library
    add('ABC-123 海の約束')
    local = post('preview')
    assert local['items'] == [] and local['catalog_count'] == 1
    assert not post('online-start', plan_id=local['plan_id'])['success']
    assert not post('online-start', plan_id='unknown', confirmed=True)['success']
    assert not post('online-start', local, keys=['ZZZ-123'], confirmed=True)['success']
    add('HJK-101 星の海', number='HJK-101')
    assert post('online-start', plan_id=local['plan_id'], confirmed=True)['error'] == 'changed'
    assert not calls


def test_online_checks_even_matching_nfos_and_distinguishes_metadata_from_file_differences(batch):
    root, repo, add, calls, post, cfg = batch
    p = add('ABC-123 海の約束', db_original='海の約束')
    b = add('XYZ-991 春の風', number='XYZ-991', original='別の映画')
    c = add('OSK-456 冬の海', number='OSK-456', folder='OSK-456 春の風', original=None)
    d = add('ZXC-321 春の風', number='ZXC-321', folder='ZXC-321 old', original='春の風')
    before = p.with_suffix('.nfo').read_bytes()
    local = post('preview')
    assert local['catalog_count'] == 4 and not calls
    job = _start(post, local)
    result = _finish(post, job)
    assert sorted(calls) == ['ABC-123', 'OSK-456', 'XYZ-991', 'ZXC-321']
    assert result['online']['matched'] == 4 and result['retry_count'] == 0
    items = {r['number']: r for r in result['items']}
    a = items['ABC-123']
    assert a['source'] == 'online' and a['provider'] == 'JavBus'
    assert a['local_name'] == 'ABC-123 海の約束'
    assert a['new_folder'] == 'ABC-123 春の風' and a['files'][0]['new'] == 'ABC-123 春の風.mp4'
    assert items['XYZ-991']['status'] == 'matched'
    assert items['XYZ-991']['local_name'] == 'XYZ-991 別の映画'
    assert items['OSK-456']['old_folder'] == items['OSK-456']['new_folder']
    assert items['ZXC-321']['files'][0]['old'] == items['ZXC-321']['files'][0]['new']
    assert all(x.exists() for x in (p, b, c, d))
    assert not post('apply', result, [items['XYZ-991']['key']])['success']
    assert post('apply', result, [a['key']])['success']
    moved = root / 'ABC-123 春の風/ABC-123 春の風.mp4'
    assert not p.exists() and moved.exists() and moved.with_suffix('.nfo').read_bytes() == before
    assert all(x.exists() for x in (b, c, d))
    assert not any(r['number'] == 'ABC-123' for r in post('preview')['items'])
    again = post('online-result', job_id=job)
    assert {r['number'] for r in again['items'] if r['status'] == 'ready'} == {'ZXC-321', 'OSK-456'}
    assert len(calls) == 4
    moved.with_suffix('.nfo').write_text(
        '<movie><originaltitle>秋の風</originaltitle></movie>', encoding='utf8'
    )
    assert any(r['number'] == 'ABC-123' for r in post('preview')['items'])


def test_online_dedupes_numbers_conserves_parts_and_skips_conflicting_ids(batch):
    root, repo, add, calls, post, cfg = batch
    add('ABC-123 海の約束-CD01', folder='ABC-123 海の約束')
    add('ABC-123 海の約束-CD02', folder='ABC-123 海の約束')
    add('ABC-123 春の風.mirror', folder='ABC-123 copy')
    add('DFG-321 Wrong', folder='YYY-777 名称', number='DFG-321')
    local = post('preview')
    assert local['checked'] == 4 and local['catalog_count'] == 1
    report = _finish(post, _start(post, local))
    assert calls == ['ABC-123']
    assert any(i['reason'] == 'number' for i in report['items'])
    assert any(i['reason'] == 'collision' for i in report['items'])
    group = next(i for i in report['items'] if len(i['files']) == 2)
    assert {f['new'] for f in group['files']} == {'ABC-123 春の風-CD01.mp4', 'ABC-123 春の風-CD02.mp4'}
    assert not post('apply', report, [group['key']])['success']


def test_online_uses_exact_original_and_never_falls_back_to_local_or_uncertain_titles(
    batch, monkeypatch
):
    root, repo, add, calls, post, cfg = batch
    codes = ['ABC-123', 'ZZZ-999', 'EFG-111', 'RRR-777', 'QWE-222', 'AAA-001']
    for number in codes:
        add(number + ' 海の約束', number=number)

    def search(n, source, javbus_lang, surface_access_errors, title_only):
        assert javbus_lang == 'ja' and surface_access_errors and title_only
        calls.append((n, source))
        if n == 'QWE-222':
            raise TimeoutError('private detail')
        if n == 'RRR-777':
            return None
        if n == 'ZZZ-999':
            return dict(number='WRG-101', title='夏の空')
        if n == 'EFG-111':
            return dict(number=n, title='中文译名')
        if n == 'AAA-001':
            return dict(number=n, title='中文译名', original_title='京都物語')
        return dict(number=n, title='ZZZ-999 別の映画' if source == 'javbus' else '秋の海')

    monkeypatch.setattr(scanner, 'search_jav', search)
    result = _finish(post, _start(post, post('preview')))
    assert result['retry_count'] == 4 and 'private detail' not in str(result)
    rows = {r['number']: r for r in result['items']}
    assert rows['ABC-123']['new_folder'] == 'ABC-123 秋の海' and rows['ABC-123']['provider'] == 'JavDB'
    assert rows['AAA-001']['new_folder'] == 'AAA-001 京都物語'
    assert ('AAA-001', 'javdb') not in calls
    for n in codes[1:5]:
        assert rows[n]['status'] == 'missing' and not rows[n]['original_name']
        assert not post('apply', result, [rows[n]['key']])['success']
    assert rows['QWE-222']['reason'] == 'offline'
    assert rows['RRR-777']['reason'] == 'notFound'
    assert rows['ZZZ-999']['reason'] == 'unverified'
    assert rows['EFG-111']['reason'] == 'unverified'
    calls.clear()
    monkeypatch.setattr(
        scanner, 'search_jav', lambda n, **kw: calls.append(n) or dict(number=n, title='春の風')
    )
    retried = _finish(post, _start(post, result, 'online-retry'))
    assert retried['retry_count'] == 0 and retried['online']['matched'] == len(codes)
    assert sorted(calls) == sorted(codes[1:5])
    assert (
        next(r for r in retried['items'] if r['number'] == 'AAA-001')['new_folder'] == 'AAA-001 京都物語'
    )


def test_online_stop_displays_partial_results_and_does_not_start_more_requests(batch, monkeypatch):
    from threading import Event

    root, repo, add, calls, post, cfg = batch
    add()
    add('BBB-111 そのまま', number='BBB-111')
    waiting, release = Event(), Event()

    def lookup(n, **kwargs):
        calls.append(n)
        waiting.set()
        release.wait(3)
        return {'number': n, 'title': '春の風'}

    monkeypatch.setattr(scanner, 'search_jav', lookup)
    local = post('preview')
    job = _start(post, local)
    try:
        assert waiting.wait(1)
        assert post('preview')['online_job']['job_id'] == job
        assert post('online-start', plan_id=local['plan_id'], confirmed=True)['error'] == 'busy'
        assert not post('online-cancel', job_id='bogus')['success']
        assert not post('online-result', job_id=job)['success']
        assert post('online-cancel', job_id=job)['state'] == 'cancelling'
    finally:
        release.set()
    result = _finish(post, job)
    assert len(calls) == 1 and result['online']['state'] == 'cancelled'
    assert result['online']['done'] == 1 and result['retry_count'] == 1
    assert sorted(i['status'] for i in result['items']) == ['missing', 'ready']
    assert any(i['reason'] == 'not_checked' for i in result['items'])
    cfg['gallery']['directories'] = []
    assert not post('online-result', job_id=job)['success']


def test_online_rechecks_external_changes_before_apply_without_fetching_again(batch):
    root, repo, add, calls, post, cfg = batch
    p = add(original='WRG-999 嘘の名前')
    result = _finish(post, _start(post, post('preview')))
    assert result['items'][0]['status'] == 'ready'
    p.with_suffix('.nfo').write_text('<movie/>', encoding='utf8')
    assert post('apply', result)['error'] == 'changed' and p.exists()
    assert calls == ['ABC-123']


def test_online_slot_without_sources_is_not_reported_as_verified(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    add()
    monkeypatch.setattr(online, 'providers', lambda: ())
    assert (
        post('online-start', plan_id=post('preview')['plan_id'], confirmed=True)['error'] == 'no_sources'
    )
    assert not calls


@pytest.mark.parametrize('single', [True, False])
def test_explicit_name_provider_does_not_use_any_other_source(batch, monkeypatch, single):
    root, repo, add, calls, post, cfg = batch
    add(original=None)
    local = post('preview')
    assert local['sources'] == [{'id': 'javbus', 'name': 'JavBus'}, {'id': 'javdb', 'name': 'JavDB'}]

    def search(n, source, **kwargs):
        calls.append(source)
        return None if source == 'javdb' else dict(number=n, title='春の風')

    monkeypatch.setattr(scanner, 'search_jav', search)

    def request(source):
        if single:
            return post('lookup', local, source=source)
        return post('online-start', plan_id=local['plan_id'], confirmed=True, source=source)

    for invalid in ('dmm', 'https://other.invalid/', 'custom:user', 'AUTO'):
        assert not request(invalid)['success']
    assert not calls
    result = request('javdb')
    if not single:
        result = _finish(post, result['job_id'])
        assert result['online']['source'] == 'javdb'
    assert calls == ['javdb'] and result['items'][0]['status'] == 'missing'
    if single:
        item = request('javbus')['items'][0]
    else:
        retry = post('online-retry', plan_id=result['plan_id'], confirmed=True, source='javbus')
        item = _finish(post, retry['job_id'])['items'][0]
    assert calls == ['javdb', 'javbus'] and item['provider'] == 'JavBus' and item['status'] == 'ready'


@pytest.mark.parametrize('channel', ['api', 'html'])
@pytest.mark.parametrize('origin', ['京都物語', ''])
def test_real_javdb_mapping_preserves_explicit_original_evidence_without_fetching_artwork(
    monkeypatch, channel, origin
):
    from core import scraper
    from core.scrapers import javdb_api, javdb
    from core.mobile_name_online import Resolver
    import socket

    def forbidden(*args, **kwargs):
        pytest.fail('no external query, cover DNS lookup or full card in a title check')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(scraper, 'build_card', forbidden)
    monkeypatch.setattr(javdb_api, '_assert_image_urls_proxyable', forbidden)
    monkeypatch.setattr(javdb, 'rate_limit', lambda *a: None)
    monkeypatch.setattr(
        javdb_api,
        'api_search',
        lambda *a, **kw: [dict(number='ABC-123', id='x')] if channel == 'api' else [],
    )
    monkeypatch.setattr(
        javdb_api,
        'api_movie_detail',
        lambda *a, **kw: dict(
            number='ABC-123',
            title='中文标题',
            origin_title=origin,
            cover_url='https://image.invalid/image.jpg',
        ),
    )
    search = '<div class="movie-list"><div class="item"><a href="/v/x"><span class="video-title"><strong>ABC-123</strong></span></a></div></div>'
    detail = f'<div class="video-detail"><h2><strong class="current-title">中文标题</strong><span class="origin-title">{origin}</span></h2></div>'

    def html(self, url):
        assert channel == 'html'
        return search if 'search?' in url else detail

    monkeypatch.setattr(javdb.JavDBScraper, '_get_html', html)
    answer = Resolver(scraper.search_jav, ('javdb',))('ABC-123')
    if origin:
        assert answer == {'title': '京都物語', 'provider': 'JavDB'}
    else:
        assert answer == {'reason': 'unverified'}


@pytest.mark.parametrize('code,expected', [('ABC-123', '京都物語'), ('XYZ-123', '')])
def test_real_javbus_japanese_page_number_is_checked(monkeypatch, code, expected):
    import requests
    from types import SimpleNamespace
    from core import scraper
    from core.mobile_name_online import Resolver
    from core.scrapers import javbus

    def page(self, url, **kwargs):
        assert url.endswith('/ja/ABC-123')
        return SimpleNamespace(
            status_code=200,
            url=url,
            text=f'<h3>京都物語</h3><div class="col-md-3 info"><p><span>品番:</span><span>{code}</span></p></div>',
        )

    monkeypatch.setattr(requests.Session, 'get', page)
    monkeypatch.setattr(javbus, 'rate_limit', lambda *a: None)
    assert Resolver(scraper.search_jav, ('javbus',))('ABC-123').get('title', '') == expected
    card = scraper.search_jav('ABC-123', source='javbus', javbus_lang='ja')
    if expected:
        assert card['original_title'] == expected
    else:
        assert card is None


def test_javdb_full_metadata_rejects_a_different_movie_before_loading_art(monkeypatch):
    from core.scrapers import javdb_api

    monkeypatch.setattr(javdb_api, 'api_search', lambda *a, **kw: [dict(id='x', number='ABC-123')])
    monkeypatch.setattr(javdb_api, 'api_movie_detail', lambda *a, **kw: dict(
        number='XYZ-456', origin_title='別の映画',
    ))
    monkeypatch.setattr(javdb_api, '_assert_image_urls_proxyable', lambda *a, **kw: pytest.fail('wrong detail'))
    assert javdb_api.fetch_video('ABC-123') is None


def test_site_throttling_suspends_only_that_source(monkeypatch):
    import requests
    from types import SimpleNamespace
    from core import scraper
    from core.mobile_name_online import Resolver

    calls = []

    def reject(self, url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=429, url=url, text='')

    monkeypatch.setattr(requests.Session, 'get', reject)
    resolver = Resolver(scraper.search_jav, ('javbus',))
    assert resolver('ABC-123')['reason'] == 'offline'
    assert resolver('ABC-124')['reason'] == 'offline'
    assert len(calls) == 1


def test_provider_choices_respect_enabled_order_and_exclude_manual_and_unavailable_sources(monkeypatch):
    from core import mobile_name_online as online
    from core import source_settings

    rows = [
        dict(id='javbus', enabled=True, order=3),
        dict(id='javdb', enabled=False),
        dict(id='dmm', enabled=True, order=2),
        dict(id='javlibrary', enabled=True, manual_only=True),
        dict(id='custom:unsafe', enabled=True),
        dict(id='metatube:test', enabled=True, type='metatube', order=4),
    ]
    monkeypatch.setattr(source_settings, 'load_config', lambda: {'sources': rows})
    monkeypatch.setattr(online.metatube_state, 'routing_availability_map', lambda: {})
    assert online.providers() == ('dmm', 'javbus')
    shown = online.providers()
    rows[1]['enabled'] = True
    rows[2]['enabled'] = False
    assert online.select('auto', shown) == ('javbus',)
    assert online.providers() == ('javdb', 'javbus')


def test_readonly_and_malformed_nfos_still_get_comparisons_without_permission_to_move(batch):
    root, repo, add, calls, post, cfg = batch
    a = add()
    a.with_suffix('.nfo').write_bytes(b'<movie>')
    b = add('DDD-123 古い題名', number='DDD-123')
    cfg['gallery']['directories'] = [dict(path=str(root), readonly=True)]
    local = post('preview')
    assert local['catalog_count'] == 2 and not calls
    report = _finish(post, _start(post, local))
    assert sorted(calls) == ['ABC-123', 'DDD-123']
    assert {i['reason'] for i in report['items']} == {'nfo', 'readonly'}
    assert all(i['original_name'].endswith('春の風') for i in report['items'])
    assert not post('apply', report)['success'] and a.exists() and b.exists()


def test_changing_source_settings_mid_check_cannot_send_ids_to_new_provider(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    add()
    add('DFG-222 別の作品', number='DFG-222')

    def search(n, source, **kwargs):
        calls.append(source)
        monkeypatch.setattr(online, 'providers', lambda: ('dmm',))
        return dict(number=n, title='春の風')

    monkeypatch.setattr(scanner, 'search_jav', search)
    result = _finish(post, _start(post, post('preview')))
    assert result['online']['state'] == 'interrupted'
    assert result['retry_count'] == 1 and calls == ['javbus']
    assert 'answers' not in result and 'stamp' not in str(result) and 'evidence' not in str(result)


def test_latest_report_expires_without_reusing_an_old_job_id(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    add()
    local = post('preview')
    first = _start(post, local)
    _finish(post, first)
    second = _start(post, local)
    _finish(post, second)
    assert not post('online-result', job_id=first)['success']
    monkeypatch.setattr(online, '_REPORT_TTL', -1)
    assert post('preview')['online_job'] is None
    assert not post('online-result', job_id=second)['success']
    assert calls == ['ABC-123']  # the short-lived report and persistent title cache are independent


def test_prior_confirmation_is_not_a_reason_to_skip_online_lookup(batch):
    root, repo, add, calls, post, cfg = batch
    add(original=None)
    manual = post('lookup', post('preview'), title='仮の題名')
    assert post('apply', manual)['success']
    local = post('preview')
    assert local['items'] == [] and local['catalog_count'] == 1 and not calls
    checked = _finish(post, _start(post, local))
    assert checked['items'][0]['new_folder'] == 'ABC-123 春の風'
    assert calls == ['ABC-123']


def test_original_cache_survives_new_jobs_and_distinguishes_selected_provider(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    add(original=None)

    def search(n, source, **kw):
        calls.append(source)
        return dict(number=n, original_title='朝日' if source == 'javbus' else '秋桜')

    monkeypatch.setattr(scanner, 'search_jav', search)
    local = post('preview')
    item = post('lookup', local, source='javbus')['items'][0]
    assert item['original_name'] == 'ABC-123 朝日'
    assert not item.get('cached')
    monkeypatch.setattr(online, 'jobs', online.Jobs())

    def run(source, refresh=False):
        response = post(
            'online-start',
            plan_id=local['plan_id'],
            confirmed=True,
            source=source,
            force_refresh=refresh,
        )
        return _finish(post, response['job_id'])

    for source in ('auto', 'javbus'):
        r = run(source)
        assert r['online']['cached'] == 1 and r['items'][0]['cached']
        assert r['online']['matched'] == r['online']['done'] == 1
        assert r['items'][0]['provider'] == 'JavBus'
    assert calls == ['javbus']
    fresh = run('javdb')
    assert fresh['online']['cached'] == 0 and fresh['items'][0]['original_name'] == 'ABC-123 秋桜'
    local = post('preview')  # the first preview is now outside the four most recent rename plans
    assert post('lookup', local, source='javdb')['items'][0]['cached']
    assert calls == ['javbus', 'javdb']
    assert run('javdb', True)['online']['cached'] == 0
    assert not post('lookup', local, source='javbus', force_refresh=True)['items'][0].get('cached')
    assert calls == ['javbus', 'javdb', 'javdb', 'javbus']
    assert not list(root.rglob('*.sqlite*'))
    fallback = post('preview')['items'][0]
    assert fallback['cached'] and fallback['original_name'] == 'ABC-123 朝日'
    assert calls == ['javbus', 'javdb', 'javdb', 'javbus']


def test_offline_check_reuses_exact_answers_only_where_local_original_is_missing(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    p = add(original='', display='中文显示名')
    q = add('XYZ-456 春の風', number='XYZ-456', original=None)
    add('ABC-824 海の約束', number='ABC-824', original='海の約束')
    add('TKO-456 秋の歌', number='TKO-456', original=None, db_original='秋の歌')
    before = {f: f.read_bytes() for f in root.rglob('*') if f.is_file()}
    initial = post('preview')
    assert {i['reason'] for i in initial['items']} == {'empty_original', 'no_original'}
    assert _finish(post, _start(post, initial))['online']['matched'] == 4
    monkeypatch.setattr(online, 'jobs', online.Jobs())
    monkeypatch.setattr(scanner, 'search_jav', lambda *a, **kw: pytest.fail('local check sent a request'))
    local = post('preview')
    assert local['online_job'] is None and local['catalog_count'] == 4
    rows = {r['number']: r for r in local['items']}
    assert set(rows) == {'ABC-123', 'XYZ-456'}
    assert rows['XYZ-456']['status'] == 'matched'
    assert rows['ABC-123']['status'] == 'ready'
    assert all(i['cached'] and i['provider'] == 'JavBus' for i in rows.values())
    assert {f: f.read_bytes() for f in root.rglob('*') if f.is_file()} == before
    assert repo.get_by_path(to_file_uri(str(p))).original_title == ''
    assert not post('apply', local, [rows['XYZ-456']['key']])['success']
    p.with_suffix('.nfo').write_text('<movie><originaltitle>冬の月</originaltitle></movie>', encoding='utf8')
    assert post('apply', local, [rows['ABC-123']['key']])['error'] == 'changed'
    assert p.exists() and q.exists()
    again = {r['number']: r for r in post('preview')['items']}
    assert again['ABC-123']['source'] == 'nfo' and '冬の月' in again['ABC-123']['original_name']
    monkeypatch.setattr(online, 'providers', lambda: ('javdb',))
    assert next(r for r in post('preview')['items'] if r['number'] == 'XYZ-456')['status'] == 'missing'


def test_cached_local_preview_still_checks_files_before_use_and_supports_manual_override(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    p = add(original='')
    _finish(post, _start(post, post('preview')))
    offline = post('preview')
    (row,) = offline['items']
    assert row['cached'] and row['status'] == 'ready'
    assert post('lookup', offline, title='別の原題')['items'][0]['source'] == 'manual'
    assert calls == ['ABC-123']
    before = p.with_suffix('.nfo').read_bytes()
    assert post('apply', offline)['success']
    new = root / 'ABC-123 春の風/ABC-123 春の風.nfo'
    assert new.read_bytes() == before and not p.exists()
    assert post('preview')['items'] == [] and calls == ['ABC-123']
    stale = add('QRQ-901 検証', number='QRQ-901', original=None)
    online.TitleCache(scanner.get_db_path()).store('javbus', 'QRQ-901', '別のタイトル')
    local = post('preview')
    assert local['items'][0]['cached']
    monkeypatch.setattr(online, '_clock', lambda: 9_999_999_999)
    assert post('preview')['items'][0]['status'] == 'missing'
    stale.write_bytes(b'replaced')
    assert post('apply', local)['error'] == 'changed'


def test_enrichment_keeps_an_exact_original_separate_from_the_display_title(monkeypatch):
    from core import enricher, scraper
    from core.scrapers.models import Video as Card

    def fetch(sid, title, declared=False, number='ABC-123'):
        v = Card(number=number, source=sid, title=title, title_is_original=declared, maker='Studio')
        return scraper.build_card(v, 'ABC-123')

    for sid, title, declared in [('dmm', '夕日', False), ('javdb', '春の風', True)]:
        card = fetch(sid, title, declared)
        assert card['original_title'] == title and card['title'] == title
        supplement = enricher._scraper_to_meta(card)
        base = dict(title='已有译名', original_title='')
        merged, fields = enricher._merge_meta(base, supplement)
        assert merged['original_title'] == title and merged['title'] == '已有译名'
        assert 'original_title' in fields
        existing = dict(base, original_title='夏の月')
        assert enricher._merge_meta(existing, supplement)[0]['original_title'] == '夏の月'
    assert not fetch('javdb', '译名 演员かな').get('original_title')
    assert not fetch('dmm', '別の作品', True, 'ABC-234').get('original_title')
    monkeypatch.setattr(scraper, 'is_uncensored_mode_effective', lambda cfg: False)
    monkeypatch.setattr(scraper, 'load_config', lambda: {})
    monkeypatch.setattr(scraper, 'smart_search', lambda *a, **kw: [
        dict(_mode='exact', number='ABC-123', source='javbus', title='显示标题')
    ])
    assert not scraper.search_jav('ABC-123', first_hit=True).get('original_title')


def test_lookup_missing_only_and_explicit_nfo_repair_are_separate_from_renaming(batch):
    from xml.etree import ElementTree as ET

    root, repo, add, calls, post, cfg = batch
    a = add(original='')
    b = add('XYZ-456 春の風', number='XYZ-456', original=None)
    c = add('DEF-777 海の約束', number='DEF-777')
    d = add('BBC-522 已有译名', number='BBC-522', original=None, db_original='雨の音')
    raw = ('\ufeff<?xml version="1.0" encoding="utf-8"?>\r\n<movie><title>译名 &amp; 简介</title>'
           '<num>ABC-123</num><!--<originaltitle/>--><originaltitle />'
           '<tag a="keep">收藏</tag><plot><![CDATA[<x>]]></plot></movie>').encode()
    a.with_suffix('.nfo').write_bytes(raw)
    files = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
    local = post('preview')
    assert local['missing_count'] == 2 and len(local['nfo_repairs']) == 1
    assert not post('online-missing', plan_id=local['plan_id'])['success']
    assert not calls
    result = _finish(post, _start(post, local, 'online-missing'))
    assert sorted(calls) == ['ABC-123', 'XYZ-456']
    assert result['online']['total'] == 2 and result['retry_count'] == 0
    assert result['catalog_count'] == 4 and len(result['items']) == 2
    assert result['online']['missing_only'] and len(result['nfo_repairs']) == 2
    jobs = {r['number']:r for r in result['nfo_repairs']}
    assert jobs['ABC-123']['kind'] == 'fill' and jobs['XYZ-456']['kind'] == 'create'
    assert all(r['title'] == '春の風' for r in jobs.values())
    assert not any(str(root) in str(r) for r in jobs.values())
    ids = [r['key'] for r in jobs.values()]
    for payload in ({}, {'confirmed': True, 'title': 'arbitrary'}):
        assert not post('repair-nfo', result, ids, **payload)['success']
    assert not post('repair-nfo', result, ['unreviewed'], confirmed=True)['success']
    assert not post('repair-nfo', result, [ids[0]] * 2, confirmed=True)['success']
    assert {p: p.read_bytes() for p in root.rglob('*') if p.is_file()} == files
    assert post('repair-nfo', result, ids, confirmed=True) == dict(success=True, updated=2)
    assert not post('repair-nfo', result, ids, confirmed=True)['success']
    assert a.with_suffix('.nfo').read_bytes() == raw.replace(
        b'<originaltitle />', '<originaltitle>春の風</originaltitle>'.encode()
    )
    movie = ET.parse(b.with_suffix('.nfo'))
    assert movie.findtext('originaltitle') == '春の風' and movie.findtext('num') == 'XYZ-456'
    assert movie.findtext('title') == '中文译名' and movie.findtext('tag') == '收藏'
    for p in (a, b):
        record = repo.get_by_path(to_file_uri(str(p)))
        assert record.original_title == '春の風' and record.title == '中文译名'
        assert record.nfo_mtime == pytest.approx(p.with_suffix('.nfo').stat().st_mtime, abs=.01)
    assert all(p.exists() and p.read_bytes() == body for p, body in files.items() if p != a.with_suffix('.nfo'))
    again = post('preview')
    assert not again['missing_count'] and [r['number'] for r in again['nfo_repairs']] == ['BBC-522']
    assert not d.with_suffix('.nfo').exists()
    assert not post('online-missing', plan_id=again['plan_id'], confirmed=True)['success']
    assert len(calls) == 2


@pytest.mark.parametrize('existing', ['empty', 'absent', 'old', 'movie', 'none'])
def test_manual_exact_title_can_repair_even_when_no_name_changes(library, existing):
    from xml.etree import ElementTree as ET

    root, repo, add, calls, post, cfg = library
    p = add('ABC-123 春の風', original=None)
    target = p.with_suffix('.nfo')
    src = target
    if existing == 'old':
        src = p.parent / '旧译名.NFO'
    if existing == 'movie':
        src = p.parent / 'movie.nfo'
    empty = '<originaltitle></originaltitle>' if existing == 'empty' else ''
    data = f'<movie><title>译名</title>{empty}<num>ABC-123</num><custom>Z</custom></movie>'.encode()
    if existing != 'none':
        src.write_bytes(data)
    verified = post('lookup', post('preview'), title='春の風')
    (repair,) = verified['nfo_repairs']
    assert repair['kind'] == ('create' if existing=='none' else 'copy' if src!=target else 'fill')
    assert repair['source'] == 'manual'
    assert not calls and p.exists()
    assert post('repair-nfo', verified, [repair['key']], confirmed=True)['updated'] == 1
    assert ET.parse(target).findtext('originaltitle') == '春の風' and p.exists()
    if existing != 'none':
        assert ET.parse(target).findtext('custom') == 'Z'
    if src != target:
        assert src.read_bytes() == data
    assert not post('preview')['nfo_repairs'] and not calls


@pytest.mark.parametrize('case', ['wrong', 'many', 'readonly', 'changed', 'new_file', 'invalid', 'double', 'symlink'])
def test_repair_never_overwrites_an_unreviewed_or_ambiguous_sidecar(library, case, tmp_path):
    root, repo, add, calls, post, cfg = library
    p = add(original=None if case in ('wrong','many','new_file','symlink') else '', db_original='春の風')
    target = p.with_suffix('.nfo')
    if case in ('wrong', 'many'):
        (p.parent/'old.nfo').write_bytes(b'<movie><num>ABC-456</num></movie>')
        if case == 'many':
            (p.parent/'other.nfo').write_bytes(b'<movie><num>ABC-123</num></movie>')
    if case == 'invalid':
        target.write_bytes(b'<movie><broken></movie>')
    if case == 'double':
        target.write_bytes(b'<movie><originaltitle/><originaltitle>keep</originaltitle></movie>')
    if case == 'readonly':
        cfg['gallery']['directories'] = [dict(path=str(root), readonly=True)]
    initial = post('preview')
    if case in ('changed', 'new_file','symlink'):
        (r,) = initial['nfo_repairs']
        if case=='symlink':
            outside=tmp_path / 'outside.nfo'
            outside.write_bytes(b'<movie/>')
            try:
                target.symlink_to(outside)
            except OSError:
                # Windows without developer mode cannot create symlinks.
                target.write_bytes(b'<movie/>')
        else:
            target.write_bytes(b'<movie><originaltitle>keep</originaltitle></movie>')
        keep=target.read_bytes()
        assert not post('repair-nfo', initial, [r['key']], confirmed=True)['success']
        assert target.read_bytes()==keep
    else:
        assert not initial['nfo_repairs']
    assert not calls and p.exists()


def test_failed_nfo_transaction_restores_existing_and_new_files_and_titles(batch):
    from core.database import connection

    root, repo, add, calls, post, cfg = batch
    first = add('ABC-123 A', original=None)
    second = add('XYZ-456 B', number='XYZ-456', original='')
    original = second.with_suffix('.nfo').read_bytes()
    report = _finish(post, _start(post, post('preview')))
    ids = [r['key'] for r in sorted(report['nfo_repairs'],key=lambda r:r['number'])]
    db = connection.get_connection(scanner.get_db_path())
    try:
        db.execute("""CREATE TRIGGER fail_second BEFORE UPDATE OF original_title ON videos
                      WHEN OLD.number='XYZ-456' BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        db.commit()
    finally:
        db.close()
    assert not post('repair-nfo', report, ids, confirmed=True)['success']
    assert not first.with_suffix('.nfo').exists() and second.with_suffix('.nfo').read_bytes() == original
    assert not any(row.original_title for row in repo.get_all())
    assert not list(root.rglob('*.tmp')) and len(calls)==2


def test_retry_of_missing_only_never_expands_to_the_library(batch, monkeypatch):
    from core.scrapers.errors import SourceBlocked

    root, repo, add, calls, post, cfg = batch
    add(original='')
    add('AAA-444 春の風', number='AAA-444', original=None)
    add('BBB-333 春の風', number='BBB-333', original='春の風')
    add('CCC-777 日本語', number='CCC-777', original='別の題名')

    def search(code, source, **kw):
        calls.append((code, source))
        if source == 'javdb':
            raise SourceBlocked('fixture')
        return dict(number=code, original_title='春の風')

    monkeypatch.setattr(scanner, 'search_jav', search)
    local = post('preview')
    start = post('online-missing', plan_id=local['plan_id'], confirmed=True, source='javdb')
    failed = _finish(post, start['job_id'])
    assert failed['online']['failed'] == failed['online']['pending'] == 1
    assert failed['online']['total'] == failed['retry_count'] == 2
    assert len(failed['items']) == 2 and not failed['nfo_repairs']
    again = post('online-retry', plan_id=failed['plan_id'], confirmed=True, source='javbus')
    done = _finish(post, again['job_id'])
    assert done['online']['missing_only'] and done['online']['total'] == done['online']['matched'] == 2
    assert done['retry_count'] == 0 and len(done['nfo_repairs']) == 2
    assert calls == [('AAA-444','javdb'), ('AAA-444','javbus'), ('ABC-123','javbus')]


def test_missing_only_revokes_consent_if_the_group_changes(batch):
    root, repo, add, calls, post, cfg = batch
    p = add(original='')
    local = post('preview')
    p.with_suffix('.nfo').write_bytes(b'<movie><originaltitle>AB</originaltitle></movie>')
    result = post('online-missing', plan_id=local['plan_id'], confirmed=True)
    assert not calls and result['error'] == 'changed'


def test_unrelated_or_shared_sidecar_cannot_be_created_in_a_flat_library(library):
    root, repo, add, calls, post, cfg = library
    p = add('ABC-123 春の風', original=None, db_original='春の風', folder='.')
    assert len(post('preview')['nfo_repairs']) == 1
    p.with_suffix('.mkv').write_bytes(b'other')
    assert post('preview')['nfo_repairs'] == []
    p.with_suffix('.mkv').unlink()
    (root / 'ABC-123 別名.nfo').write_bytes(b'<movie><num>ABC-123</num></movie>')
    assert post('preview')['nfo_repairs'] == []
    assert not calls


def test_checked_manual_name_cannot_silently_offer_a_conflicting_cached_nfo(batch):
    root, repo, add, calls, post, cfg = batch
    p = add(original='')
    assert _finish(post, _start(post, post('preview')))['online']['matched'] == 1
    hand = post('lookup', post('preview'), title='手入力の題名')
    assert post('apply', hand)['success']
    local = post('preview')
    assert local['items'] == [] and local['nfo_repairs'] == []
    assert not p.exists() and len(calls)==1


def test_original_cache_expires_rejects_bad_rows_and_has_a_size_limit(tmp_path, monkeypatch):
    from core import mobile_name_online as online

    db = tmp_path / 'test.sqlite'
    clock = [1000]
    monkeypatch.setattr(online, '_clock', lambda: clock[0])
    monkeypatch.setattr(online, 'CACHE_LIMIT', 2)
    cache = online.TitleCache(db)
    cache.store('javdb', 'AAA-123', '冬の空')
    clock[0] += 1
    cache.store('javbus', 'BBB-123', '海の歌')
    clock[0] += 1
    cache.store('javdb', 'CCC-123', '夏の風')
    codes = {'AAA-123', 'BBB-123', 'CCC-123'}
    assert set(cache.read(('javdb',), codes)) == {'CCC-123'}
    assert set(cache.read(('javdb', 'javbus'), codes)) == {'BBB-123', 'CCC-123'}
    cache.store('javbus', 'AAA-123', 'BBB-123 誤り')
    assert not cache.read(('javbus',), {'AAA-123'})
    clock[0] += online.CACHE_TTL + 1
    assert not cache.read(('javdb', 'javbus'), codes)
    cache.path.write_bytes(b'bad sqlite')
    cache.store('javdb', 'CCC-123', '夏の風')
    assert not cache.read(('javdb',), codes)


def test_online_counters_hit_first_and_blocked_source_does_not_consume_pending(batch, monkeypatch):
    from core.scrapers.source_health import VersionRejected
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    for n in ['AAA-123', 'BBB-123', 'CCC-123', 'DDD-123', 'ZZZ-123']:
        add(n + ' 元の名', number=n)
    online.TitleCache(scanner.get_db_path()).store('javdb', 'ZZZ-123', '新しい名')

    def search(n, **kw):
        calls.append(n)
        if n == 'AAA-123':
            return {'number': n, 'title': '中文翻译'}
        if n == 'BBB-123':
            raise VersionRejected('secret')
        pytest.fail('suspended, pending or cached lookup was issued')

    monkeypatch.setattr(scanner, 'search_jav', search)
    start = post('online-start', plan_id=post('preview')['plan_id'], source='javdb', confirmed=True)
    report = _finish(post, start['job_id'])
    s = report['online']
    assert s['failed'] == 1 and s['unverified'] == 1 and s['pending'] == 2
    assert s['done'] == 3 and s['matched'] == s['cached'] == 1 and s['total'] == 5
    assert s['state'] == 'interrupted' and s['stop_reason'] == 'version_rejected'
    assert s['matched'] + s['failed'] + s['unverified'] + s['pending'] == s['total']
    assert report['retry_count'] == 4 and 'secret' not in str(report)
    assert calls == ['AAA-123', 'BBB-123']
    assert {v['number']: v['reason'] for v in report['items'] if v['status'] == 'missing'} == {
        'AAA-123': 'unverified',
        'BBB-123': 'version_rejected',
        'CCC-123': 'not_checked',
        'DDD-123': 'not_checked',
    }
    calls.clear()

    def retry(n, **kw):
        calls.append(n)
        return {'number': n, 'original_title': '京都物語'}

    monkeypatch.setattr(scanner, 'search_jav', retry)
    result = _finish(post, _start(post, report, 'online-retry'))
    assert result['online']['matched'] == 5 and result['online']['reused'] == 1
    assert result['retry_count'] == 0 and calls == ['AAA-123', 'BBB-123', 'CCC-123', 'DDD-123']


def test_unconfirmed_and_failed_lookups_are_never_cached(batch, monkeypatch):
    root, repo, add, calls, post, cfg = batch
    for n in ['AAA-123', 'BBB-123', 'CCC-123', 'DDD-123']:
        add(n + ' 元の名', number=n)

    def search(n, **kw):
        calls.append(n)
        if n == 'AAA-123':
            return {'number': 'XYZ-999', 'title': '夏の雨'}
        if n == 'BBB-123':
            raise TimeoutError('detail')
        if n == 'CCC-123':
            return None
        return dict(number=n, original_title='日文原名')

    monkeypatch.setattr(scanner, 'search_jav', search)
    for hits in [0, 1]:
        start = post('online-start', plan_id=post('preview')['plan_id'], source='javdb', confirmed=True)
        result = _finish(post, start['job_id'])
        s = result['online']
        assert (s['failed'], s['unverified'], s['matched'], s['pending']) == (1, 2, 1, 0)
        assert s['cached'] == hits and result['retry_count'] == 3
    assert len(calls) == 7 and calls.count('DDD-123') == 1


def test_all_hits_finish_in_start_response_and_still_revalidate_current_catalog(batch, monkeypatch):
    from core import mobile_name_online as online

    root, repo, add, calls, post, cfg = batch
    add()
    local = post('preview')
    online.TitleCache(scanner.get_db_path()).store('javbus', 'ABC-123', '春の風')
    info = post('online-start', plan_id=local['plan_id'], confirmed=True)
    assert info['state'] == 'completed' and info['cached'] == 1 and info['done'] == 1
    assert not calls
    result = _finish(post, info['job_id'])
    assert result['items'][0]['new_folder'] == 'ABC-123 春の風'
    add('XYZ-234 海の声', number='XYZ-234')
    assert post('online-start', plan_id=local['plan_id'], confirmed=True)['error'] == 'changed'
    assert not calls


def test_online_skip_unsupported_catalogues_and_keep_prior_failure_on_interruption(batch, monkeypatch):
    from core.scrapers.errors import SourceBlocked

    root, repo, add, calls, post, cfg = batch
    from core import mobile_name_online as online

    monkeypatch.setattr(online, 'providers', lambda: ('javbus', 'fc2', 'heyzo', 'd2pass'))
    for n in ['AAA-123', 'BBB-123', 'CCC-123']:
        add(n + ' 元の名', number=n)

    def query(n, source, **kw):
        calls.append((n, source))
        if n == 'BBB-123':
            raise TimeoutError('timeout')
        return None

    monkeypatch.setattr(scanner, 'search_jav', query)
    first = _finish(post, _start(post, post('preview')))
    assert calls == [(n, 'javbus') for n in ['AAA-123', 'BBB-123', 'CCC-123']]
    assert first['online']['unverified'] == 2 and first['online']['failed'] == 1

    def blocked(n, **kw):
        raise SourceBlocked('blocked')

    monkeypatch.setattr(scanner, 'search_jav', blocked)
    info = post('online-retry', plan_id=first['plan_id'], confirmed=True, source='javbus')
    s = _finish(post, info['job_id'])['online']
    assert s['failed'] == 2 and s['unverified'] == 1 and s['pending'] == 0
    assert s['state'] == 'interrupted' and s['stop_reason'] == 'blocked'

import os
from pathlib import Path

import pytest

from core import organizer
from core.android_storage import AndroidStorageWriteError


def group(tmp_path, monkeypatch):
    video = tmp_path / 'old.mkv'
    video.write_bytes(b'video')
    for lang in ('en', 'zh'):
        (tmp_path / f'old.{lang}.srt').write_bytes(lang.encode())
    monkeypatch.setattr(organizer, 'generate_nfo', lambda **kw: True)
    return lambda: organizer.organize_file(
        str(video), {'number': 'ABC-123', 'title': 'Title'},
        {'create_folder': False, 'filename_format': '{num}', 'download_cover': False},
    )


def test_move_translations(tmp_path, monkeypatch):
    assert group(tmp_path, monkeypatch)()['success']
    assert (tmp_path / 'ABC-123.mkv').read_bytes() == b'video'
    for lang in ('en', 'zh'):
        assert (tmp_path / f'ABC-123.{lang}.srt').read_bytes() == lang.encode()
    assert not list(tmp_path.glob('old.*'))


@pytest.mark.parametrize('content', [b'', b'other translation'])
def test_conflicting_subtitle_preserves_group(tmp_path, monkeypatch, content):
    run = group(tmp_path, monkeypatch)
    conflict = tmp_path / 'ABC-123.en.srt'
    conflict.write_bytes(content)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    result = run()
    assert not result['success'] and result['duplicate_target'] == conflict.name
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_failed_movie_move_restores_translations(tmp_path, monkeypatch):
    run = group(tmp_path, monkeypatch)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    move = organizer.atomic_move

    def deny_movie(src, dst):
        if str(src).endswith('.mkv'):
            raise PermissionError('denied')
        move(src, dst)

    monkeypatch.setattr(organizer, 'atomic_move', deny_movie)
    assert not run()['success']
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_saf_collision_never_uses_direct_move(tmp_path, monkeypatch):
    run = group(tmp_path, monkeypatch)

    def deny(*args):
        raise PermissionError('denied')

    def collision(source, target):
        Path(target).write_bytes(b'existing')
        raise AndroidStorageWriteError('target_exists')

    monkeypatch.setattr(os, 'open', deny)
    monkeypatch.setattr(organizer.android_storage, 'move_via_saf', collision)
    monkeypatch.setattr(organizer, 'atomic_move', lambda *_: pytest.fail('unsafe fallback'))
    result = run()
    assert not result['success'] and result['duplicate']
    assert (tmp_path / result['duplicate_target']).read_bytes() == b'existing'
    assert len(list(tmp_path.glob('old.*'))) == 3


@pytest.mark.parametrize('reserve', [True, False])
def test_restore_failure_is_not_a_retryable_collision(tmp_path, monkeypatch, reserve):
    calls = []

    def fail(*args):
        calls.append(args)
        raise AndroidStorageWriteError('target_exists, restore_failed')

    def denied(*args):
        raise PermissionError('denied')

    if not reserve:
        monkeypatch.setattr(os, 'open', denied)
    monkeypatch.setattr(organizer, 'atomic_move', fail)
    monkeypatch.setattr(organizer.android_storage, 'move_via_saf', fail)
    with pytest.raises(AndroidStorageWriteError, match='restore_failed'):
        organizer._move_new_file(str(tmp_path / 'original'), str(tmp_path / 'new'))
    assert len(calls) == 1


def test_cleanup_preserves_unrelated_empty_file(tmp_path, monkeypatch):
    original = tmp_path / 'src'
    original.write_bytes(b'original')
    target = tmp_path / 'dst'
    competing = tmp_path / 'other'
    competing.touch()

    def replace_reservation(src, dst):
        os.replace(competing, dst)
        raise AndroidStorageWriteError('target_exists')

    monkeypatch.setattr(organizer, 'atomic_move', replace_reservation)
    with pytest.raises(AndroidStorageWriteError):
        organizer._move_new_file(str(original), str(target))
    assert target.read_bytes() == b'' and original.read_bytes() == b'original'

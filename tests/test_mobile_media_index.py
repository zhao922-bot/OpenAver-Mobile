"""Metadata is opt-in per visible library, private, resumable and read only."""
import threading
import os
import time
from types import SimpleNamespace

import pytest

from core import mobile_media as media
from core.path_utils import to_file_uri


def sample(p, data=b"sample"):
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    return SimpleNamespace(path=to_file_uri(str(p)), mtime=p.stat().st_mtime, size_bytes=len(data))


def settings(root, readonly=False):
    return {"gallery": {"directories": [{"path": str(root), "readonly": readonly}]}}


def finished(index):
    deadline = time.monotonic()+5
    while index.status()['pending'] and time.monotonic() < deadline:
        time.sleep(.015)
    assert not index.status()['pending']


@pytest.mark.parametrize("wh,tier", [
    ((7680,3840),'8K'), ((3840,1600),'4K'), ((2160,3840),'4K'),
    ((2560,1440),'2K'), ((1920,1080),'FHD'), ((1280,540),'HD'), ((720,480),'SD'),
])
def test_tier_uses_real_file_dimensions_not_name(wh, tier):
    assert media.quality(*wh) == tier


def test_private_cache_avoids_second_probe_and_rechecks_changed_files(tmp_path):
    root = tmp_path / 'movies'
    a = sample(root/'ABC-123-8K.mp4')
    other = sample(tmp_path/'elsewhere'/'DEF-123.mp4')
    pointer = sample(root/'GHI-123.strm')
    cache = tmp_path/'private.db'
    calls = []
    def reader(path):
        calls.append(path)
        return dict(width=1920, height=1080, codec='H.264', duration_ms=81000, fps=29.97,
                    audio_codec='AAC', audio_tracks=2, audio_channels=6)
    idx = media.MediaIndex(cache, reader)
    idx.register([a,other,pointer], settings(root))
    assert calls == [] and idx.status()['pending'] == 1
    idx.pulse(active=True)
    finished(idx)
    assert calls == [str(root/'ABC-123-8K.mp4')]
    assert idx.snapshot()[a.path]['tier'] == 'FHD'
    assert idx.snapshot()[a.path]['duration_ms'] == 81000
    assert len(list(root.iterdir())) == 2
    idx = media.MediaIndex(cache, reader)
    idx.register([a],settings(root))
    assert not idx.status()['pending'] and idx.snapshot()[a.path]['fps'] == 29.97
    audio = idx.snapshot()[a.path]
    assert (audio['audio_codec'], audio['audio_tracks'], audio['audio_channels']) == ('AAC', 2, 6)
    changed = sample(root/'ABC-123-8K.mp4', b'replacement')
    idx.register([changed],settings(root))
    assert a.path not in idx.snapshot()
    idx.pulse(active=True)
    finished(idx)
    assert len(calls) == 2
    idx.register([],settings(root))
    assert idx.snapshot() == {}


def test_unreadable_is_not_retried_until_requested(tmp_path):
    root = tmp_path/'gallery'
    a = sample(root/'one.mkv')
    called = []
    def reader(path):
        called.append(path)
        if len(called)==1:
            raise OSError("invalid file")
        return {'width':3840,'height':2160,'duration_ms':5500}
    idx = media.MediaIndex(tmp_path/'cache.db', reader)
    idx.register([a], settings(root))
    idx.pulse(active=True)
    finished(idx)
    assert idx.status()['failed']==1
    idx.register([a],settings(root))
    assert not idx.status()['pending']
    idx.pulse(active=True,retry=True)
    finished(idx)
    assert idx.status()['ready']==1 and idx.snapshot()[a.path]['tier']=='4K'


@pytest.mark.parametrize('drift', ['mtime', 'size'])
def test_stable_local_file_wins_over_stale_index_and_can_reuse_actual_stamp(tmp_path, drift, capsys):
    root = tmp_path / 'videos'
    video = root / 'private-filename.mp4'
    row = sample(video)
    past = int(time.time()) - 3600
    os.utime(video, (past, past))
    row.mtime = past - 120 if drift == 'mtime' else past
    if drift == 'size':
        row.size_bytes += 1
    called = []
    def reader(path):
        called.append(path)
        return dict(width=1280, height=720)
    for _ in range(2):
        idx = media.MediaIndex(tmp_path / 'facts.db', reader)
        idx.register([row], settings(root))
        idx.pulse(active=True)
        finished(idx)
        assert idx.status()['ready'] == 1
        assert (video.stat().st_mtime, video.read_bytes()) == (past, b'sample')
        idx.stop()
    assert len(called) == 1
    log = capsys.readouterr().out
    assert 'OA_MEDIA' in log and drift in log and 'private-filename' not in log and str(root) not in log


def test_changing_or_missing_file_logs_anonymous_reason_and_never_reuses_an_error(tmp_path, capsys):
    root = tmp_path / 'videos'
    video = root / 'private-in-progress.mp4'
    row = sample(video)
    row.size_bytes += 42
    marked = sample(root / 'sensitive.mp4')
    (root / 'sensitive.mp4').unlink()
    called = []
    idx = media.MediaIndex(tmp_path / 'facts.db', lambda path: called.append(path))
    idx.register([row, marked], settings(root))
    idx.pulse(active=True)
    finished(idx)
    assert idx.status()['failed'] == 2 and not called
    log = capsys.readouterr().out
    assert 'changing' in log and 'missing' in log
    assert 'sensitive' not in log and 'private-in-progress' not in log
    reopened = media.MediaIndex(tmp_path / 'facts.db')
    reopened.register([row, marked], settings(root))
    assert reopened.status()['pending'] == 2


def test_removed_source_or_replaced_file_during_read_never_commits(tmp_path):
    root=tmp_path/'gallery'
    a=sample(root/'one.mp4')
    def reader(path):
        (root/'one.mp4').write_bytes(b'new content')
        return {'width':3840,'height':2160}
    index=media.MediaIndex(tmp_path/'cache.db',reader)
    index.register([a],settings(root))
    index.pulse(active=True)
    finished(index)
    assert index.status()['ready']==0 and not index.snapshot().get(a.path,{}).get('tier')


def test_foreground_lease_pauses_between_files_and_duplicate_registration_is_coalesced(tmp_path):
    root=tmp_path/'gallery'
    rows=[sample(root/'a.mp4'),sample(root/'b.mp4')]
    calls=[]
    started,go=threading.Event(),threading.Event()
    def reader(path):
        calls.append(path)
        started.set()
        go.wait(3)
        return {'width':1920,'height':1080}
    index=media.MediaIndex(tmp_path/'cache.db', reader)
    index.register(rows,settings(root))
    index.pulse(active=True)
    assert started.wait(3)
    index.pulse(active=False)
    index.register(rows,settings(root))
    go.set()
    limit=time.monotonic()+3
    while time.monotonic()<limit and index.status()['pending']>1:
        time.sleep(.02)
    assert index.status()['pending']==1 and len(calls)==1
    index.pulse(active=True)
    finished(index)
    assert len(calls)==2


def test_filtered_refresh_cannot_retain_a_disabled_root(tmp_path):
    old = sample(tmp_path/'old'/'a.mp4')
    new = sample(tmp_path/'new'/'b.mp4')
    index = media.MediaIndex(tmp_path/'facts.sqlite', lambda _: {})
    index.register([old], settings(tmp_path/'old'))
    index.register([new], settings(tmp_path/'new'), partial=True)
    assert index.status()['total'] == 1
    assert not index.choose(old.path)
    assert index.choose(new.path)


def test_readonly_source_is_never_probed_by_default(tmp_path):
    root=tmp_path/'photos'
    idx=media.MediaIndex(tmp_path/'cache.db',lambda p: pytest.fail(p))
    idx.register([sample(root/'one.mp4')], settings(root, True))
    assert idx.status()['pending']==0 and idx.status()['skipped']==1

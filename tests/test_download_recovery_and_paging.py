"""Fault injection and bridge traffic tests. All content stays in tmp_path."""
import errno
import json
import threading
import time

import pytest

from core import mobile_download as dl


@pytest.fixture
def queue(tmp_path):
    root = tmp_path / 'files'
    root.mkdir()
    q = dl.DownloadQueue(tmp_path, lambda: {'gallery': {'directories': [str(root)]}})
    yield q, root
    q.stop()


def job(root, n=1, state='paused'):
    return dict(id=f'{n:032x}', name=f'Fixture-{n}', root=str(root), url='' if state == 'done'
                else f'https://example.invalid/movie{n}.mp4', state=state, error='', speed=0,
                received=16, total=32, ext='.mp4', resumable=True, owned=True, validator='', meta={})


def full(*args):
    raise OSError(errno.ENOSPC, 'simulated full storage')


def new_part(q, root):
    item = job(root)
    q.items[item['id']] = item
    folder = root / item['name']
    folder.mkdir()
    part = dl._part(folder, item)
    part.write_bytes(b'x' * 16)
    q._save()
    return item, part


def test_remove_first_write_failure_preserves_both_record_and_prefix(queue, monkeypatch):
    q, root = queue
    item, part = new_part(q, root)
    with monkeypatch.context() as patch:
        patch.setattr(dl, 'atomic_snapshot', full)
        with pytest.raises(dl.DownloadError):
            q.command('remove', item)
    assert part.read_bytes() == b'x' * 16
    assert q.items[item['id']]['state'] == 'paused'
    reopened = dl.DownloadQueue(q.journal.parent, q.config)
    assert reopened.items[item['id']]['state'] == 'paused'


@pytest.mark.parametrize('phase', ['before', 'after'])
def test_interrupted_removal_finishes_on_reopen_without_touching_other_files(queue, monkeypatch, phase):
    q, root = queue
    item, part = new_part(q, root)
    unrelated = part.parent / 'keep.mp4'
    unrelated.write_bytes(b'Keep')
    class Interrupt(BaseException):
        pass
    def interrupt(path):
        if phase == 'after':
            path.unlink()
        raise Interrupt
    with monkeypatch.context() as patch:
        patch.setattr(dl, '_delete_part', interrupt)
        with pytest.raises(Interrupt):
            q.command('remove', {'id': item['id']})
    assert json.loads(q.journal.read_bytes())['items'][0]['state'] == 'removing'
    reopened = dl.DownloadQueue(q.journal.parent, q.config)
    assert not reopened.items and not part.exists() and unrelated.read_bytes() == b'Keep'
    assert not dl.DownloadQueue(q.journal.parent, q.config).items


def test_post_delete_checkpoint_failure_cannot_offer_a_resume(queue, monkeypatch):
    q, root = queue
    item, part = new_part(q, root)
    save = dl.atomic_snapshot
    def inject(path, data):
        if path == q.journal and not part.exists():
            full()
        save(path, data)
    with monkeypatch.context() as patch:
        patch.setattr(dl, 'atomic_snapshot', inject)
        result = q.command('remove', {'id':item['id']})
        assert result['notice'] == 'save_failed' and not result['items']
    assert not part.exists()
    assert not dl.DownloadQueue(q.journal.parent, q.config).items


@pytest.mark.parametrize('automatic', [False, True])
def test_final_checkpoint_failure_blocks_dispatch_until_recovery(queue, monkeypatch, automatic):
    q, root = queue
    started, release, second = threading.Event(), threading.Event(), threading.Event()
    calls = []
    def fake(row, threads):
        calls.append(row['name'])
        if row['name'] == 'one':
            started.set()
            assert release.wait(5)
        else:
            second.set()
        raise dl.DownloadError('network')
    q._download = fake
    q._retry_delays = (.08, .12)
    def create(name):
        return q.command('create', dict(root=str(root), name=name, url=f'https://example.invalid/{name}.mp4'))['id']
    one = create('one')
    assert started.wait(5)
    two = create('two')
    worker = q.workers[one]
    with monkeypatch.context() as patch:
        attempts = []
        def fail(*args):
            attempts.append(1)
            full()
        patch.setattr(dl, 'atomic_snapshot', fail)
        release.set()
        worker.join(5)
        for _ in range(10):
            assert q.command('list', {})['notice'] == 'save_failed'
        assert calls == ['one'] and q.items[two]['state'] == 'queued'
        if not automatic:
            time.sleep(.36)
            assert 1 <= len(attempts) <= 3
            assert not second.is_set()
    if not automatic:
        assert not q.command('recover', {})['notice']
    assert second.wait(3)
    assert calls == ['one', 'two']


def test_incremental_progress_and_history_are_independent(queue):
    q, root = queue
    for i in range(1000):
        row = job(root, i + 10, 'done')
        q.items[row['id']] = row
    active = job(root, state='running')
    q.items[active['id']] = active
    q._save()
    assert q.journal.stat().st_size < 36000
    cold = q.command('list', {'compact': True})
    assert 1 < len(cold['items']) <= 51 and cold['history_before']
    active['received'] = 24
    q._save()
    delta = q.command('list', {'compact':True, 'revision':cold['revision']})
    assert not delta['reset'] and len(delta['items']) == 1
    assert delta['items'][0]['received'] == 24 and len(json.dumps(delta)) < 2500
    assert 'example.invalid' not in json.dumps(delta)
    page = q.command('list', {'compact':True, 'revision':delta['revision'], 'before':cold['history_before']})
    assert {v['id'] for v in page['items'] if v['state']=='done'}.isdisjoint(v['id'] for v in cold['items'])
    active.update(state='done', url='', path='file:///fixture.mp4')
    q._save()
    done = q.command('list', {'compact':True, 'revision':page['revision']})
    assert done['completed'] == [active['id']]
    again = q.command('list', {'compact':True, 'revision':done['revision']})
    assert not again['items'] and not again['completed']
    dropped = q.command('remove', {'id':row['id'], 'compact': True, 'revision':again['revision']})
    assert dropped['removed'] == [row['id']]
    assert len(q.command('list', {})['items']) == 1000
    restored = dl.DownloadQueue(q.journal.parent, q.config)
    assert list(restored.items) == list(q.items)
    assert restored.command('list', {'compact':True, 'revision':dropped['revision']})['reset']


def test_damaged_completed_page_keeps_other_history_and_active_resume(queue):
    q, root = queue
    for i in range(1, 180):
        row = job(root, i, "done")
        q.items[row["id"]] = row
    paused = job(root, 300)
    q.items[paused["id"]] = paused
    q._save()
    pages = json.loads(q.journal.read_bytes())["history"]
    assert len(pages) == 2
    damaged = q.journal.parent / pages[0]
    damaged.write_bytes(b"truncated")
    restored = dl.DownloadQueue(q.journal.parent, q.config)
    assert restored.notice == "partial"
    assert restored.items[paused["id"]]["received"] == 16
    assert len(restored.items) == 180 - 128
    restored._save()
    assert damaged.read_bytes() == b"truncated"
    assert list(dl.DownloadQueue(q.journal.parent, q.config).items) == list(restored.items)


def test_old_queue_migrates_once_and_keeps_immutable_history_on_restart(queue, monkeypatch):
    q, root = queue
    old = [job(root, i, "done") for i in range(400)] + [job(root, 1000)]
    q.journal.write_text(json.dumps(old), encoding="utf8")
    first = dl.DownloadQueue(q.journal.parent, q.config)
    first._save()
    pages = json.loads(q.journal.read_bytes())["history"]
    assert len(pages) == 4
    restored = dl.DownloadQueue(q.journal.parent, q.config)
    assert list(restored.items) == [v["id"] for v in old]
    writes = []
    save = dl.atomic_snapshot
    def track(target, data):
        if target.name.startswith("video-history-"):
            writes.append(target.name)
        save(target, data)
    monkeypatch.setattr(dl, 'atomic_snapshot', track)
    restored._save()
    assert not writes
    restored.command("remove", {"id": old[99]["id"]})
    assert len(writes) == 1
    remaining = dl.DownloadQueue(q.journal.parent, q.config)
    assert list(remaining.items) == [v["id"] for v in old if v["id"] != old[99]["id"]]


def test_settings_failure_with_supplied_id_rolls_back_without_mutating_item(queue, monkeypatch):
    q, root = queue
    paused, part = new_part(q, root)
    original, previous = paused.copy(), q.settings.copy()
    monkeypatch.setattr(dl, 'atomic_snapshot', full)
    with pytest.raises(dl.DownloadError, match="io"):
        q.command("settings", {**previous, "max_files": 3, "id": paused["id"]})
    assert previous == q.settings and original == paused and part.is_file()


def test_unstarted_queue_is_only_sent_on_transition(queue):
    q, root = queue
    for i in range(250):
        row = job(root, i, "queued")
        q.items[row["id"]] = row
    active = job(root, 300, 'running')
    q.items[active["id"]] = active
    q._save()
    cold = q.command("list", {"compact": True})
    assert len(cold["items"]) == 251
    active["received"] += 2
    delta = q.command("list", {"compact": True, "revision": cold["revision"]})
    assert [v["id"] for v in delta["items"]] == [active["id"]]
    row["state"] = "paused"
    q._save()
    delta = q.command("list", {"compact": True, "revision": delta["revision"]})
    assert {v["id"] for v in delta["items"]} == {row["id"], active["id"]}

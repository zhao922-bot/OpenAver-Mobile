"""Local scan, sidecar discovery and saved-batch recovery regressions."""
import os
from pathlib import Path
from unittest.mock import Mock

from core import db_inflow, gallery_scanner as scanner, plot_backfill as plots
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri


def uri(path):
    return to_file_uri(str(path))


def test_direct_scan_prunes_only_within_complete_online_root(tmp_path, monkeypatch):
    db = tmp_path / 'library.db'
    init_db(db)
    repo = VideoRepository(db)
    live = tmp_path / 'library'
    live.mkdir()
    (live / 'ABC-100.mp4').touch()
    stale = uri(live / 'missing.mp4')
    other = tmp_path / 'library-offline'
    offline = uri(other / 'XYZ-201.mp4')
    sample = uri(other / 'extrafanart' / 'fanart1.jpg')
    repo.upsert(Video(path=stale))
    repo.upsert(Video(path=offline, sample_images=[sample], user_tags=['Keep']))
    blocked = live / 'unreadable'
    blocked.mkdir()
    scan = os.scandir

    def partial(path):
        if Path(path) == blocked:
            raise PermissionError('unavailable directory')
        return scan(path)

    monkeypatch.setattr(scanner, 'requires_face_detection', lambda *_: False)
    with monkeypatch.context() as patch:
        patch.setattr(os, 'scandir', partial)
        assert scanner.VideoScanner().scan_to_sqlite(str(live), db)['deleted'] == 0
    assert repo.get_by_path(stale) is not None
    assert scanner.VideoScanner().scan_to_sqlite(str(live), db)['deleted'] == 1
    assert repo.get_by_path(stale) is None
    row = repo.get_by_path(offline)
    assert (row.sample_images, row.user_tags) == ([sample], ['Keep'])


def test_direct_scan_preserves_row_when_only_managed_output_is_offline(tmp_path, monkeypatch):
    db = tmp_path / 'gallery.db'
    init_db(db)
    repo = VideoRepository(db)
    source = tmp_path / 'source'
    source.mkdir()
    video = source / 'ABC-300.mp4'
    video.touch()
    output = tmp_path / 'detached' / 'ABC-300'
    sample = uri(output / 'extrafanart' / '01.jpg')
    repo.upsert(Video(path=uri(video), output_dir=uri(output), sample_images=[sample],
                      nfo_mtime=1234, cover_path=uri(output / 'cover.jpg')))
    monkeypatch.setattr(scanner, 'requires_face_detection', lambda *_: False)
    result = scanner.VideoScanner().scan_to_sqlite(str(source), db)
    assert result['updated'] == 0
    row = repo.get_by_path(uri(video))
    assert (row.sample_images, row.nfo_mtime, row.cover_path) == ([sample], 1234, uri(output / 'cover.jpg'))


def test_whole_library_cleanup_requires_evidence_of_local_deletion(tmp_path):
    db = tmp_path / 'gallery.db'
    init_db(db)
    repo = VideoRepository(db)
    live = tmp_path / 'ABC-100.mp4'
    live.touch()
    present = tmp_path / 'present.jpg'
    present.touch()
    missing = uri(tmp_path / 'gone.jpg')
    offline_sample = uri(tmp_path / 'detached' / 'cover.jpg')
    repo.upsert(Video(path=uri(live), sample_images=[uri(present), missing, offline_sample]))
    offline_video = uri(tmp_path / 'detached' / 'XYZ-123.mp4')
    repo.upsert(Video(path=offline_video, sample_images=[missing]))
    managed = tmp_path / 'XYZ-400.mp4'
    managed.touch()
    repo.upsert(Video(path=uri(managed), output_dir=uri(tmp_path / 'offline-output'), sample_images=[missing]))
    assert scanner._run_sample_images_cleanup_pass(repo) == 1
    assert repo.get_by_path(uri(live)).sample_images == [uri(present), offline_sample]
    for owner in (offline_video, uri(managed)):
        assert repo.get_by_path(owner).sample_images == [missing]


def test_fast_scan_and_inflow_use_same_mixed_case_nfo(tmp_path, monkeypatch):
    video = tmp_path / 'abc-123.mp4'
    video.touch()
    nfo = tmp_path / 'ABC-123.NFO'
    nfo.write_text('<movie><title>Local title</title></movie>')
    os.utime(nfo, (1600000000, 1600000000))
    result, = scanner.fast_scan_directory(str(tmp_path), {'.mp4'})
    assert result['nfo_mtime'] == nfo.stat().st_mtime
    repo = Mock()
    monkeypatch.setattr(db_inflow, 'VideoRepository', lambda: repo)
    monkeypatch.setattr(db_inflow, 'load_config', lambda: {'gallery': {'directories': [str(tmp_path)]}})
    assert db_inflow.try_inflow_upsert(str(video)) == 'synced'
    written = repo.repath.call_args.args[-1]
    assert written.nfo_mtime == nfo.stat().st_mtime
    assert 'Local title' in written.title


def test_disappearing_batch_does_not_hide_newest_remaining_scope(tmp_path, monkeypatch):
    db = tmp_path / 'library.db'
    pending = []
    for number, stamp in [('ABC-123', 100), ('ABC-456', 200), ('ABC-789', 300)]:
        nfo = tmp_path / (number + '.nfo')
        nfo.write_text('<movie><plot>source</plot><originalplot>source</originalplot></movie>')
        candidate = plots.PlotBackfillCandidate(number, number, 'title', (number,), ((str(nfo), (number,)),))
        batch = plots.PlotTranslationBatch(db)
        batch.add(candidate, candidate.nfo_targets, 'source')
        os.utime(batch.path, (stamp, stamp))
        pending.append(batch)
    original_stat = Path.stat

    def racing_stat(path, *args, **kwargs):
        if path == pending[-1].path:
            raise FileNotFoundError('batch removed after enumeration')
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'stat', racing_stat)
    monkeypatch.setattr(plots, 'plot_needs_translation', lambda *a, **kw: True)
    rows = plots.pending_plot_translation_batches(db, 'en')
    assert [r['batch_id'] for r in rows] == [pending[1].id, pending[0].id]

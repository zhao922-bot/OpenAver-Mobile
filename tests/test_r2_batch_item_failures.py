"""A single failed library item must leave the following item runnable."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import auto_organize as auto, enricher, readonly_producer as producer
from core.android_storage import AndroidStorageWriteError
from core.database import Video, VideoRepository, init_db
from core.path_utils import to_file_uri


@pytest.mark.parametrize('failure', ['smart_search', 'search_jav', 'organize'])
def test_auto_organize_continues_after_transient_file_failure(tmp_path, monkeypatch, failure):
    files = [str(tmp_path / (number + '.mp4')) for number in ('ABC-123', 'ABC-456')]
    monkeypatch.setattr(auto, 'resolve_favorite_folder', lambda config: str(tmp_path))
    monkeypatch.setattr(auto, 'list_favorite_video_files', lambda *a: files)
    monkeypatch.setattr(auto, 'detect_nfo', lambda *a, **kw: {})
    monkeypatch.setattr(auto, '_memory_says_skip', lambda *a: False)
    remember = Mock()
    monkeypatch.setattr(auto, '_remember_failure', remember)
    monkeypatch.setattr(auto, 'is_uncensored_mode_effective', lambda config: False)
    monkeypatch.setattr(auto, 'is_number_format', lambda number: failure != 'search_jav')
    def search(number, **kwargs):
        if number == 'ABC-123' and failure != 'organize':
            raise RuntimeError('lookup unavailable')
        return {'number': number}
    monkeypatch.setattr(auto, 'smart_search', lambda n, **kw: [search(n, **kw)])
    monkeypatch.setattr(auto, 'search_jav', search)
    def organize(path, meta, config):
        if failure == 'organize' and path == files[0]:
            raise OSError('file unavailable')
        return {'success': True, 'cover_path': 'local.jpg'}
    monkeypatch.setattr(auto, 'organize_file', organize)
    monkeypatch.setattr(auto.organize_failures, 'clear_on_success', lambda n: None)
    monkeypatch.setattr(auto.post_ingest, 'begin_round', lambda: None)
    monkeypatch.setattr(auto, 'reconcile_wishlist', lambda: [])
    started = []
    result = auto.run_one_round({}, on_file_start=started.append)
    assert started == ['ABC-123', 'ABC-456']
    assert (result['failed'], result['added']) == (['ABC-123'], ['ABC-456'])
    assert result['newly_recorded'] == 0
    remember.assert_not_called()


@pytest.mark.parametrize('failure', ['plan', 'stub'])
def test_readonly_producer_emits_one_outcome_per_item_after_failure(tmp_path, monkeypatch, failure):
    files = [dict(path=str(tmp_path / (n + '.mp4')), mtime=12, size=40) for n in ('ABC-123', 'ABC-456')]
    source = SimpleNamespace(path=str(tmp_path), readonly=True, output_path=str(tmp_path / 'out'))
    repo = Mock()
    repo.get_attempted_index.return_value = {}
    repo.get_empty_focal_candidates.return_value = []
    repo.get_all.return_value = []
    monkeypatch.setattr(producer, '_list_source_videos', lambda *a, **kw: files)
    def plan(path, number, *args, **kwargs):
        if path == files[0]['path']:
            if failure == 'plan':
                raise OSError('unreadable sidecar')
            return None, ('none',)
        return {'number':number}, ('none',)
    monkeypatch.setattr(producer, 'resolve_ingest_plan', plan)
    stub = Mock(side_effect=OSError('row unavailable'))
    monkeypatch.setattr(producer, '_readonly_stub_not_found', stub)
    monkeypatch.setattr(producer, '_produce_one', lambda *a, **kw: (tmp_path / 'done', {}))
    seen = []
    result = producer.produce_source(source, {'scraper': {'external_manager':'jellyfin'}}, repo, on_progress=seen.append)
    assert result.outcomes == seen
    assert [(x.number, x.status) for x in seen] == [('ABC-123', 'failed'), ('ABC-456', 'created')]
    assert (result.failed, result.created, result.no_scrape) == (1, 1, 0)
    assert stub.call_count == int(failure == 'stub')


@pytest.mark.parametrize('manager,stage', [('off','_write_nfo'), ('off','_write_cover'),
    ('jellyfin','_write_cover'), ('jellyfin','_write_external_images'),
    ('jellyfin','_write_nfo'), ('off','_write_extrafanart')])
def test_enrich_reports_storage_failure_and_can_process_next_item(tmp_path, monkeypatch, manager, stage):
    db = tmp_path / 'library.db'
    init_db(db)
    repo = VideoRepository(db)
    monkeypatch.setattr(enricher, 'VideoRepository', lambda: repo)
    for name, value in [('_write_nfo', True), ('_write_cover', True),
                        ('_write_external_images', {'poster':True, 'fanart':True}),
                        ('_write_extrafanart', enricher.ExtrafanartResult([], 0, 0, 0, 0))]:
        mock = Mock(return_value=value)
        if name == stage:
            mock.side_effect = [AndroidStorageWriteError('local write unavailable'), value]
        monkeypatch.setattr(enricher, name, mock)
    results = []
    for number in ('ABC-123', 'ABC-456'):
        video = tmp_path / (number + '.mp4')
        video.touch()
        uri = to_file_uri(str(video))
        repo.upsert(Video(path=uri, number=number, title='Existing'))
        results.append(enricher.enrich_single(uri, number, mode='db_to_sidecar', external_manager=manager, locale='en'))
    failed, completed = results
    assert not failed.success and failed.reason == 'error' and failed.error
    assert failed.nfo_written == (manager == 'off' and stage != '_write_nfo')
    assert completed.success and completed.nfo_written

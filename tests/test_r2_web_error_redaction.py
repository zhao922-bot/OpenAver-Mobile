import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from web.routers import gemini, openai_translate, scanner, scraper


@pytest.mark.parametrize('provider', ['gemini', 'openai'])
def test_model_lookup_logs_only_exception_class(monkeypatch, caplog, provider):
    marker = 'private-fixture-marker'
    module = gemini if provider == 'gemini' else openai_translate
    monkeypatch.setattr(module, 'load_config', lambda: {})
    monkeypatch.setattr(module.httpx, 'AsyncClient', Mock(side_effect=ValueError(marker)))
    if provider == 'gemini':
        response = asyncio.run(gemini.test_gemini_connection(gemini.TestRequest(api_key='fixture')))
    else:
        response = asyncio.run(openai_translate.fetch_openai_models(openai_translate.ModelsRequest(base_url='http://localhost:1234/v1')))
    assert not response.success
    assert 'ValueError' in caplog.text
    assert marker not in caplog.text + repr(response)


def test_readonly_samples_write_error_preserves_code_only(monkeypatch, caplog):
    monkeypatch.setattr(scraper, 'load_config', lambda: {})
    monkeypatch.setattr(scraper, 'resolve_owning_output_root', lambda *_: ('src', '/out', 'uri'))
    monkeypatch.setattr(scraper, 'search_jav', lambda *a, **k: {'sample_images': ['fixture']})
    monkeypatch.setattr(scraper, 'uri_to_local_fs_path', lambda *_: 'video')
    repo = Mock()
    repo.get_by_path.return_value = SimpleNamespace(path='file:///video', size_bytes=1, mtime=0)
    monkeypatch.setattr(scraper, 'VideoRepository', lambda: repo)
    monkeypatch.setattr(scraper, '_resolve_sample_multipart_group', lambda *_: None)
    failure = Mock(side_effect=scraper.AndroidStorageWriteError('private-fixture-marker'))
    monkeypatch.setattr(scraper, '_produce_one', failure)
    response = scraper.fetch_samples_endpoint(scraper.FetchSamplesRequest(file_path='file:///video', number='TEST-001'))
    assert response['error_code'] == 'sample_write_failed'
    failure.assert_called_once()
    assert 'private-fixture-marker' not in caplog.text + repr(response)


def test_rename_preview_repeated_lookup_error_is_safe_in_every_sse_event(monkeypatch, tmp_path, caplog):
    video = SimpleNamespace(path='file:///one.mp4', number='TEST-001')
    monkeypatch.setattr(scanner, 'get_db_path', lambda: tmp_path)
    monkeypatch.setattr(scanner, '_active_locale', lambda *_: 'en')
    monkeypatch.setattr(scanner, 'load_config', lambda: {})
    monkeypatch.setattr(scanner, '_validate_batch_source', lambda *a, **k: None)
    monkeypatch.setattr(scanner, '_combined_rename_sources', lambda _: ([video], [], {}))
    monkeypatch.setattr(scanner, 'logical_video_groups', lambda *_: [SimpleNamespace(members=[video, video])])
    monkeypatch.setattr(scanner, 'get_javbus_lang', lambda: '')
    lookup = Mock(side_effect=ValueError('private-fixture-marker'))
    monkeypatch.setattr(scanner, 'search_jav', lookup)
    def plan(*args, failed_items, **kwargs):
        return {'summary': dict(rename_videos=0, rename_folders=0, updated_titles=0, conflicts=0), 'failed_items': failed_items}
    monkeypatch.setattr(scanner, 'build_combined_rename_plan', plan)
    events = [json.loads(chunk.removeprefix('data: ')) for chunk in scanner.generate_source_rename_preview('fixture')]
    assert events[-1]['type'] == 'done'
    assert len(events[-1]['plan']['failed_items']) == 2
    assert len([e for e in events if e.get('level') == 'warn']) == 2
    lookup.assert_called_once()
    assert 'private-fixture-marker' not in repr(events) + caplog.text

"""Explicit tag sources fill missing NFO tags, regardless of the download cache."""
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from core import cf_handoff, element_backfill as fill, scraper
from core.database import VideoRepository
from core.nfo_read import nfo_merged_tags
from core.path_utils import uri_to_local_fs_path
from test_element_backfill import PLOT, library  # noqa: F401
from test_jable_source import DETAIL_HTML


@pytest.mark.parametrize('first', ['plot', 'tags'])
@pytest.mark.parametrize('empty_sidecar', [False, True])
def test_selected_source_wins_over_cached_download_tags(library, first, empty_sidecar):
    movie, uri = library.add(tags=['Old search tag'])
    nfo = movie.with_suffix('.nfo')
    if empty_sidecar:
        nfo.write_text('<movie><tag> </tag><genre/><user_tag>Personal</user_tag></movie>')
    selected = {'plot': 'jav321', 'tags': 'jable'}
    if first == 'tags':
        selected = dict(reversed(list(selected.items())))
    result = library.run(selected)
    assert sorted(library.calls) == [('ABC-123', 'jable'), ('ABC-123', 'jav321')]
    assert result[-1]['summary']['success'] == 2
    root = ET.parse(nfo).getroot()
    assert root.findtext('plot') == PLOT and root.findtext('user_tag') == 'Personal'
    assert nfo_merged_tags(root) == library.repo.get_by_path(uri).tags == ['jable-tag']
    assert result[-1]['summary']['tag_results'] == {
        'source': 'Jable', 'fetched': 1, 'kept': 0, 'failed': 0}
    original = nfo.read_bytes()
    library.calls.clear()
    again = library.run({'tags': 'javbus'})[-1]['summary']
    assert again['tag_results']['kept'] == 1
    assert not library.calls and nfo.read_bytes() == original


@pytest.mark.parametrize('challenge', [True, False])
def test_jable_fetch_and_optional_challenge_with_db_only_tags(library, monkeypatch, challenge):
    movie, uri = library.add('SSIS-448', number='SSIS-448', tags=['Imported'])
    fetches, prompts = [], []

    class Transport:
        def fetch(self, url, cache_key):
            fetches.append((url, cache_key))
            if challenge and len(fetches) == 1:
                return '<html><title>Just a moment...</title><body>challenge-platform</body></html>'
            return DETAIL_HTML

        def begin_solve(self, origin, source):
            prompts.append((origin, source))

        def is_ready(self, source):
            return source == 'jable'

    transport = Transport()
    monkeypatch.setattr(fill, 'search_jav_single_source', scraper.search_jav_single_source)
    monkeypatch.setattr(fill, 'get_cf_transport', lambda: transport)
    monkeypatch.setattr('core.scrapers.jable.get_cf_transport', lambda: transport)
    monkeypatch.setattr('core.source_activity.record_detail', lambda source: None)
    events = library.run({'tags': 'jable'})
    assert prompts == [('https://jable.tv/videos/ssis-448/', 'jable')] * int(challenge)
    assert fetches == [('https://jable.tv/videos/ssis-448/', 'jable')] * (1 + int(challenge))
    assert events[-1]['summary']['success'] == 1
    assert library.repo.get_by_path(uri).tags == ['Tag A', 'Tag B']
    assert nfo_merged_tags(ET.parse(movie.with_suffix('.nfo')).getroot()) == ['Tag A', 'Tag B']


def test_batch_tag_report_separates_local_fetched_and_failed_with_no_cache_fallback(library, monkeypatch):
    def add(number, tags):
        return library.add(number, directory=library.media / number, number=number, tags=tags)

    kept, _ = add('ABC-001', ['Already rescraped'])
    restored, restored_uri = add('ABC-002', [])
    fresh, fresh_uri = add('ABC-003', ['Old'])
    failed, failed_uri = add('ABC-004', ['Old'])
    local = b'<movie><tag>Already rescraped</tag><user_tag>Mine</user_tag></movie>'
    for file in (kept, restored):
        file.with_suffix('.nfo').write_bytes(local)

    def search(number, source, **kwargs):
        result = library.search(number, source)
        return None if number == 'ABC-004' else result

    monkeypatch.setattr(fill, 'search_jav_single_source', search)
    events = library.run({'tags': 'jable'})
    assert events[-1]['summary']['tag_results'] == {
        'source': 'Jable', 'fetched': 1, 'kept': 2, 'failed': 1}
    assert {e['number']: e['tag_result'] for e in events if e['type'] == 'result-item'} == {
        'ABC-001': 'kept', 'ABC-002': 'kept', 'ABC-003': 'fetched', 'ABC-004': 'failed'}
    assert sorted(library.calls) == [('ABC-003', 'jable'), ('ABC-004', 'jable')]
    for file in (kept, restored):
        assert file.with_suffix('.nfo').read_bytes() == local
    assert library.repo.get_by_path(restored_uri).tags == ['Already rescraped']
    assert library.repo.get_by_path(fresh_uri).tags == ['jable-tag']
    assert ET.parse(fresh.with_suffix('.nfo')).getroot().findtext('user_tag') == 'Personal'
    assert library.repo.get_by_path(failed_uri).tags == ['Old'] and not failed.with_suffix('.nfo').exists()


@pytest.mark.parametrize('failure', ['missing', 'wrong', 'empty', 'db'])
def test_failed_tag_source_does_not_publish_cache_or_poison_retry(library, monkeypatch, failure):
    file, uri = library.add(tags=['Search cache'])
    with monkeypatch.context() as patch:
        def lookup(number, source, **kwargs):
            if source != 'jable' or failure == 'db':
                return library.search(number, source)
            return {'missing': None, 'wrong': {'source': 'dmm', 'tags': ['Incorrect']},
                    'empty': {'source': 'jable', 'tags': []}}[failure]

        def fail(*args, **kwargs):
            raise OSError('commit failed')

        patch.setattr(fill, 'search_jav_single_source', lookup)
        if failure == 'db':
            patch.setattr(VideoRepository, 'replace_detail_element', fail)
        summary = library.run({'plot': 'jav321', 'tags': 'jable'})[-1]['summary']
    assert summary['failed'] == summary['success'] == 1
    assert summary['tag_results']['failed'] == 1
    root = ET.parse(file.with_suffix('.nfo')).getroot()
    assert root.findtext('plot') == PLOT and root.findtext('user_tag') == 'Personal'
    assert not nfo_merged_tags(root) and library.repo.get_by_path(uri).tags == ['Search cache']
    assert library.run({'tags': 'jable'})[-1]['summary']['success'] == 1
    assert library.repo.get_by_path(uri).tags == ['jable-tag']


def test_dmm_preflight_includes_cached_only_not_local_or_unselected(library, monkeypatch, tmp_path):
    output = tmp_path / 'out'
    output.mkdir()
    library.config['scraper'] = {'external_manager': 'jellyfin'}
    library.config['gallery']['directories'] = [
        {'path': str(library.media), 'readonly': True, 'output_path': str(output)}]
    rows = [library.add(number, number=number, tags=['Old']) for number in ('ABC-123', 'ABC-456')]
    prefetches = []

    def prefetch(self, numbers, required_fields, cancel_event):
        prefetches.append(required_fields)
        return {}

    monkeypatch.setattr(fill.DMMScraper, 'search_many', prefetch)
    assert library.run({'tags': 'dmm'})[-1]['summary']['success'] == 2
    assert prefetches == [{'ABC-123': {'tags'}, 'ABC-456': {'tags'}}]
    for movie, uri in rows:
        row = library.repo.get_by_path(uri)
        assert row.tags == ['dmm-tag'] and not movie.with_suffix('.nfo').exists()
        directory = Path(uri_to_local_fs_path(row.output_dir, {}))
        assert nfo_merged_tags(ET.parse(next(directory.glob('*.nfo'))).getroot()) == row.tags
    assert library.run({'tags': 'dmm'})[-1]['summary']['skipped'] == 2
    assert len(prefetches) == 1 and len(library.calls) == 2


@pytest.mark.parametrize('explicit', [True, False])
def test_first_detail_jable_tags_can_verify_without_another_movie(library, monkeypatch, explicit):
    file, uri = library.add('SSIS-448', number='SSIS-448')
    calls = []

    class Transport:
        def begin_solve(self, origin, source):
            calls.append(('show', origin))

        def is_ready(self, source):
            calls.append(('ready', source))
            return True

        def fetch(self, url, cache_key):
            calls.append(('fetch', url))
            if len(calls) == 1:
                return '<title>Waiting</title><form id="challenge-form"></form>'
            return DETAIL_HTML

    transport = Transport()
    monkeypatch.setattr(fill, 'get_cf_transport', lambda: transport)
    monkeypatch.setattr(fill, 'search_jav_single_source', scraper.search_jav_single_source)
    monkeypatch.setattr('core.scrapers.jable.get_cf_transport', lambda: transport)
    monkeypatch.setattr('core.source_activity.record_detail', lambda source: None)
    events = list(fill.backfill_events(library.db, library.config, {'tags': 'jable'}, threading.Event(),
                                       file_path=uri, verify_jable=explicit))
    url = 'https://jable.tv/videos/ssis-448/'
    assert calls == [('fetch', url)] * int(not explicit) + [('show', url), ('ready', 'jable'), ('fetch', url)]
    assert events[-1]['summary']['success'] == 1
    assert nfo_merged_tags(ET.parse(file.with_suffix('.nfo')).getroot()) == ['Tag A', 'Tag B']


def test_jable_timeout_is_not_reported_as_missing_movie(library, monkeypatch):
    file, uri = library.add('SSIS-448', number='SSIS-448', tags=['Keep'])
    def timeout(*a, **kw):
        raise TimeoutError('webview stalled')
    monkeypatch.setattr(fill, 'search_jav_single_source', scraper.search_jav_single_source)
    monkeypatch.setattr('core.scrapers.jable.JableScraper.search', timeout)
    result = list(fill.backfill_events(library.db, library.config, {'tags': 'jable'}, threading.Event(),
                                       file_path=uri))[-1]['summary']
    assert '超时' in result['failed_items'][0]['error']
    assert not file.with_suffix('.nfo').exists()
    assert library.repo.get_by_path(uri).tags == ['Keep']

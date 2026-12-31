"""Metadata work is deduplicated per job, including negative transport outcomes."""
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest

from core import element_backfill as fill, scraper
from core.scrapers import javbus, source_health
from core.scrapers.errors import SourceBlocked, SourceParseEmpty, SourceUnreachable
from core.scrapers.models import Video
from test_element_backfill import library  # noqa: F401


def _editions(library, numbers):
    return [library.add(name=n, number=n, directory=library.media / str(i)) for i, n in enumerate(numbers)]


@pytest.mark.parametrize('pair', [False, True])
def test_same_number_and_source_share_one_success_only_inside_the_job(library, pair):
    names = ['ABC-123', 'ABC123', 'ＡＢＣ－１２３', 'ABC_123', 'ABC-123', 'ABC-123']
    rows = _editions(library, names)
    tag_source = 'javbus' if pair else 'jav321'
    result = library.run(dict(plot='jav321', tags=tag_source))[-1]['summary']
    assert result['success'] == len(rows) * 2 and not result['failed']
    assert sorted(library.calls) == [('ABC-123', sid) for sid in sorted({'jav321', tag_source})]
    for file, uri in rows:
        assert ET.parse(file.with_suffix('.nfo')).findtext('genre') == tag_source + '-tag'
        assert library.repo.get_by_path(uri).tags == [tag_source + '-tag']
    library.add(directory=library.media / 'new')
    library.run(dict(tags=tag_source))
    assert len(library.calls) == (3 if pair else 2)


def test_transient_failure_does_not_poison_same_number_in_another_directory(library, monkeypatch):
    _editions(library, ['ABC-123', 'ABC-123'])
    calls = []

    def search(number, source, **kwargs):
        calls.append(number)
        if len(calls) == 1:
            raise TimeoutError()
        return library.search(number, source)

    monkeypatch.setattr(fill, 'search_jav_single_source', search)
    result = library.run(dict(tags='jav321'))[-1]['summary']
    assert result['failed'] == result['success'] == 1 and len(calls) == 2


@pytest.mark.parametrize('http,marker', [
    (403, '403'), (404, None), (429, '429'), (500, '无法连接'), (503, '503'),
])
def test_javbus_detail_and_original_title_agree_on_http_failures(library, monkeypatch, http, marker):
    library.add()
    obj = object.__new__(javbus.JavBusScraper)
    obj.config = SimpleNamespace(timeout=3, delay=0)
    obj.source_name = 'javbus'
    obj.lang = 'ja'
    obj._session = Mock()
    obj._session.get.return_value = SimpleNamespace(status_code=http, text='')
    monkeypatch.setattr(scraper, 'JavBusScraper', lambda **kw: obj)
    monkeypatch.setattr(scraper, 'get_javbus_lang', lambda: 'ja')
    monkeypatch.setattr(fill, 'search_jav_single_source', scraper.search_jav_single_source)
    for only in (False, True):
        if http == 404:
            assert scraper.search_jav('ABC-123', 'javbus', surface_access_errors=True, title_only=only) is None
        else:
            with pytest.raises(SourceUnreachable if http == 500 else SourceBlocked):
                scraper.search_jav('ABC-123', 'javbus', surface_access_errors=True, title_only=only)
    result = library.run({'tags': 'javbus'})[-1]['summary']
    assert result['failed'] == 1
    if marker:
        assert marker in result['failed_items'][0]['error']


@pytest.mark.parametrize('error,marker', [
    (SourceBlocked, '拒绝'), (SourceUnreachable, '无法连接'), (TimeoutError, '超时'),
    (SourceParseEmpty, '解析'), (source_health.VersionRejected, '版本'),
])
def test_distinct_sanitized_failures(library, monkeypatch, error, marker):
    library.add()
    lookup = Mock(side_effect=error('https://example.invalid/secret?token=private'))
    monkeypatch.setattr(fill, 'search_jav_single_source', lookup)
    result = library.run({'tags': 'javbus'})[-1]['summary']
    message = result['failed_items'][0]['error']
    assert marker in message and 'private' not in message and 'example.invalid' not in message
    assert 'JavBus' in message


def test_rate_limited_source_pauses_while_other_source_and_local_fields_finish(library, monkeypatch):
    rows = _editions(library, [f'ABC-{i}' for i in range(100, 112)])
    rows[-1][0].with_suffix('.nfo').write_bytes(b'<movie><genre>Local</genre></movie>')
    attempts = []

    def search(number, source, **kwargs):
        if source == 'javbus':
            attempts.append(number)
            raise SourceBlocked('not for display', status_code=429)
        return library.search(number, source)

    monkeypatch.setattr(fill, 'search_jav_single_source', search)
    summary = library.run(dict(tags='javbus', plot='jav321'))[-1]['summary']
    assert len(attempts) == 1 and len(library.calls) == len(rows)
    assert summary['failed'] == len(rows) - 1
    assert all('429' in item['error'] for item in summary['failed_items'])
    assert library.repo.get_by_path(rows[-1][1]).tags == ['Local']
    assert summary['fields_filled']['plot'] == len(rows)
    monkeypatch.setattr(fill, 'search_jav_single_source', library.search)
    assert library.run(dict(tags='javbus'))[-1]['summary']['failed'] == 0


@pytest.mark.parametrize('first', [dict(title='Foreign', number='ABC-124'), dict(number='ABC-123')])
def test_unusable_hit_does_not_stop_fallback_or_contaminate_merge(library, monkeypatch, first):
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: ['javbus', 'jav321'])
    monkeypatch.setattr(scraper, 'get_javbus_lang', lambda: 'ja')
    monkeypatch.setattr(scraper, 'JavBusScraper', lambda **kw: SimpleNamespace(
        search=lambda number: Video(**first, source='javbus')))
    monkeypatch.setattr(scraper, 'JAV321Scraper', lambda: SimpleNamespace(
        search=lambda number: Video(number=number, title='Correct', source='jav321')))
    assert scraper.smart_search('ABC-123')[0]['title'] == 'Correct'
    assert scraper.search_jav('ABC-123')['title'] == 'Correct'

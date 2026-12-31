from collections import OrderedDict

from core import source_activity as activity
from web.routers import source_probe


def test_probe_only_attaches_actual_successes(monkeypatch):
    monkeypatch.setattr(activity, '_recent', OrderedDict())
    monkeypatch.setattr(activity.time, 'time', lambda: 1000)
    activity.record_detail('JavBus')
    activity.record_image('dmm')
    monkeypatch.setattr(activity.time, 'time', lambda: 1001)
    activity.record_image('javbus')
    activity.snapshot()['javbus'].clear()
    monkeypatch.setattr(source_probe, 'run_probes', lambda snap, ids: {
        key: {'state': 'unreachable'} for key in ids
    })
    request = source_probe.SourceProbeRequest(source_ids=['javbus', 'dmm', 'heyzo'])
    assert source_probe.probe_sources(request)['results'] == {
        'javbus': {'state': 'unreachable', 'last_detail_at': 1000, 'last_image_at': 1001},
        'dmm': {'state': 'unreachable', 'last_image_at': 1000},
        'heyzo': {'state': 'unreachable'},
    }


def test_activity_only_retains_recent_source_ids(monkeypatch):
    monkeypatch.setattr(activity, '_recent', OrderedDict())
    activity.record_image('https://example.org/image')
    activity.record_detail(None)
    assert not activity.snapshot()
    for i in range(129):
        activity.record_detail(f'site_{i}')
    assert len(activity.snapshot()) == 128
    assert 'site_0' not in activity.snapshot()


def test_explicit_and_merged_search_only_credit_actual_matches(monkeypatch):
    from types import SimpleNamespace
    from core import scraper

    monkeypatch.setattr(activity, '_recent', OrderedDict())
    monkeypatch.setattr(scraper, 'get_enabled_source_ids', lambda **kw: ['dmm', 'heyzo'])
    monkeypatch.setattr(scraper, 'get_javbus_lang', lambda: 'ja')
    from core.scrapers.models import Video

    monkeypatch.setattr(scraper, 'DMMScraper', lambda: SimpleNamespace(
        search=lambda n: Video(number=n, title='Fixture', source='dmm')))
    monkeypatch.setattr(scraper, 'HEYZOScraper', lambda: SimpleNamespace(search=lambda n: None))
    monkeypatch.setattr(scraper, 'merge_results', lambda results, order: results[order[0]])
    monkeypatch.setattr(scraper, 'build_card', lambda result, n: {'source': result.source})
    assert scraper.search_jav('ABC-123', source='heyzo') is None
    assert not activity.snapshot()
    for source in ('auto', 'dmm'):
        monkeypatch.setattr(activity, '_recent', OrderedDict())
        assert scraper.search_jav('ABC-123', source=source) == {'source': 'dmm'}
        assert list(activity.snapshot()) == ['dmm']
    monkeypatch.setattr(activity, '_recent', OrderedDict())
    monkeypatch.setattr(scraper, 'build_card', lambda *a: None)
    assert scraper.search_jav('ABC-123', source='dmm') is None
    assert not activity.snapshot()


def test_only_credit_images_from_known_provider(monkeypatch):
    from core.enricher import _record_source_image

    monkeypatch.setattr(activity, '_recent', OrderedDict())
    for requested, actual in [('auto', 'dmm'), ('dmm', 'javbus'), ('db', 'db'), ('nfo', 'nfo')]:
        _record_source_image(requested, actual)
    assert not activity.snapshot()
    for source in ('custom:local-site', 'metatube:Demo'):
        _record_source_image(source, source)
        assert 'last_image_at' in activity.snapshot()[source.lower()]

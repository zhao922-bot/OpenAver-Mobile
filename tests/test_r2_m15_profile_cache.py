from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock

from core.scrapers.actress import orchestrator as profiles


def sources(label, *, timed_out=False):
    return profiles._FetchedSources(xcity=None, wiki={'nickname': label}, graphis=None,
                                    gfriends=None, avbase=None, timed_out=timed_out)


def test_timeout_returns_partial_data_then_retries_and_caches_complete_profile(monkeypatch):
    monkeypatch.setattr(profiles, '_cache', {})
    fetch = Mock(side_effect=[sources('partial', timed_out=True), sources('complete')])
    monkeypatch.setattr(profiles, '_fetch_all_sources', fetch)
    partial = profiles.get_actress_profile('Ａ')
    assert partial.timed_out and partial.data['text']['nickname'] == 'partial'
    assert profiles.get_cached_profile('A') is None
    completed = profiles.get_actress_profile(' A ')
    assert not completed.timed_out and completed.data['text']['nickname'] == 'complete'
    assert profiles.get_actress_profile('Ａ') == completed
    assert fetch.call_count == 2


def test_concurrent_lookup_at_expiry_cannot_overwrite_complete_data_with_timeout(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: profiles._CACHE_TTL)
    monkeypatch.setattr(profiles, 'time', clock)
    monkeypatch.setattr(profiles, '_cache', {'A': {'timestamp': 0, 'data': {'old': True}}})
    both_fetching = Barrier(2, timeout=5)
    complete_returned = Event()

    def fetch(name, makers):
        both_fetching.wait()
        if makers == ['slow']:
            assert complete_returned.wait(5)
            return sources('partial', timed_out=True)
        return sources('complete')

    monkeypatch.setattr(profiles, '_fetch_all_sources', fetch)
    with ThreadPoolExecutor(2) as pool:
        slow = pool.submit(profiles.get_actress_profile, 'A', ['slow'])
        fast = pool.submit(profiles.get_actress_profile, 'A')
        try:
            assert fast.result(timeout=5).data['text']['nickname'] == 'complete'
        finally:
            complete_returned.set()
        assert slow.result(timeout=5).timed_out
    assert profiles.get_cached_profile('A')['text']['nickname'] == 'complete'

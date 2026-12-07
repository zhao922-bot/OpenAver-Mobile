import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core import path_utils
from web.routers import scraper


@pytest.mark.parametrize('size,length,status', [(5, 5, 413), (None, 5, 413), (1, 5, 413), (None, 4, 200)])
def test_cover_read_is_bounded_before_decode_or_store(monkeypatch, size, length, status):
    monkeypatch.setattr(scraper.cover_upload, 'MAX_BYTES', 4)
    read = AsyncMock(side_effect=lambda limit: (b'x' * length)[:limit])
    upload = SimpleNamespace(size=size, content_type='image/jpeg', read=read)
    decode = Mock(return_value=(b'jpeg', None))
    store = Mock(return_value='stored')
    monkeypatch.setattr(scraper, 'get_config_locale', lambda: 'en')
    monkeypatch.setattr(scraper.cover_upload, 'validate_and_normalize_cover', decode)
    monkeypatch.setattr(scraper.cover_upload, 'store_cover', store)
    monkeypatch.setattr(scraper.cover_upload, 'sweep_expired_covers', Mock())
    response = asyncio.run(scraper.upload_scrape_cover(upload))
    if size == 5:
        read.assert_not_awaited()
    else:
        read.assert_awaited_once_with(5)
    if status == 413:
        assert response.status_code == 413
        decode.assert_not_called()
        store.assert_not_called()
    else:
        assert response['token'] == 'stored'
        decode.assert_called_once_with(b'xxxx')
        store.assert_called_once_with(b'jpeg')


@pytest.mark.parametrize('batch', [False, True])
@pytest.mark.parametrize('readonly', [False, True])
def test_mapped_thumbnail_invalidation_in_each_enrich_branch(monkeypatch, batch, readonly):
    monkeypatch.setattr(path_utils, 'CURRENT_ENV', 'wsl')
    monkeypatch.setattr(scraper, 'load_config', lambda: {'gallery': {'path_mappings': {'/mount/share': 'Z:/media'}}})
    monkeypatch.setattr(scraper, 'resolve_owning_output_root', lambda *_: ('src', '/output', 'uri') if readonly else None)
    monkeypatch.setattr(scraper, 'is_path_readonly', lambda *_: readonly)
    monkeypatch.setattr(scraper, '_reconcile_wishlist_after_write', Mock())
    monkeypatch.setattr(scraper, '_emit_notif', Mock())
    result = scraper.enrich_success(nfo_written=True, cover_written=True, extrafanart_written=0, fields_filled=[], source_used='local')
    def produce(**kwargs):
        if 'after_produce' in kwargs:
            kwargs['after_produce']()
        return result
    monkeypatch.setattr(scraper, 'enrich_one_readonly', produce)
    monkeypatch.setattr(scraper, 'enrich_single', produce)
    keys = []
    monkeypatch.setattr(scraper.thumbnail_cache, 'invalidate', keys.append)
    item = {'file_path': '/mount/share/one.mp4', 'number': 'TEST-001'}
    expected = ['file:///Z:/media/one.mp4']
    if batch:
        item['member_paths'] = ['/mount/share/two.mp4', 'file:///Z:/media/three.mp4']
        expected += ['file:///Z:/media/two.mp4', 'file:///Z:/media/three.mp4']
        async def consume():
            stream = await scraper.batch_enrich_endpoint(SimpleNamespace(is_disconnected=AsyncMock(return_value=False)),
                                                        scraper.BatchEnrichRequest(mode='fill_missing', items=[item]))
            return [json.loads(event.removeprefix('data: ')) async for event in stream.body_iterator]
        assert asyncio.run(consume())[-1]['summary']['success'] == 1
    else:
        assert scraper.enrich_single_endpoint(scraper.EnrichRequest(**item))['success']
    assert keys == expected

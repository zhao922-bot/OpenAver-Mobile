"""Offline contracts for the Android portrait picker. No external photos needed."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from core.actress_photo import validate_photo_url
from core.scrapers.actress import photo_albums as albums
from web.routers import actress


@pytest.fixture(autouse=True)
def reset_caches():
    albums.clear_cache()
    yield
    albums.clear_cache()


def test_photos_only_accept_expected_https_image_paths():
    base = 'https://fempass.today/wp-content/uploads/2025/01/'
    assert validate_photo_url(base + 'x.jpeg', 'fempass')
    assert validate_photo_url('https://thumb.wikimedia.org/wikipedia/commons/thumb/d/da/T.jpg/330px-T.jpg', 'commons')
    assert validate_photo_url('https://www.t-powers.co.jp/wp2021/wp-content/uploads/2025/01/P.jpg', 'tpowers')
    assert validate_photo_url('https://www.cmore.jp/official/img/model/a/a.jpg', 'cmore')
    assert validate_photo_url('https://bfccx48g.user.webaccel.jp/wp-content/uploads/2025/02/hero.jpg', 'capsule')
    for url in [base + '../x.jpg', base + '%2e%2e/x.png', base + 'x.svg', base + 'x.jpg?go=1',
                base.replace('https', 'http') + 'x.jpg', 'https://fempass.today/other.jpg',
                base.replace('today', 'today:8080') + 'x.jpg',
                base.replace('today', 'today.example.org') + 'x.jpg',
                base.replace('//', '//test@') + 'x.jpg']:
        assert not validate_photo_url(url, 'fempass')
    assert not validate_photo_url(base + 'x.jpg', 'commons')


def test_magazine_accepts_only_single_subject_and_current_article_photos():
    html = '''<article><h1 class="article__heading">COVER MODEL Vol.20　山田 花「Hello」</h1>
      <a href="/article/42/photo/3"><img src="/wp-content/uploads/2024/04/p-1024x640.jpg"></a>
      <a href="/article/42/photo/4"><img src="/wp-content/uploads/2024/04/p-1024x640.jpg"></a>
      <a href="/article/43/photo/1"><img src="/wp-content/uploads/2024/04/other.jpg"></a>
      <a href="/article/42/photo/5"><img src="https://example.org/p.jpg"></a>
      <a href="/article/42/photo/6"><img src="/wp-content/uploads/2024/04/花-640x960.jpg"></a>
      <img src="/wp-content/uploads/2024/04/logo.jpg"></article>'''
    rows = albums.magazine_photos(html, '42', ['山田花'])
    assert len(rows) == 2 and all(row['source'] == 'fempass' for row in rows)
    assert '640x960' in rows[0]['full_url']
    assert all(row['page_url'] == 'https://fempass.today/article/42' for row in rows)
    assert not albums.magazine_photos(html, '42', ['花'])
    assert not albums.magazine_photos(html.replace('花', '花＆他人'), '42', ['山田花'])
    assert not albums.magazine_photos(html.replace('花', '花子'), '42', ['山田花'])
    for title in ('君の温度　第25回　山田花', 'スマホの中身を覗き見！【山田花編】'):
        assert len(albums.magazine_photos(html.replace('COVER MODEL Vol.20　山田 花「Hello」', title),
                                          '42', ['YAMADA', '山田花'])) == 2


def test_official_photos_do_not_mix_people_or_release_covers(monkeypatch):
    site = 'https://www.t-powers.co.jp'
    image = site + '/wp2021/wp-content/uploads/2025/05/one.jpg'
    pages = {
        site + '/talent/': '''<div class="p-talent__list-item"><a href="/talent/model/">
          <h3 class="p-talent__list-name">Ann A</h3></a></div>''',
        site + '/talent/model/': f'''<h1 class="p-talent-detail__name-pc">Anna</h1>
          <div class="p-talent-detail__vis-slider-img" style="background-image:url({image})"></div>
          <img src="{image.replace('one', 'release')}">''',
    }
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return pages[url]
    monkeypatch.setattr(albums, '_get', get)
    rows = albums.fetch('tpowers', ('ANNA',))
    assert [r['full_url'] for r in rows] == [image]
    assert not albums.fetch('tpowers', ('Ann',))
    assert albums.fetch('tpowers', ('ANNA',)) == rows
    assert len(calls) == 2


def test_commons_uses_exact_identity_valid_thumbs_and_skips_groups(monkeypatch):
    page = {'pageprops': {'wikibase_item': 'Q42'}}
    claim = {'mainsnak': {'datavalue': {'value': {'id': 'Q5'}}}}
    item = {'claims': {'P31': [claim]}, 'sitelinks': {'commonswiki': {'title': 'Category:Test Actor'}}}
    root = 'https://thumb.wikimedia.org/wikipedia/commons/thumb/a/aa/'
    def info(file):
        return {'title': 'File:' + file, 'imageinfo': [{
            'width': 1200, 'height': 1800, 'mime': 'image/jpeg', 'size': 1500000,
            'url': 'https://upload.wikimedia.org/wikipedia/commons/a/aa/' + file,
            'thumburl': root + file + '/330px-' + file + '?utm_campaign=thumb',
            'responsiveUrls': {'2': root + file + '/960px-' + file},
            'descriptionurl': 'https://commons.wikimedia.org/wiki/File:' + file,
        }]}
    pages = [info('Actor.jpg'), info('Actor.jpg'), info('Test_Actor_and_fan.jpg'),
             info('Logo.svg'), info('Group_photo.jpg')]
    def get(url, **kwargs):
        if 'ja.wikipedia' in url:
            return json.dumps({'query': {'pages': [page]}})
        if 'wikidata' in url:
            return json.dumps({'entities': {'Q42': item}})
        assert kwargs['params']['gcmtitle'] == 'Category:Test Actor'
        return json.dumps({'query': {'pages': pages}})
    monkeypatch.setattr(albums, '_get', get)
    row, = albums.fetch('commons', ('Example',))
    assert row['thumb_url'].endswith('/330px-Actor.jpg')
    assert row['full_url'].endswith('/960px-Actor.jpg')
    assert row['page_url'].startswith('https://commons.wikimedia.org/wiki/File:')
    page['pageprops']['disambiguation'] = ''
    assert not albums.fetch('commons', ('Ambiguous',))
    del page['pageprops']['disambiguation']
    claim['mainsnak']['datavalue']['value']['id'] = 'Q1'
    assert not albums.fetch('commons', ('Not human',))


def _stream(monkeypatch, **params):
    monkeypatch.setattr(actress, '_load_actress', lambda n: (None, SimpleNamespace(name=n, photo_source=None)))
    monkeypatch.setattr(actress, 'AliasRepository', lambda: SimpleNamespace(resolve=lambda n: {n, 'Alias'}))

    async def run():
        result = await actress.list_photo_candidates('Test', attempt=0, **params)
        return [json.loads(s.split('data: ', 1)[1]) async for s in result.body_iterator]
    return asyncio.run(run())


def test_album_pages_dedupe_and_skip_seen_without_contacting_other_sources(monkeypatch):
    def photos(source, names):
        assert source == 'commons' and set(names) == {'Test', 'Alias'}
        return [{'source': source, 'thumb_url': str(i), 'full_url': str(i)} for i in [0, *range(16)]]
    monkeypatch.setattr(albums, 'fetch', photos)
    monkeypatch.setattr(actress, '_fetch_single_source', lambda *a: pytest.fail('unrelated source'))
    first = _stream(monkeypatch, album='events', exclude='')
    assert first[-1]['has_more'] and first[-1]['total'] == 12
    seen = {row['id'] for row in first[:-1]}
    second = _stream(monkeypatch, album='events', exclude=','.join(seen))
    assert not second[-1]['has_more'] and second[-1]['total'] == 4
    assert not seen.intersection(row['id'] for row in second[:-1])


def test_local_only_never_contacts_an_online_provider(monkeypatch):
    monkeypatch.setattr(actress, '_fetch_single_source', lambda *a: pytest.fail('network request'))
    monkeypatch.setattr(actress, 'graphis_candidates', lambda *a: pytest.fail('graphis request'))
    monkeypatch.setattr(actress, '_get_random_videos_with_covers', lambda *a: [])
    assert _stream(monkeypatch, album='local', exclude='')[-1]['total'] == 0


def test_mixed_expands_slots_without_breaking_legacy_limit(monkeypatch):
    monkeypatch.setattr(actress, '_fetch_single_source', lambda n, s: 'https://example.org/' + s)
    monkeypatch.setattr(actress, 'graphis_candidates', lambda *a: [str(i) for i in range(6)])
    monkeypatch.setattr(actress, '_get_random_videos_with_covers', lambda *a: [])
    assert _stream(monkeypatch, album='mixed', exclude='')[-1]['total'] == 9
    assert _stream(monkeypatch, exclude='')[-1]['total'] == 6


def test_life_article_only_resolves_numeric_identifiers_and_checks_actor(monkeypatch):
    calls = []

    def get(url):
        calls.append(url)
        return """<article><h1 class="article__heading">君の温度 第9回 Alias</h1>
        <a href="/article/314/photo/1"><img src="/wp-content/uploads/2025/03/actor.jpg"></a>
        </article>"""

    monkeypatch.setattr(albums, '_get', get)
    rows = _stream(monkeypatch, album='life', article='314', exclude='')
    assert calls == ['https://fempass.today/article/314']
    assert rows[0]['source'] == 'fempass' and rows[-1]['total'] == 1
    for extra in (dict(article='https://invalid/'), dict(album='events', article='314'),
                  dict(album='life', article='1/extra'), dict(album='unknown')):
        response = asyncio.run(actress.list_photo_candidates('Test', **extra))
        assert response.status_code == 400
    assert len(calls) == 1


def test_failed_album_download_leaves_previous_photo_untouched(tmp_path, monkeypatch):
    import io
    from PIL import Image
    from core import actress_photo

    monkeypatch.setattr(actress_photo, 'GFRIENDS_DIR', tmp_path)
    monkeypatch.setattr(actress_photo, 'bump_showcase_revision', lambda: None)
    saved = tmp_path / 'Test.jpg'
    saved.write_bytes(b'old')
    url = 'https://fempass.today/wp-content/uploads/2025/04/photo.jpg'
    raw = io.BytesIO()
    Image.new('RGB', (6, 8), 'navy').save(raw, 'JPEG')
    for status, data, ok in ((302, b'', False), (200, b'not an image', False), (200, raw.getvalue(), True)):
        def get(link, **opts):
            assert opts['allow_redirects'] is False and opts['stream']
            return SimpleNamespace(status_code=status, headers={'Content-Type': 'image/jpeg'},
                                   iter_content=lambda n: iter([data]), close=lambda: None)
        monkeypatch.setattr(actress_photo.requests, 'get', get)
        assert actress_photo.download_actress_photo('Test', url, 'fempass') == ok
        assert saved.read_bytes() == (data if ok else b'old')


def test_album_retries_one_timeout_but_never_a_restriction(monkeypatch):
    calls = []

    def flaky(source, names):
        calls.append(source)
        if len(calls) == 1:
            raise TimeoutError()
        return [{'source': 'commons', 'full_url': 'fixture.jpg', 'thumb_url': 'small.jpg'}]

    monkeypatch.setattr(albums, 'fetch', flaky)
    done = _stream(monkeypatch, album='events', exclude='')[-1]
    assert len(calls) == 2 and done['total'] == 1 and not done['source_issues']

    def denied(source, names):
        calls.append(source)
        albums.diagnostics.http(403)
        return []

    monkeypatch.setattr(albums, 'fetch', denied)
    done = _stream(monkeypatch, album='events', exclude='')[-1]
    assert len(calls) == 3 and done['source_issues'] == {'commons': 'restricted'}

@pytest.mark.parametrize('gzip', [True, False])
def test_early_cancel_still_starts_a_response_for_starlette_middleware(gzip):
    """A rapid switch can close the previous stream before the handler returns."""
    async def run():
        messages = []

        async def body():
            await asyncio.Event().wait()
            yield 'never'

        async def receive():
            return {'type': 'http.disconnect'}

        async def send(event):
            await asyncio.sleep(0)
            if event['type'] == 'http.response.start' or event.get('body'):
                messages.append(event['type'])

        from web.compression import SafeGZipMiddleware
        response = actress._CandidateStream(body(), media_type='text/event-stream')
        if gzip:
            response = SafeGZipMiddleware(response)
        scope = {'type': 'http', 'asgi': {'spec_version': '2.3'},
                 'path': '/api/actresses/A/photo-candidates',
                 'headers': [(b'accept-encoding', b'gzip'), (b'accept', b'text/event-stream')]}
        await asyncio.wait_for(response(scope, receive, send), timeout=2)
        assert messages == ['http.response.start']

    asyncio.run(run())

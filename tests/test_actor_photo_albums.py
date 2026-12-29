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

def test_archive_match_by_exact_alias_works_even_if_fempass_page_links_are_dead(monkeypatch):
    calls = []
    def get(url, **kw):
        calls.append(url)
        if url == "https://fempass.today/article/2704":
            return """<article><h1 class="article__heading">COVER MODEL Vol.8 河北彩花「Test」</h1>
              <a href="/article/2704/photo/1"><img src="/wp-content/uploads/2021/06/portrait.jpg"></a>
              <a href="/article/2704/photo/2"><img alt="オリジナルグッズ" src="/wp-content/uploads/2021/06/bag.jpg"></a>
              <a href="/article/2704/photo/3"><img src="/wp-content/uploads/2021/06/logo.png"></a>
              </article>"""
        if '/series/' in url:
            return """<a class="c-card" href="/article/911"><h3 class="c-card__heading">COVER MODEL Vol.77 別人「Test」</h3></a>"""
        raise albums.requests.Timeout()
    monkeypatch.setattr(albums, '_get', get)
    rows = albums.fetch('cover_model', ('New Name', '河北彩花'))
    assert [r['full_url'] for r in rows] == ['https://fempass.today/wp-content/uploads/2021/06/portrait.jpg']
    assert not albums.fetch('cover_model', ('河北',))
    assert calls.count("https://fempass.today/article/2704") == 1


def test_capsule_reads_the_next_same_host_page_once_and_ignores_unrelated_links(monkeypatch):
    first = 'https://capsule.bz/model/'
    pages = {
        first: """<p class="title"><a href="/model/a/">A</a></p>
          <a href="https://example.com/model/page/2/">2</a>
          <a href="/model/page/2/">2</a>
          <a href="/model/page/2/">Next</a>""",
        first + 'page/2/': """<p class="title"><a href="/model/b/">Bea</a></p>
          <a href="/model/page/2/">Back</a>""",
        first + 'b/': """<h1 class="model-name"><b class="name">Bea</b></h1>
          <div class="model-image pc-elem"><img src="/wp-content/uploads/2025/03/B.jpg"></div>""",
    }
    calls = []
    def get(url):
        calls.append(url)
        return pages[url]
    monkeypatch.setattr(albums, '_get', get)
    rows = albums.fetch('capsule', ('Bea',))
    assert [r['full_url'] for r in rows] == ['https://capsule.bz/wp-content/uploads/2025/03/B.jpg']
    assert not albums.fetch('capsule', ('B',))
    assert calls == list(pages)


@pytest.mark.parametrize('source,index,link,card,header,container,image', [
    ('mines','https://mines-pro.jp/model/','/model/10786','<h4 class="name">Ann</h4>',
     '<h1 class="profileName_name">Ann</h1>', 'profilePhoto','/talent_images/p_10786_1.jpg'),
    ('light','https://lightpro.jp/talent/','/talent/ann.html','<div class="name"><p class="main">Ann</p></div>',
     '<h2 class="name_main">Ann</h2>', 'photo','/img/talent/ann_l.jpg'),
    ('linx','https://linx.live/model/','/model/ann/','<p class="name">Ann</p>',
     '<div class="model_prof"><h1 class="lv01"><p>Ann<span class="en">A N</span></p></h1></div>',
     'model_prof', '/_astro/img_b.abd_12.webp'),
    ('so','https://so-agent.jp/','/model/ann/','<div class="sec_top_model_name">Ann</div>',
     '<div class="sec_prf_txt_name">Ann</div>', 'sec_prf_imgbox_img','/model/ann/img01.jpg'),
])
def test_new_offices_require_matching_name_in_directory_and_detail(monkeypatch,source,index,link,card,header,container,image):
    from urllib.parse import urljoin
    detail = urljoin(index, link)
    pages = {
        index: f'<a href="{link}">{card}</a>',
        detail: f'{header}<div class="{container}"><figure><img src="{image}"></figure></div><img src="/logo.jpg">',
    }
    monkeypatch.setattr(albums, '_get', pages.__getitem__)
    rows = albums.fetch(source, ('An n',))
    assert [r['full_url'] for r in rows] == [urljoin(index,image)]
    assert validate_photo_url(rows[0]['full_url'], source)
    assert not validate_photo_url(urljoin(index,'/other/' + image.rsplit('/',1)[-1]),source)
    pages[detail] = pages[detail].replace('Ann','Anna')
    albums.clear_cache()
    assert not albums.fetch(source, ('Ann',))


def test_shared_portrait_catalog_only_exposes_right_folder_and_exact_name(monkeypatch):
    calls = []
    def get(url):
        calls.append(url)
        return json.dumps({'Content':{
            '6-Mines': {'花 子.jpg':'AI-Fix-花 子.jpg?t=123','花.jpg':'花.jpg?t=123'},
            '7-S1': {'花子.jpg':'花子.jpg?t=414'},
            '8-GRAPHIS': {'花子.jpg':'花子.jpg?t=456'},
            '3-Lovepop': {'花子.jpg':'別人.jpg?t=123'},
            '8-Cmore': {'花子.jpg':'../admin.jpg'},
            'random': {'花子.jpg':'花子.jpg?t=143'},
        }})
    monkeypatch.setattr(albums, '_get', get)
    life = albums.fetch('studio', ('花子',))
    office = albums.fetch('agency', ('A','花子'))
    assert len(calls) == 1
    assert len(life) == 1 and '/8-GRAPHIS/' in life[0]['full_url']
    assert len(office) == 2
    assert all(validate_photo_url(r['full_url'],r['source']) for r in [*life,*office])
    assert not validate_photo_url(life[0]['full_url'],'agency')
    assert 'AI-Fix' in next(r['full_url'] for r in office if '/6-Mines/' in r['full_url'])
    assert not albums.fetch('studio', ('花',))
    assert not validate_photo_url('https://raw.githubusercontent.com/gfriends/gfriends/master/Content/8-GRAPHIS/..%2fpic.jpg','studio')


def test_event_pages_keep_identity_evidence_separate_and_skip_staff_objects_and_unrelated_subcats(monkeypatch):
    title = 'Category:Ann Lee'
    requested = []
    def file(i,stem):
        return {'pageid': i, 'title': 'File:'+stem+'.jpg', 'ns':6, 'imageinfo':[{
            'width': 800, 'height':1200,'mime':'image/jpeg','size':123,
            'url':f'https://upload.wikimedia.org/wikipedia/commons/d/d1/P{i}.jpg',
            'descriptionurl':f'https://commons.wikimedia.org/wiki/File:P{i}.jpg'}]}
    def claim(q):
        return {'mainsnak':{'datavalue':{'value':{'id':q}}}}
    def get(url, *,params):
        if 'ja.wikipedia' in url:
            if params['titles'] != 'Ann': return json.dumps({'query':{'pages':[{}]}})
            return json.dumps({'query':{'pages':[{'pageprops':{'wikibase_item':'Q42'}}]}})
        if 'wikidata' in url:
            return json.dumps({'entities': {'Q42':{'claims':{'P31':[claim('Q5')]},
                'sitelinks':{'commonswiki':{'title':title}}}}})
        if params['action']=='wbgetentities':
            return json.dumps({'entities':{f'M{i}':{'statements':{'P180':[claim(q)]}}
                for i,q in [(1,'Q42'),(2,'Q88'),(6,'Q42'),(8,'Q42')]}})
        cat = params['gcmtitle']
        requested.append(cat)
        if cat == title and 'gcmcontinue' not in params:
            return json.dumps({'query':{'pages':[
                file(1,'Lee Ann at 2018'), file(2,'Someone else'),file(3,'Ann Lee event staff'),
                file(4,'Ann Lee autograph'),file(5,'Festival 2025'),
                file(9,'Ann Lee and her fan'),file(10,'Bus with Ann Lee'),
                {'ns':14, 'title':'Category:All convention attendees'},
                {'ns':14, 'title':'Category:Ann Lee at EXPO'},
            ]},'continue':{'gcmcontinue':'token','continue':'gcmcontinue||'}})
        if cat == title:
            assert params['gcmcontinue'] == 'token'
            return json.dumps({'query':{'pages':[file(6,'Expo 123'),file(1,'Lee Ann')]}})
        assert cat == 'Category:Ann Lee at EXPO'
        return json.dumps({'query':{'pages':[file(8,'IMG 33'),file(7,'Ann Lee portrait')]}})
    monkeypatch.setattr(albums,'_get',get)
    rows = albums.fetch('commons', ('Alias1','Alias2','Ann'))
    assert {r['full_url'].split('/')[-1] for r in rows if not r.get('uncertain')} == {'P1.jpg','P6.jpg','P7.jpg','P8.jpg'}
    assert [r['full_url'].split('/')[-1] for r in rows if r.get('uncertain')] == ['P5.jpg']
    assert sorted(requested) == [title,title,'Category:Ann Lee at EXPO']


def test_review_thumbnails_are_private_bounded_and_do_not_download_twice(monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import Response
    from fastapi.testclient import TestClient
    from web.routers import search
    from PIL import Image
    from io import BytesIO
    app = FastAPI()
    app.include_router(actress.router)
    calls = []
    def get(url):
        calls.append(url)
        data = BytesIO()
        Image.new('RGB', (800,1200),'navy').save(data,'PNG')
        return Response(content=data.getvalue(), media_type='image/png')
    monkeypatch.setattr(search,'proxy_image',get)
    url = 'https://fempass.today/wp-content/uploads/2025/01/example.jpg'
    path = '/api/actresses/portrait/thumbnail'
    with TestClient(app) as client:
        assert client.get(path,params={'source':'fempass','url':'https://example.com/test.jpg'}).status_code==400
        args = {'source':'fempass','url':url}
        res = client.get(path,params=args)
        assert res.status_code == 200 and res.headers['content-type'] == 'image/jpeg'
        assert res.headers['x-portrait'] in ('none','unchecked')
        assert 'private' in res.headers['cache-control']
        with Image.open(BytesIO(res.content)) as im:
            assert im.width <= 400 and im.height == im.width * 1.5
        assert client.get(path,params=args).content == res.content
        assert calls == [url]


def test_full_photo_page_finishes_while_unneeded_provider_is_still_busy(monkeypatch):
    # A blocked source must not hold the completed first page or trigger a retry.
    original = asyncio.to_thread
    waiting = False
    cancelled = False

    async def controlled(fn, *args):
        nonlocal waiting, cancelled
        if fn is actress.diagnostics.observe and args[0] is albums.fetch:
            if args[1] == "slow":
                waiting = True
                try:
                    await asyncio.sleep(0.2)
                except asyncio.CancelledError:
                    cancelled = True
                    raise
                return [], "timeout"
            while not waiting:
                await asyncio.sleep(0)
            return ([{"source": "mines", "thumb_url": str(i), "full_url": str(i)}
                     for i in range(13)], None)
        return await original(fn, *args)

    monkeypatch.setitem(albums.ALBUMS, "official", ("fast", "slow"))
    monkeypatch.setattr(asyncio, "to_thread", controlled)
    done = _stream(monkeypatch, album="official", exclude="")[-1]
    assert done["total"] == 12 and done["has_more"]
    assert cancelled and "slow" not in done["source_issues"]


def test_webp_album_on_android_decodes_in_memory_but_keeps_the_original(monkeypatch, tmp_path):
    import sys
    from io import BytesIO
    from PIL import Image, features
    from core import actress_photo
    from web.routers import search
    from fastapi.responses import Response

    data = b"RIFF\x08\0\0\0WEBPdemo"
    converted = BytesIO()
    Image.new("RGB", (180, 270), "teal").save(converted, "JPEG")
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    monkeypatch.setattr(features, "check", lambda codec: False)
    calls = []

    def jpeg(raw, pixels):
        calls.append((bytes(raw), pixels))
        return converted.getvalue()

    bridge = SimpleNamespace(decodeWebpPortrait=jpeg)
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda name: bridge))
    url = "https://linx.live/_astro/img_b.test_103.webp"
    monkeypatch.setattr(search, "proxy_image", lambda url: Response(content=data, media_type="image/webp"))
    monkeypatch.setattr(actress_photo, "GFRIENDS_DIR", tmp_path)
    monkeypatch.setattr(actress_photo, "bump_showcase_revision", lambda: None)
    monkeypatch.setattr(actress_photo.requests, "get", lambda *a, **kw: SimpleNamespace(
        status_code=200, headers={"Content-Type":"image/webp"}, iter_content=lambda _: iter([data]), close=lambda:None))
    preview = actress.portrait_thumbnail("linx", url)
    assert preview.status_code == 200
    assert Image.open(BytesIO(preview.body)).size == (180, 270)
    assert actress_photo.download_actress_photo("Test", url, "linx")
    assert (tmp_path / "Test.webp").read_bytes() == data
    assert actress._validate_uploaded_photo(data) == (None, None, ".webp")
    assert [pixels for raw, pixels in calls if raw == data] == [20_000_000, 24_000_000, 50_000_000]
    assert actress._validate_uploaded_photo(converted.getvalue())[2] == ".jpg"
    assert len(calls) == 3
    bridge.decodeWebpPortrait = lambda *args: b''
    assert actress._validate_uploaded_photo(data)[0] == 413
    bridge.decodeWebpPortrait = lambda *args: b'bad'
    assert actress._validate_uploaded_photo(data)[0] == 415


@pytest.mark.parametrize("retryable", [False, True])
def test_portrait_previews_retry_only_transient_image_errors(monkeypatch, retryable):
    from io import BytesIO
    from PIL import Image
    from web.routers import search
    from fastapi.responses import Response
    from fastapi import HTTPException
    data = BytesIO()
    Image.new("RGB", (180, 240), "teal").save(data, "JPEG")
    attempts = []
    def proxy(url):
        attempts.append(url)
        if len(attempts) == 1:
            return Response(status_code=404,headers={"X-OA-Transient":"1"} if retryable else {})
        return Response(content=data.getvalue(), media_type="image/jpeg")
    monkeypatch.setattr(search, 'proxy_image', proxy)
    url = f'https://mines-pro.jp/talent_images/fixture-{retryable}.jpg'
    if retryable:
        assert actress.portrait_thumbnail("mines", url).status_code == 200
        assert len(attempts) == 2
    else:
        with pytest.raises(HTTPException):
            actress.portrait_thumbnail("mines", url)
        assert len(attempts) == 1


@pytest.mark.parametrize("code,expected", [(404,False),(403,False),(429,False),(503,True),(502,True)])
def test_proxy_distinguishes_transient_failures_without_retrying_denials(monkeypatch, code, expected):
    from web.routers import search
    from contextlib import nullcontext
    monkeypatch.setattr(search, "_image_verdict", lambda *a, **kw: SimpleNamespace(allowed=True))
    monkeypatch.setattr(search, "proxy_kwargs", lambda *a, **kw: {})
    response = SimpleNamespace(status_code=code, headers={})
    monkeypatch.setattr(search._ImageProxySession, "get", lambda *a, **kw: nullcontext(response))
    result = search.proxy_image("https://example.org/a.jpg")
    assert result.status_code == 404
    assert (result.headers.get("X-OA-Transient") == "1") is expected

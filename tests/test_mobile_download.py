"""End-to-end checks exercise a loopback HTTP fixture and disposable libraries."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.mobile_download import DownloadQueue, DownloadError, safe_stem, extension_for
from core.video_extensions import SAFE_PROXY_EXTENSIONS

MOVIE = b'\x00\x00\x00\x18ftypmp42' + bytes(range(256)) * 5700


PACKET = b'G' + b'\x00' * 187
TS = [PACKET * (600 + i) for i in range(7)]
INIT = b'\0\0\0\x18ftypisom' + bytes(64)
FRAGMENT = b'\0\0\0\x18moof' + b'1' * 50


@pytest.fixture
def origin():
    class Http(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            path = self.path.split('?')[0]
            header = self.headers.get('Range', 'bytes=0-')
            offset = int(header[6:].split('-')[0])
            calls.append((path, offset, self.headers.get("If-Range")))
            if path.startswith('/hls/'):
                key = path.split('/')[-1]
                mime = 'application/vnd.apple.mpegurl'
                if key in ('outage.m3u8', 'always.m3u8', 'parallel.m3u8'):
                    second = 'p0.ts' if key == 'parallel.m3u8' else key.split('.')[0] + '.ts'
                    parts = ['p1.ts', second] + [f'p{i%7}.ts' for i in range(21)]
                    data = ('#EXTM3U\n'+''.join('#EXTINF:2,\n'+p+'\n' for p in parts)+'#EXT-X-ENDLIST\n').encode()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if key in ('outage.ts', 'always.ts'):
                    times = sum(x[0] == path for x in calls)
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(TS[0])))
                    self.end_headers()
                    self.wfile.write(TS[0][:70000] if times < 4 or key=='always.ts' else TS[0])
                    return
                if key in ('once.ts', 'cut.ts', 'busy.ts', 'paid.ts'):
                    if key == 'paid.ts':
                        self.send_error(403)
                        return
                    first = sum(x[0]==path for x in calls)==1
                    if key == 'busy.ts' or (first and key == 'once.ts'):
                        self.send_error(503)
                        return
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(TS[0])))
                    self.end_headers()
                    self.wfile.write(TS[0][:70000] if key=='cut.ts' and first else TS[0])
                    return
                if key in ('unit-key', 'bad-key', 'deny-key'):
                    if key == 'deny-key':
                        self.send_error(403)
                        return
                    data = b'0123456789abcdef' if key=='unit-key' else b'bad'
                    self.send_response(200)
                    self.send_header('Content-Length',str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if key == 'redirect403.m3u8':
                    self.send_response(302)
                    self.send_header('Location', '/hls/private.m3u8?expires=1670000000&token=TOKENLEAK')
                    self.end_headers()
                    return
                if key in ('private.m3u8', 'refused.ts', 'refused.mp4'):
                    data = b'<Error><Code>ExpiredToken</Code><Message>RAWLEAK</Message></Error>'
                    self.send_response(403)
                    self.send_header('Set-Cookie', 'test=COOKIELEAK')
                    self.send_header('Content-Type', 'application/xml')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if key == 'blocked.m3u8':
                    self.send_error(403)
                    return
                if key in ('cut.m3u8','once.m3u8','busy.m3u8','paid.m3u8'):
                    text='#EXTM3U\n#EXTINF:2.25,\np1.ts\n#EXTINF:1.75,\n'+key[:-5]+'.ts\n#EXTINF:2,\np2.ts\n#EXT-X-ENDLIST\n'
                    data=text.encode()
                elif key in ('unit-key.m3u8','bad-key.m3u8','deny-key.m3u8'):
                    text=('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:73\n'
                          '#EXT-X-KEY:METHOD=AES-128,URI="'+key[:-5]+'",KEYFORMAT="identity"\n'
                          '#EXTINF:2.5,\np0.ts\n#EXTINF:1.5,\np1.ts\n'
                          '#EXT-X-KEY:METHOD=NONE\n#EXTINF:2.75,\np2.ts\n#EXT-X-ENDLIST\n')
                    data=text.encode()
                elif key in ('sessionclear.m3u8', 'sessionprotected.m3u8'):
                    child = 'vod.m3u8' if key == 'sessionclear.m3u8' else 'key.m3u8'
                    data = ('#EXTM3U\n#EXT-X-SESSION-KEY:METHOD=AES-128,URI="private"\n'
                            '#EXT-X-STREAM-INF:BANDWIDTH=1234\n'+child+'\n').encode()
                elif key == 'variant403.m3u8':
                    data = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=650\nprivate.m3u8\n'
                elif key == 'part403.m3u8':
                    data = b'#EXTM3U\n#EXTINF:3,\np0.ts\n#EXTINF:3,\nrefused.ts\n#EXT-X-ENDLIST\n'
                elif key == 'init403.m3u8':
                    data = b'#EXTM3U\n#EXT-X-MAP:URI="refused.mp4"\n#EXTINF:4,\npart.m4s\n#EXT-X-ENDLIST\n'
                elif key in ('top.m3u8', 'auto'):
                    data = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=650\nvod.m3u8\n'
                elif key == 'fmp4.m3u8':
                    data = b'#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:4,\npart.m4s\n#EXT-X-ENDLIST\n'
                elif key == 'bytes.m3u8':
                    data = b'#EXTM3U\n#EXTINF:4,\n#EXT-X-BYTERANGE:564@0\nwhole.ts\n#EXTINF:4,\n#EXT-X-BYTERANGE:564\nwhole.ts\n#EXT-X-ENDLIST\n'
                elif key == 'whole.ts':
                    start, end = map(int, header[6:].split('-'))
                    self.send_response(206)
                    self.send_header('Content-Range', f'bytes {start}-{end}/1128')
                    self.send_header('Content-Length', str(end+1-start))
                    self.end_headers()
                    self.wfile.write((PACKET*6)[start:end+1])
                    return
                elif key == 'init.mp4' or key == 'part.m4s':
                    data = INIT if key == 'init.mp4' else FRAGMENT
                    mime = 'video/mp4'
                elif key.endswith('.m3u8') or key == 'plain':
                    text = '#EXTM3U\n#EXT-X-VERSION:3\n'
                    if key == 'key.m3u8':
                        text += '#EXT-X-KEY:METHOD=AES-128,KEYFORMAT="private",URI="locked"\n'
                    for i in range(len(TS)):
                        text += '#EXTINF:5.0,\n' + ('login' if i==2 and key=='broken.m3u8' else f'p{i}.ts') + '\n'
                    if key != 'live.m3u8':
                        text += '#EXT-X-ENDLIST\n'
                    data = text.encode()
                    if key == 'plain':
                        mime = 'application/octet-stream'
                elif key == 'login':
                    data = b'<!DOCTYPE html><html>Login</html>'
                    mime = 'text/html'
                else:
                    data = TS[int(key[1])]
                    mime = 'video/mp2t'
                    if key == 'p0.ts':
                        time.sleep(.08)
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass
                return
            if path.startswith('/parts'):
                assert not self.headers.get('Cookie') and not self.headers.get('Authorization')
                stop = len(MOVIE)
                if '-' in header and header.split('-')[1]:
                    stop = int(header.split('-')[1]) + 1
                if path == '/parts-refused':
                    offset, stop = 0, len(MOVIE)
                partial = offset or stop < len(MOVIE)
                self.send_response(206 if partial else 200)
                self.send_header('Content-Type', 'video/mp4')
                self.send_header('Accept-Ranges', 'bytes')
                self.send_header('Content-Length', str(stop-offset))
                if partial:
                    self.send_header('Content-Range', f'bytes {offset}-{stop-1}/{len(MOVIE)}')
                if path != '/parts-nocheck':
                    self.send_header('ETag', '"other"' if partial and path == '/parts-stale' else '"one"')
                self.end_headers()
                for start in range(offset, stop, 16384):
                    try:
                        data = MOVIE[start:min(start+16384, stop)]
                        self.wfile.write(b'x' * len(data) if partial and path == '/parts-stale' else data)
                    except OSError:
                        return
                    if path in ('/parts', '/parts2', '/parts3'):
                        time.sleep(.006)
                return
            if path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/video")
                self.end_headers()
                return
            if path == "/deny":
                self.send_error(403)
                return
            if path == '/chunks':
                self.send_response(200)
                self.send_header('Transfer-Encoding', 'chunked')
                self.end_headers()
                for data in [MOVIE[:3], MOVIE[3:8], MOVIE[8:]]:
                    try:
                        self.wfile.write(f'{len(data):x}\r\n'.encode() + data + b'\r\n')
                    except OSError:
                        return
                self.wfile.write(b'0\r\n\r\n')
                return
            if path == "/no_range" and offset:
                self.send_error(416)
                return
            if path == "/ignore":
                offset = 0
            if path == "/range" and offset:
                offset += 50
            data = b'<!DOCTYPE html><html>login</html>' if path == "/login" else MOVIE
            self.send_response(206 if offset else 200)
            self.send_header("Content-Type", "application/octet-stream")
            if path != "/unknown":
                self.send_header("Content-Length", str(len(data) - offset))
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{len(data)-1}/{len(data)}")
            self.send_header("ETag", '"one"')
            self.end_headers()
            if path == '/brief' and not offset:
                data = data[:300000]
            if path == '/broken':
                data = data[:100000]
            for i in range(offset, len(data), 32768):
                try:
                    self.wfile.write(data[i:i + 32768])
                except OSError:
                    return
                if path in ('/slow', '/ignore', '/range', '/no_range'):
                    time.sleep(.013)

    calls = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), Http)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def env(tmp_path, origin):
    root = tmp_path / "gallery"
    root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    cfg = {"gallery": {"directories": [str(root)]}}
    indexed = []
    queue = DownloadQueue(private, lambda: cfg, lambda path, meta: indexed.append((path, meta)))
    def create(name="Fixture", endpoint="/video", **kw):
        return queue.command("create", dict(root=str(root), name=name,
                             url=origin[0] + endpoint + "?token=SecretKey", **kw))
    yield root, private, cfg, queue, create, indexed
    queue.stop()


def wait(queue, state, name='Fixture', timeout=6):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        items = queue.command('list', {})['items']
        for item in items:
            if item['name'] == name and (item['state'] == state or (
                    state == 'started' and item['state'] == 'running' and item['received'] > 0)):
                return item
        time.sleep(.01)
    raise AssertionError(items)


def test_names_and_types():
    assert safe_stem('  电影 A.mp4  ') == '电影 A'
    assert safe_stem('..\\a:/b?.mkv') == 'a b'
    assert safe_stem('山' * 80 + 'ab') == '山' * 80 + 'ab'
    with pytest.raises(DownloadError, match='name_length'):
        safe_stem('山' * 81)
    for name in ('../', '....', '.nomedia', '', 'NUL', ' \n'):
        with pytest.raises(DownloadError):
            safe_stem(name)
    for bad in (b'#EXTM3U\n', b'{"error":1}', b'<!DOCTYPE html>', b'<html>'):
        with pytest.raises(DownloadError):
            extension_for(bad, 'https://example.org/movie.mp4')
    assert extension_for(MOVIE, 'https://a/file.exe') == '.mp4'
    assert extension_for(b'\x1aE\xdf\xa3' + bytes(400), 'https://a/get') == '.mkv'
    assert extension_for(MOVIE, 'https://a/film.m4v?auth=x') in SAFE_PROXY_EXTENSIONS


@pytest.mark.parametrize('endpoint', ['/video', '/redirect', '/unknown', '/chunks'])
def test_publish_once_and_keep_file_when_clearing(env, endpoint):
    root, private, cfg, q, create, indexed = env
    result = create(endpoint=endpoint, meta={'number':'TEST-002','title':'Example'})
    expected = root/'Fixture'/'Fixture.mp4'
    item = wait(q, 'done')
    assert item['id'] == result['id']
    assert expected.read_bytes() == MOVIE and len(indexed) == 1
    assert Path(indexed[0][0]) == expected and indexed[0][1]['number'] == 'TEST-002'
    assert item['received'] == len(MOVIE) == item['total']
    assert 'SecretKey' not in json.dumps(q.command('list', {}))
    assert 'SecretKey' not in ''.join(p.read_text() for p in private.glob('*.json'))
    q.command('remove', item)
    assert expected.exists() and not q.command('list', {})['items']
    with pytest.raises(DownloadError):
        create()
    assert expected.read_bytes() == MOVIE


@pytest.mark.parametrize('fields, expected', [
    ({'genre': 'Unrequested', 'tags': ['Unrequested']}, {}),
    ({'import_tags': 'Unrequested'}, {}),
    ({'import_tags': [' A ', 'B', 'a', '', None, 42]}, {'import_tags': ['A', 'B']}),
])
def test_download_keeps_only_explicit_search_tags(env, fields, expected):
    _, _, _, queue, create, indexed = env
    create(meta=dict(fields, number='TEST-002', actor='Actor'))
    wait(queue, 'done')
    assert indexed[0][1] == dict(expected, number='TEST-002', actor='Actor')


@pytest.mark.parametrize('opt_in', [False, True])
def test_recover_download_imports_only_requested_tags(env, origin, opt_in):
    _, private, cfg, queue, create, indexed = env

    def unavailable(path, meta):
        raise RuntimeError('db busy')

    queue.index = unavailable
    expected = {'number': 'TEST-002'}
    if opt_in:
        expected['import_tags'] = ['Chosen']
    create(meta=expected)
    item = wait(queue, 'unindexed')
    queue.stop()
    saved = json.loads(queue.journal.read_text('utf-8'))
    if not opt_in:
        saved['items'][0]['meta']['genre'] = 'Previous automatic tags'
        queue.journal.write_text(json.dumps(saved), encoding='utf-8')
    restored = DownloadQueue(private, lambda: cfg, lambda path, meta: indexed.append(meta))
    try:
        restored.command('resume', item)
        wait(restored, 'done')
        assert indexed == [expected] and len(origin[1]) == 1
    finally:
        restored.stop()


def test_scope_and_duplicates(env, origin):
    root, private, cfg, q, create, indexed = env
    cfg['gallery']['directories'].append({'path':str(root/'Child'),'readonly':True})
    for url in ('file:///etc', 'ftp://example.org/mov', 'https://u:p@host/file',
                'http://', 'data:video/foo', 'http://a\nb/', 'http://127.0.0.1:8765/'):
        with pytest.raises(DownloadError):
            q.command('create', dict(url=url,name='A',root=str(root)))
    with pytest.raises(DownloadError):
        q.command('create', dict(url=origin[0],name='A',root=str(private)))
    with pytest.raises(DownloadError):
        create('Child')
    create(endpoint='/slow')
    with pytest.raises(DownloadError):
        create(endpoint='/slow')
    cfg['gallery']['directories'] = [{'path':str(root),'readonly':True}]
    with pytest.raises(DownloadError):
        create('Other')
    assert not indexed


@pytest.mark.parametrize('endpoint', ['/slow', '/ignore', '/range', '/no_range'])
def test_pause_recovery_and_range(env, origin, endpoint):
    root, private, cfg, q, create, indexed = env
    create(endpoint=endpoint)
    active = wait(q,'started')
    q.command('pause',active)
    partial = wait(q,'paused')
    assert not indexed and not list(root.rglob('*.mp4')) and partial['received'] > 0
    q.stop()
    restored = DownloadQueue(private,lambda:cfg,lambda path,meta:indexed.append(path))
    try:
        item = wait(restored, 'paused')
        restored.command('resume',item)
        if endpoint == '/range':
            bad = wait(restored, 'failed')
            assert not list(root.rglob('*.mp4')) and not indexed
            assert not bad['resumable']
            restored.command('resume', bad)
            wait(restored, 'done')
            assert origin[1][-1][1] == 0
            assert (root/'Fixture'/'Fixture.mp4').read_bytes() == MOVIE
        else:
            wait(restored,'done')
            assert (root/'Fixture'/'Fixture.mp4').read_bytes() == MOVIE and len(indexed)==1
        if endpoint == '/no_range':
            assert origin[1][-1][1:] == (0, None)
        assert origin[1][1][1] == partial['received']
        assert origin[1][1][2] == '"one"'
    finally:
        restored.stop()


def test_cancel_next_and_preserve_existing_files(env):
    root, private, cfg, q, create, indexed = env
    (root/'Fixture').mkdir()
    keep = root/'Fixture'/'private.txt'
    keep.write_text('KEEP')
    create(endpoint='/slow')
    active = wait(q, 'started')
    create('Next', '/video')
    wait(q,'queued','Next')
    q.command('remove',active)
    wait(q,'done','Next')
    assert list(keep.parent.iterdir()) == [keep] and keep.read_text()=='KEEP'
    assert len(indexed)==1 and Path(indexed[0][0]).name=='Next.mp4'


@pytest.mark.parametrize('endpoint', ['/broken','/deny','/login'])
def test_bad_responses_never_publish(env, endpoint):
    root, private, cfg, q, create, indexed = env
    create(endpoint=endpoint)
    item=wait(q,'failed')
    assert item['error'] and 'SecretKey' not in str(item)
    assert not list(root.rglob('*.mp4')) and not indexed
    q.command('remove',item)
    assert not list(root.rglob('*.part'))


def test_reindex_does_not_download_again(env,origin):
    root, private, cfg, q, create, indexed = env
    def unavailable(path,meta):
        raise RuntimeError('db busy')
    q.index = unavailable
    create()
    item=wait(q,'unindexed')
    assert (root/'Fixture'/'Fixture.mp4').read_bytes()==MOVIE
    q.index=lambda path,meta:indexed.append(path)
    q.command('resume',item)
    wait(q,'done')
    assert len(origin[1])==1 and len(indexed)==1


def test_exact_index_identifier_returned_only_when_ready(env):
    root, _, _, q, create, _ = env
    identifier = 'file:///gallery/Foo %25/Foo %25.mp4'
    q.index = lambda path, meta: identifier
    task = create(name='Foo %')
    assert not task['items'][0].get('path')
    assert wait(q, 'done', 'Foo %')['path'] == identifier


def tune(queue, files=1, threads=4, limit=0):
    return queue.command('settings', {'max_files': files, 'threads': threads, 'limit_kib': limit})


def test_settings_validation_migration_and_restart(env):
    root, private, cfg, q, create, indexed = env
    assert q.command('list', {})['settings'] == {'max_files': 1, 'threads': 4, 'limit_kib': 0}
    for values in ((0, 2, 0), (7, 4, 0), (1, 0, 0), (1, 17, 0),
                   (1, 4, -1), (1, 4, True), (1, 4, 1048577), (1, 2.2, 64)):
        with pytest.raises(DownloadError):
            tune(q, *values)
    settings = tune(q, 3, 6, 4096)['settings']
    assert settings == {'max_files': 3, 'threads': 6, 'limit_kib': 4096}
    assert DownloadQueue(private).command('list', {})['settings'] == settings
    q.journal.write_text('[]', encoding='utf-8')
    assert DownloadQueue(private).command('list', {})['items'] == []


@pytest.mark.parametrize('endpoint', ['/parts', '/parts-refused', '/parts-nocheck', '/parts-stale'])
def test_multithread_integrity_and_single_stream_fallback(env, origin, endpoint):
    root, private, cfg, q, create, indexed = env
    tune(q, threads=3)
    create(endpoint=endpoint)
    item = wait(q, 'done')
    assert (root/'Fixture'/'Fixture.mp4').read_bytes() == MOVIE
    assert len(indexed) == 1 and item['received'] == len(MOVIE)
    calls = origin[1]
    if endpoint == '/parts':
        assert len(calls) == 3 and sum(bool(o) for _,o,_ in calls) == 2
        assert all(v == '"one"' for _,o,v in calls if o)
    if endpoint == '/parts-nocheck':
        assert len(calls) == 1
    if endpoint in ('/parts-stale', '/parts-refused'):
        assert any(o for _,o,_ in calls) and calls[-1][1] == 0


def test_multipart_pause_restart_and_fewer_threads(env, origin):
    root, private, cfg, q, create, indexed = env
    tune(q, threads=3, limit=512)
    create(endpoint='/parts')
    active = wait(q, 'started')
    time.sleep(.37)
    assert wait(q, 'running')['connections'] == 3
    q.command('pause', active)
    partial = wait(q, 'paused')
    assert 0 < partial['received'] < len(MOVIE) and partial['resumable']
    q.stop()
    offsets = json.loads(q.journal.read_text('utf8'))['items'][0]['ranges']
    assert all(start < pos < stop for start, stop, pos in offsets)
    assert partial['received'] == sum(pos-start for start, stop, pos in offsets)
    origin[1].clear()
    restored = DownloadQueue(private,lambda: cfg,lambda path,meta:indexed.append(path))
    try:
        tune(restored, threads=1)
        restored.command('resume', partial)
        wait(restored, 'done')
        assert (root/'Fixture'/'Fixture.mp4').read_bytes() == MOVIE
        assert sorted(offset for _, offset, _ in origin[1]) == sorted(x[2] for x in offsets)
        assert len(indexed) == 1
    finally:
        restored.stop()


def test_total_limit_and_live_job_scheduling(env):
    root, private, cfg, q, create, indexed = env
    tune(q, files=1, threads=2, limit=512)
    create('A', '/parts')
    create('B', '/parts2')
    create('C', '/parts3')
    wait(q, 'started', 'A')
    wait(q, 'queued', 'B')
    tune(q, files=2, threads=2, limit=512)
    wait(q, 'started', 'B')
    wait(q, 'queued', 'C')
    measurement = lambda: sum(x['received'] for x in q.command('list', {})['items'])
    start = time.monotonic()
    before = measurement()
    time.sleep(1.15)
    speed = (measurement() - before) / (time.monotonic() - start) / 1024
    assert 390 <= speed <= 590, speed
    tune(q, files=1, threads=1, limit=0)
    for name in 'ABC':
        wait(q, 'done', name)
        assert (root / name / (name + '.mp4')).read_bytes() == MOVIE
    assert len(indexed) == 3


@pytest.mark.parametrize('endpoint', ['top.m3u8', 'vod.m3u8', 'auto', 'plain', 'bytes.m3u8', 'fmp4.m3u8'])
def test_vod_segments_joined_in_order_without_playlist_files(env, endpoint):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/'+endpoint, hls_format='auto')
    item = wait(q,'done')
    expected = b''.join(TS)
    if endpoint == 'fmp4.m3u8':
        expected = INIT + FRAGMENT
    elif endpoint == 'bytes.m3u8':
        expected = PACKET * 6
    file = root/'Fixture'/('Fixture.mp4' if endpoint=='fmp4.m3u8' else 'Fixture.ts')
    assert list((root/'Fixture').iterdir()) == [file]
    assert file.read_bytes() == expected and len(indexed)==1
    assert item['received'] == item['total'] == len(expected)
    assert 'SecretKey' not in q.journal.read_text('utf-8')


@pytest.mark.parametrize('endpoint,error', [('blocked', 'forbidden'), ('live', 'live'),
                                            ('key','protected'), ('broken', 'format')])
def test_unavailable_streams_not_published(env, origin, endpoint, error):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/'+endpoint+'.m3u8')
    failed = wait(q,'failed')
    assert failed['error'] == error and not indexed
    assert not list(root.rglob('*.ts')) and not list(root.rglob('*.mp4'))
    if endpoint!='broken':
        assert len(origin[1]) == 1
    q.command('remove',failed)
    assert not list(root.rglob('*.part'))


def test_fmp4_progress_matches_preview_without_losing_init_checkpoint(env, origin):
    _, _, _, q, create, _ = env
    manifest = '/hls/fmp4.m3u8'
    preview = q.command('probe', {'url': origin[0] + manifest})
    create(endpoint=manifest)
    item = wait(q, 'done')
    q.stop()
    assert item['segments_done'] == item['segments_total'] == preview['segments'] == 1
    journal = json.loads(q.journal.read_text('utf8'))
    persisted = journal['items'][0]
    assert persisted['segments_done'] == persisted['segments_total'] == 2
    # The saved initialization section must be retained on resume but should
    # never appear as an additional media segment in the queue.
    row = q.items[item['id']]
    for saved in (0, 1):
        row.update(state='paused', segments_done=saved)
        paused = q.command('list', {})['items'][0]
        assert paused['segments_done'] == 0 and paused['segments_total'] == 1
        assert row['segments_done'] == saved


def test_encrypted_range_preview_marks_transfer_size_as_estimated():
    from core.mobile_hls import parse_playlist
    from urllib.parse import urljoin
    data = (b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="sample.key"\n'
            b'#EXTINF:3,\n#EXT-X-BYTERANGE:768@0\na.ts\n#EXT-X-ENDLIST\n')
    _, segments, fragmented = parse_playlist(data, 'https://example.test/test.m3u8', urljoin)
    preview = segments.summary(fragmented)
    assert 'bytes' not in preview and preview['estimate'] == 768


def test_hls_resume_preserves_complete_segments_only(env, origin):
    root, private, cfg, q, create, indexed = env
    tune(q, threads=2, limit=512)
    create(endpoint='/hls/vod.m3u8', hls_format='auto')
    active = wait(q,'started')
    time.sleep(.55)
    q.command('pause',active)
    item = wait(q,'paused')
    n = item['segments_done']
    assert 0 < n < len(TS)
    assert next(root.rglob('*.part')).read_bytes() == b''.join(TS[:n])
    q.stop()
    origin[1].clear()
    restored = DownloadQueue(private,lambda:cfg,lambda path,meta:indexed.append(path))
    try:
        tune(restored, threads=3)
        restored.command('resume', item)
        wait(restored,'done')
        assert not any(x[0]=='/hls/p0.ts' for x in origin[1])
        assert (root/'Fixture'/'Fixture.ts').read_bytes() == b''.join(TS)
        assert len(indexed) == 1
    finally:
        restored.stop()


def test_replacing_expired_url_keeps_metadata_and_discards_old_protocol_state(env, origin):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/blocked.m3u8', meta={'number':'FX-003'})
    failed = wait(q,'failed')
    with pytest.raises(DownloadError):
        q.command('replace',dict(id=failed['id'], url='file:///a.ts'))
    q.command('replace',dict(id=failed['id'], url=origin[0] + '/video'))
    done = wait(q, 'done')
    assert done['id'] == failed['id'] and indexed[0][1]['number']=='FX-003'
    assert (root/'Fixture'/'Fixture.mp4').read_bytes()==MOVIE


def test_link_probe_reads_only_playlist_or_signature_and_never_creates_task(env, origin):
    root, private, cfg, q, create, indexed = env
    result = q.command('probe', {'url': origin[0]+'/hls/top.m3u8'})
    assert result['kind']=='HLS' and result['segments']==len(TS) and result['ext']=='.ts'
    assert [path for path,_,_ in origin[1]]==['/hls/top.m3u8','/hls/vod.m3u8']
    single = q.command('probe', {'url': origin[0]+'/video'})
    assert single['kind']=='MP4' and single['bytes']==len(MOVIE) and single['ext']=='.mp4'
    fmp4 = q.command('probe', {'url': origin[0]+'/hls/fmp4.m3u8'})
    assert fmp4['ext']=='.mp4' and fmp4['segments']==1
    assert origin[1][-1][0]=='/hls/fmp4.m3u8'
    assert not q.command('list', {})['items'] and not list(root.iterdir())
    assert not list(private.iterdir()) and not indexed
    create(endpoint='/hls/blocked.m3u8')
    failed=wait(q,'failed')
    with pytest.raises(DownloadError, match='forbidden'):
        q.command('probe', {'id':failed['id']})
    assert not list(root.iterdir()) and not indexed


@pytest.mark.parametrize('key,stage,reason', [
    ('blocked', 'entry', 'unspecified'), ('redirect403', 'entry', 'expired'),
    ('variant403', 'variant', 'expired'), ('part403', 'segment', 'expired'),
    ('init403', 'init', 'expired'),
])
def test_hls_diagnostic_differentiates_refusals_without_secrets(
        env, origin, capsys, key, stage, reason):
    root, private, cfg, q, create, indexed = env
    endpoint = '/hls/' + key + '.m3u8'
    probe = stage in ('entry', 'variant')
    if probe:
        with pytest.raises(DownloadError, match='forbidden'):
            q.command('probe', {'url': origin[0]+endpoint+'?token=SecretKey'})
        assert not q.items and not list(root.iterdir())
    else:
        create(endpoint=endpoint)
        assert wait(q, 'failed')['error']=='forbidden'
    raw = capsys.readouterr().out
    assert not any(x in raw for x in ('TOKENLEAK','COOKIELEAK','RAWLEAK','SecretKey',
                                      '127.0.0.1','/hls/','expires=','m3u8',str(root)))
    rows = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith('OA_DL ')]
    denied = [e for e in rows if e['status']==403]
    assert len(denied)==1
    d = denied[0]
    assert d['op']==('probe' if probe else 'download')
    assert d['stage']==stage and d['reason']==reason
    assert d['redirects']==int(key=='redirect403')
    if key=='redirect403':
        assert d['ttl']=='past'
    if stage=='segment':
        assert d['seq']==2
    assert not indexed


def test_diagnostic_probe_only_visits_playlists_and_keeps_failed_job(env, origin, capsys):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/variant403.m3u8')
    failed = wait(q,'failed')
    assert failed['error']=='forbidden'
    before = q.journal.read_bytes()
    capsys.readouterr()
    origin[1].clear()
    with pytest.raises(DownloadError, match='forbidden'):
        q.command('probe', {'id': failed['id']})
    assert [x[0] for x in origin[1]]==['/hls/variant403.m3u8','/hls/private.m3u8']
    assert q.journal.read_bytes()==before and not list(root.iterdir())
    rows = [json.loads(l[6:]) for l in capsys.readouterr().out.splitlines() if l.startswith('OA_DL ')]
    assert [(d['op'],d['stage'],d['status']) for d in rows]==[
        ('probe','entry',200), ('probe','variant',403)]


def test_hls_diagnostic_probe_and_download_preserve_signed_query(env, origin, monkeypatch):
    from requests.adapters import HTTPAdapter
    root, private, cfg, q, create, indexed = env
    sent = []
    send = HTTPAdapter.send
    def observe(self, request, *args, **kwargs):
        sent.append((request.method, request.path_url, request.headers.get('Range')))
        return send(self, request, *args, **kwargs)
    monkeypatch.setattr(HTTPAdapter, 'send', observe)
    target = '/hls/vod.m3u8?expires=2040000000&sig=A%2FB%2BC%3D&k=1&k=2&blank=&p=3+4'
    url = origin[0]+target
    assert q.command('probe', {'url': url})['kind']=='HLS'
    assert sent==[('GET', target, None)]
    q.command('create', {'url': url, 'root': str(root), 'name': 'Fixture', 'hls_format': 'auto'})
    assert wait(q, 'done')['ext']=='.ts'
    assert sent[1]==sent[0]


@pytest.mark.parametrize('status_hint,reason', [
    (b'<h1>403 Forbidden</h1>', 'unspecified'),
    (b'Access Denied', 'access_denied'),
    (b'Your request has expired', 'expired'),
    (b'Login required', 'login'),
    (b'Invalid Referer', 'origin_policy'),
    (b'Rate limit exceeded', 'rate_limit'),
    (b'SignatureDoesNotMatch', 'invalid_authorization'),
    (b'Please verify you are human', 'challenge'),
])
def test_diagnostic_uses_categories_and_never_copies_denial(status_hint, reason, capsys):
    from datetime import timedelta
    from types import SimpleNamespace
    from core.mobile_http_diagnostics import record
    def limited(size, decode_content):
        assert not decode_content and size <= 4096
        return status_hint + b'<a href="sensitive/link">PRIVATE</a>'
    reply = SimpleNamespace(
        status_code=403, headers={'Server': 'PRIVATE', 'Content-Type':'text/html'},
        raw=SimpleNamespace(read1=limited), elapsed=timedelta(milliseconds=30),
        request=SimpleNamespace(url='https://username.test/SECRET?sig=PRIVATE',
                                headers={'Cookie':'PRIVATE','Authorization':'Bearer PRIVATE'}))
    record(reply, 'probe', 'entry', 1, 0, False)
    msg = capsys.readouterr().out
    assert 'PRIVATE' not in msg and 'username' not in msg and 'SECRET' not in msg
    meta = json.loads(msg.removeprefix('OA_DL '))
    assert meta['reason']==reason and meta['kind']=='html'
    assert meta['ttl']=='unknown' and meta['cookie'] and meta['query']



def test_hls_client_identifies_itself_and_does_not_import_browser_headers(env, origin, monkeypatch):
    from requests.adapters import HTTPAdapter
    root, private, cfg, q, create, indexed = env
    seen = []
    send = HTTPAdapter.send
    def track(self, request, *args, **kwargs):
        seen.append(dict(request.headers))
        return send(self, request, *args, **kwargs)
    monkeypatch.setattr(HTTPAdapter,'send',track)
    assert q.command('probe', {'url':origin[0]+'/hls/top.m3u8'})['kind']=='HLS'
    create(endpoint='/hls/top.m3u8', hls_format='auto')
    assert wait(q,'done')['ext']=='.ts'
    assert len(seen)==len(TS)+4
    assert all(h['User-Agent'].startswith('OpenAver/') for h in seen)
    assert all(not {'Referer','Origin','Authorization','Cookie','Range'}.intersection(h) for h in seen)


@pytest.mark.parametrize('target,protected', [('sessionclear',False),('sessionprotected',True)])
def test_hls_session_hint_does_not_determine_selected_variant(env, origin, capsys, target, protected):
    root, private, cfg, q, create, indexed = env
    args={'url': origin[0]+'/hls/'+target+'.m3u8'}
    if protected:
        with pytest.raises(DownloadError, match='protected'):
            q.command('probe', args)
        raw=capsys.readouterr().out
        assert '"kind":"AES-128"' in raw and '"reason":"protected"' in raw
        assert 'private' not in raw and 'locked' not in raw
    else:
        info=q.command('probe',args)
        assert info['kind']=='HLS' and info['segments']==len(TS) and info['ext']=='.ts'
    assert [x[0] for x in origin[1]]==['/hls/'+target+'.m3u8',
        '/hls/key.m3u8' if protected else '/hls/vod.m3u8']
    assert not list(root.iterdir()) and not q.items


def test_hls_key_applies_to_init_and_subsequent_media_only(capsys):
    from core.mobile_hls import parse_playlist
    from urllib.parse import urljoin
    base='https://example.test/media.m3u8'
    prefix='#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="secret"\n'
    segments='#EXTINF:5,\np0.ts\n#EXT-X-ENDLIST\n'
    clear=prefix+'#EXT-X-KEY:METHOD=NONE\n'+segments
    _, urls, _=parse_playlist(clear.encode(),base,urljoin)
    assert urls==[('https://example.test/p0.ts',0,None)]
    with pytest.raises(DownloadError, match='protected'):
        parse_playlist((prefix+'#EXT-X-MAP:URI="init.mp4"\n#EXT-X-KEY:METHOD=NONE\n'+segments).encode(),base,urljoin)
    raw=capsys.readouterr().out
    assert 'SAMPLE-AES' in raw and 'secret' not in raw and 'init.mp4' not in raw
    with pytest.raises(DownloadError, match='format'):
        parse_playlist(('#EXTM3U\n#EXT-X-KEY:URI="missing"\n'+segments).encode(),base,urljoin)
    with pytest.raises(DownloadError, match='protected'):
        parse_playlist((prefix.replace('SAMPLE-AES','PRIVATE-DATA')+segments).encode(),base,urljoin)
    assert 'PRIVATE-DATA' not in capsys.readouterr().out


def test_protected_stream_label_survives_bridge_and_has_no_additional_requests(
        env, origin, monkeypatch):
    from core import mobile_download as api
    root, private, cfg, q, create, indexed = env
    monkeypatch.setattr(api,'_instance',q)
    create(endpoint='/hls/key.m3u8')
    item=wait(q,'failed')
    assert item['error']=='protected' and item.get('cipher')=='AES-128'
    saved=q.journal.read_bytes()
    response=json.loads(api.bridge(private,8765,json.dumps({'op':'probe','id':item['id']})))
    assert response=={'error':'protected','cipher':'AES-128'}
    assert not list(root.iterdir()) and not indexed
    assert q.journal.read_bytes()==saved
    assert [x[0] for x in origin[1]]==['/hls/key.m3u8']*2



@pytest.mark.parametrize('source', ['cut', 'once'])
def test_segment_retry_rewinds_only_incomplete_bytes(env, origin, source):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/'+source+'.m3u8', hls_format='auto')
    result=wait(q,'done')
    paths=[x[0] for x in origin[1]]
    assert paths.count('/hls/p1.ts')==paths.count('/hls/p2.ts')==1
    assert paths.count('/hls/'+source+'.ts')==2
    assert result['segments_done']==result['segments_total']==3
    assert result['received']==len(TS[1]+TS[0]+TS[2])
    assert (root/'Fixture'/'Fixture.ts').read_bytes()==TS[1]+TS[0]+TS[2]
    assert len(indexed)==1


def test_burst_outage_recovers_without_grafting_bytes_or_leaking_url(env, origin, capsys):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/outage.m3u8', hls_format='auto')
    done = wait(q, 'done', timeout=12)
    assert done['segments_done'] == 23 and done['retries'] == 3
    assert (root/'Fixture'/'Fixture.ts').read_bytes() == TS[1]+TS[0]+b''.join(TS)*3
    assert len(indexed)==1
    raw = capsys.readouterr().out
    assert all(v not in raw for v in ['SecretKey', 'outage', '127.0.0.1', str(root)])
    events = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith('OA_DL ')]
    retry = [e for e in events if e.get('event')=='retry']
    assert [e['retry'] for e in retry] == [1,2,3]
    assert all(e['seq']==2 and e['reason']=='truncated' for e in retry)
    assert 0 < retry[0]['delay_ms'] < retry[1]['delay_ms'] < retry[2]['delay_ms']
    caps = [e['threads'] for e in events if e.get('event')=='concurrency']
    assert min(caps) < 4 and max(caps) == caps[-1] == 4


def test_direct_disconnect_automatically_resumes_using_validator(env, origin):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/brief')
    done=wait(q, 'done')
    assert done['retries'] == 1
    # The successful 206 may also let the queue split the remaining bytes.
    resumed = [entry[1:] for entry in origin[1][1:]]
    assert resumed[0] == (262144, '"one"')
    assert all(offset >= 262144 and tag == '"one"' for offset, tag in resumed)
    assert (root/'Fixture'/'Fixture.mp4').read_bytes()==MOVIE


def test_retry_can_be_paused_and_resumed_without_losing_completed_segments(env, origin):
    root, private, cfg, q, create, indexed=env
    tune(q, threads=1)
    create(endpoint='/hls/always.m3u8', hls_format='auto')
    until=time.monotonic()+5
    while time.monotonic()<until:
        job=q.command('list',{})['items'][0]
        if job.get('retry_seconds',0)>0 or job['state']=='failed':
            break
        time.sleep(.02)
    assert job.get('retry_seconds',0)>0 and job['network_reason']=='truncated'
    q.command('pause',job)
    paused=wait(q,'paused',timeout=1)
    assert paused['segments_done']==1 and not paused['retry_seconds']
    assert next(root.rglob('*.part')).read_bytes()==TS[1]
    q.command('remove',paused)


def test_resume_recovers_variant_timeout_and_never_replays_the_committed_prefix(
        env, origin, monkeypatch, capsys):
    import requests
    from core import mobile_download

    root, private, cfg, q, create, indexed = env
    tune(q, threads=1)
    actual = mobile_download._response
    failures = ['segment', 'variant']

    def glitch(*args, **kwargs):
        stage = kwargs.get('stage')
        if failures and stage == failures[0] and kwargs.get('seq') == 2:
            failures.pop(0)
            raise requests.ReadTimeout('SecretKey')
        return actual(*args, **kwargs)

    monkeypatch.setattr(mobile_download, '_response', glitch)
    create(endpoint='/hls/top.m3u8', hls_format='auto')
    until = time.monotonic() + 4
    while time.monotonic() < until:
        current = q.command('list', {})['items'][0]
        if current['retry_seconds']:
            break
        time.sleep(.01)
    assert current['retry_seconds']
    q.command('pause', current)
    paused = wait(q, 'paused')
    assert paused['segments_done'] == 1
    origin[1].clear()
    capsys.readouterr()
    q.command('resume', paused)
    done = wait(q, 'done')
    assert done['retries'] == 1 and len(indexed) == 1
    assert [p[0] for p in origin[1]].count('/hls/top.m3u8') == 1
    assert all(p[0] != '/hls/p0.ts' for p in origin[1])
    assert (root / 'Fixture/Fixture.ts').read_bytes() == b''.join(TS)
    logs = capsys.readouterr().out
    assert 'SecretKey' not in logs
    retries = [json.loads(s[6:]) for s in logs.splitlines() if s.startswith('OA_DL ')]
    assert [(e['stage'], e['reason']) for e in retries if e.get('event') == 'retry'] == [
        ('variant', 'read_timeout')]


def test_diagnostic_reason_classifies_wrapped_exceptions_without_messages():
    import requests, socket
    from urllib3.exceptions import ReadTimeoutError
    from core import mobile_http_diagnostics as diag
    assert hasattr(diag,'failure_reason')
    assert diag.failure_reason(requests.ConnectionError(ReadTimeoutError(None,'secret','timeout')))=='read_timeout'
    assert diag.failure_reason(requests.ConnectTimeout('secret'))=='connect_timeout'
    assert diag.failure_reason(requests.ConnectionError(socket.gaierror()))=='dns'
    assert diag.failure_reason(requests.ConnectionError(ConnectionResetError()))=='reset'
    assert diag.failure_reason(requests.exceptions.SSLError('secret'))=='tls'
    assert diag.failure_reason(RuntimeError('secret'))=='unknown'


def test_storage_estimate_and_enforcement_skip_network_media_on_full_volume(env,origin,monkeypatch):
    from core import mobile_download
    from types import SimpleNamespace
    root,private,cfg,q,create,indexed=env
    monkeypatch.setattr(mobile_download.shutil, 'disk_usage', lambda _:SimpleNamespace(free=1024))
    create(endpoint='/hls/bytes.m3u8',hls_format='mp4')
    failed = wait(q, 'failed')
    assert failed['error']=='space'
    assert [e[0] for e in origin[1]]==['/hls/bytes.m3u8']
    assert not list(root.rglob('*.part'))
    req=dict(root=str(root),source_ext='.ts',hls_format='mp4',size=1024**3)
    result=q.command('space',req)
    assert result['available']==1024 and result['required']>=2*1024**3 and not result['enough']
    assert q.command('space',dict(req,hls_format='auto'))['required']<2*1024**3
    with pytest.raises(DownloadError):
        q.command('space',dict(req,root=str(private)))


@pytest.mark.parametrize("hls", [True, False])
def test_elapsed_estimate_only_during_active_transfer(tmp_path, monkeypatch, hls):
    from types import SimpleNamespace
    from core import mobile_download
    now = [100]
    monkeypatch.setattr(mobile_download, "time", SimpleNamespace(monotonic=lambda: now[0]))
    q = DownloadQueue(tmp_path)
    row = dict(id="one", name="Movie", root="", state="running", speed=500,
               total=0 if hls else 10000, received=5000, error="", ext=".mp4",
               hls_ext=".mp4", hls_id="x" if hls else "", resumable=True,
               segments_total=101 if hls else 0, segments_done=51 if hls else 0)
    q.items["one"] = row

    def eta(t, done, **kwargs):
        now[0] = 100 + t
        row.update(kwargs)
        row['segments_done' if hls else 'received'] = done + 1 if hls else done * 100
        return q._public()[0].get("download_eta")

    assert eta(0, 50) is None
    assert eta(5, 60) == 20
    assert eta(10, 70, retry_until=112) is None
    assert eta(13, 70) is None
    assert eta(18, 75) == 25
    assert eta(55, 75) is None
    assert eta(56, 75, state='paused') is None
    assert eta(57, 75, state='running') is None
    assert eta(62, 80) == 20
    assert eta(63, 80, mux_progress=40, mux_eta=23) is None
    assert not q._public()[0].get("mux_eta")
    assert eta(65, 100, mux_progress=None) is None
    assert eta(70, 100, state='indexing') is None


def test_six_files_run_and_seventh_queues_without_changing_defaults(env):
    root, private, cfg, q, create, indexed = env
    tune(q, files=6, threads=16, limit=512)
    assert DownloadQueue(private).command('list', {})['settings'] == {
        'max_files': 6, 'threads': 16, 'limit_kib': 512}
    for n in range(7):
        create(f'File{n}', f'/parts{n}')
    wait(q, 'started', 'File5', timeout=12)
    jobs = q.command('list', {})['items']
    assert sum(j['state'] == 'running' for j in jobs) == 6
    assert jobs[0]['state'] == 'queued'
    tune(q, files=6, threads=16, limit=0)
    for n in range(7):
        wait(q, 'done', f'File{n}', timeout=18)
        assert (root/f'File{n}'/f'File{n}.mp4').read_bytes() == MOVIE


def test_sixteen_ranges_reassemble_a_complete_file(env, origin, monkeypatch):
    import sys
    monkeypatch.setattr(sys.modules[__name__], 'MOVIE', MOVIE * 6)
    root, private, cfg, q, create, indexed = env
    tune(q, threads=16)
    create(endpoint='/parts')
    wait(q, 'done', timeout=20)
    assert len(origin[1]) == 16
    assert (root/'Fixture'/'Fixture.mp4').read_bytes() == MOVIE


def test_sixteen_hls_workers_show_completed_parts_before_disk_checkpoint(env, monkeypatch):
    from core import mobile_hls

    root, private, cfg, q, create, indexed = env
    tune(q, threads=16)
    gate = threading.Barrier(16, timeout=8)
    attempt = mobile_hls._part_attempt
    downloader = mobile_hls.download_segments
    observations = []

    def synchronized(index, *args):
        if index < 16:
            gate.wait()
        return attempt(index, *args)

    def record(writer, segments, fragmented, threads, get, on_segment):
        def commit(size):
            on_segment(size)
            with q.lock:
                live = q.command('list', {})['items'][0]
                observations.append((live['segments_done'], writer.item['segments_done'],
                                     live['download_eta']))
        return downloader(writer, segments, fragmented, threads, get, commit)

    monkeypatch.setattr(mobile_hls, '_part_attempt', synchronized)
    monkeypatch.setattr(mobile_hls, 'download_segments', record)
    create(endpoint='/hls/parallel.m3u8', hls_format='auto')
    result = wait(q, 'done', timeout=18)
    assert [p[0] for p in observations] == list(range(1, 24))
    assert observations[0][1] == 0 and observations[-1][2] is None
    assert result['segments_done'] == 23 and len(indexed) == 1
    assert (root/'Fixture'/'Fixture.ts').read_bytes() == TS[1] + TS[0] + b''.join(TS) * 3


def test_parallel_mux_consumes_only_complete_segments_from_private_source(env,monkeypatch,origin,capsys):
    from core import mobile_download, mobile_remux
    root, private, cfg, q, create, indexed=env
    assert hasattr(mobile_download, 'separate_storage')
    monkeypatch.setattr(mobile_download,'separate_storage',lambda *_:True)
    seen = []
    entered=threading.Event()
    def convert(src, dst, advance, source, target):
        assert (source, target) == ('.ts', '.mp4')
        entered.set()
        pos=0
        while True:
            end=advance(pos)
            if end<=0: break
            data = next(private.glob('*.part')).read_bytes()[pos:end]
            seen.append(data)
            assert end>pos and len(data)==end-pos
            pos=end
            dst.write(MOVIE[:512] if len(seen)==1 else MOVIE[512:640])
            dst.flush()
    monkeypatch.setattr(mobile_remux, 'supports_live', lambda source, target: target == '.mp4')
    monkeypatch.setattr(mobile_remux,'convert_live',convert)
    create(endpoint='/hls/cut.m3u8', hls_format='mp4')
    assert entered.wait(4)
    row=q.command('list',{})['items'][0]
    assert row['inline_mux'] and row['private_stage']
    done=wait(q,'done')
    assert done['segments_done']==3 and len(indexed)==1
    assert b''.join(seen)==TS[1]+TS[0]+TS[2]
    assert (root/'Fixture/Fixture.mp4').read_bytes().startswith(MOVIE[:512])
    assert not list(root.rglob('*.part')) and not list(private.glob('*.part'))
    logs = capsys.readouterr().out
    events = [json.loads(s.split(' ', 1)[1]) for s in logs.splitlines() if s.startswith('OA_PIPE ')]
    assert [e['stage'] for e in events] == ['start', 'received', 'sealed', 'published', 'indexed']
    assert events[0]['overlap'] and events[-1]['done'] == 3
    assert all(e['ms'] >= 0 for e in events)
    assert all(s not in logs for s in ('Fixture', 'SecretKey', '127.0.0.1', str(root), row['id']))


def test_inline_failure_falls_back_locally_and_format_switch_keeps_source(env,monkeypatch,origin):
    from core import mobile_download, mobile_remux
    root,private,cfg,q,create,indexed=env
    assert hasattr(mobile_download, 'separate_storage')
    monkeypatch.setattr(mobile_download,'separate_storage',lambda *_:True)
    def reject(*args):
        raise DownloadError('remux')
    monkeypatch.setattr(mobile_remux, 'supports_live', lambda source, target: target == '.mp4')
    monkeypatch.setattr(mobile_remux,'convert_live',reject)
    monkeypatch.setattr(mobile_remux,'convert',reject)
    create(endpoint='/hls/vod.m3u8',hls_format='mp4')
    row=wait(q,'failed')
    assert row['local_ready'] and next(private.glob('*.part')).read_bytes()==b''.join(TS)
    assert not list(root.rglob('*.part'))
    q.stop()
    origin[1].clear()
    again=DownloadQueue(private,lambda:cfg,lambda p,meta:indexed.append(p))
    try:
        again.command('output',dict(id=row['id'],hls_format='auto'))
        again.command('resume',row)
        assert wait(again,'done')['ext']=='.ts'
        assert (root/'Fixture/Fixture.ts').read_bytes()==b''.join(TS)
        assert not origin[1] and not list(private.glob('*.part'))
    finally:
        again.stop()


@pytest.mark.parametrize('storage', ['enough', 'full', 'journal_error'])
def test_low_internal_space_on_resume_moves_only_a_verified_prefix(
        env, origin, monkeypatch, storage):
    from types import SimpleNamespace
    from core import mobile_download, mobile_remux

    root, private, cfg, q, create, indexed = env
    tune(q, threads=1)
    monkeypatch.setattr(mobile_download, 'separate_storage', lambda *_: True)
    monkeypatch.setattr(mobile_remux, 'supports_live', lambda source, target: target == '.mp4')
    monkeypatch.setattr(mobile_remux, 'convert_live', lambda *a: None)
    monkeypatch.setattr(mobile_download.shutil, 'disk_usage',
                        lambda p: SimpleNamespace(free=10 * 1024**3))
    create(endpoint='/hls/cut.m3u8', hls_format='mp4')
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        row = q.command('list', {})['items'][0]
        if row.get('retry_seconds'):
            break
        time.sleep(.01)
    assert row['retry_seconds'] and row['private_stage']
    q.command('pause', row)
    paused = wait(q, 'paused')
    assert paused['segments_done'] == 1
    assert not list(root.rglob('*.part'))
    assert next(private.glob('*.part')).read_bytes() == TS[1]
    q.command('output', dict(id=row['id'], hls_format='auto'))
    origin[1].clear()

    def free(p):
        return SimpleNamespace(free=1024 if p == private or storage == 'full' else 10 * 1024**3)

    monkeypatch.setattr(mobile_download.shutil, 'disk_usage', free)
    save = q._save

    def save_or_fail():
        if storage == 'journal_error' and not q.items[row['id']].get('private_stage'):
            raise OSError('simulated journal failure')
        save()

    monkeypatch.setattr(q, '_save', save_or_fail)
    q.command('resume', paused)
    if storage == 'enough':
        assert wait(q, 'done')['ext'] == '.ts'
        assert (root / 'Fixture/Fixture.ts').read_bytes() == TS[1] + TS[0] + TS[2]
        assert len(indexed) == 1 and not list(private.glob('*.part'))
        assert not any(p[0] == '/hls/p1.ts' for p in origin[1])
    else:
        result = wait(q, 'failed')
        assert result['error'] == ('space' if storage == 'full' else 'io')
        assert result['private_stage'] and result['segments_done'] == 1
        assert next(private.glob('*.part')).read_bytes() == TS[1]
        assert not indexed
    assert not list(root.rglob('*.part'))


@pytest.mark.parametrize('source,count', [('paid',1),('busy',3)])
def test_segment_retry_has_budget_and_honors_refusals(env, origin, source, count):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/'+source+'.m3u8')
    result=wait(q,'failed')
    assert sum(p[0]=='/hls/'+source+'.ts' for p in origin[1])==count
    assert result['segments_done']==1 and result['received']==len(TS[1])
    assert not indexed and not list(root.rglob('*.ts'))


def test_identity_preview_never_loads_media_or_keys(env, origin, capsys):
    root, private, cfg, q, create, indexed = env
    info=q.command('probe',{'url':origin[0]+'/hls/unit-key.m3u8'})
    assert info['cipher']=='AES-128' and info['duration_ms']==6750 and info['segments']==3
    assert info['ext']=='.ts' and not info.get('bytes')
    assert [p[0] for p in origin[1]]==['/hls/unit-key.m3u8']
    assert 'unit-key' not in capsys.readouterr().out
    assert not q.items and not list(root.iterdir()) and not list(private.iterdir())
    typed=q.command('probe',{'url':origin[0]+'/hls/bytes.m3u8'})
    assert typed['bytes']==1128 and typed['duration_ms']==8000
    assert [p[0] for p in origin[1]][1:]==['/hls/bytes.m3u8']


def test_identity_transfer_scopes_material_per_task(env, origin, capsys,monkeypatch):
    from core import mobile_hls
    root, private, cfg, q, create, indexed = env
    verified=[]
    def sample_decoder(key,iv):
        assert key==b'0123456789abcdef'
        verified.append(int.from_bytes(iv,'big'))
        class Sample:
            def update(self,b):return b
            def finish(self):return b''
        return Sample()
    monkeypatch.setattr(mobile_hls,'_decoder',sample_decoder)
    create(endpoint='/hls/unit-key.m3u8', hls_format='auto')
    result=wait(q,'done')
    assert sorted(verified)==[73,74]
    assert result['received']==len(b''.join(TS[:3]))
    assert (root/'Fixture'/'Fixture.ts').read_bytes()==b''.join(TS[:3])
    assert sum(x[0]=='/hls/unit-key' for x in origin[1])==1
    assert '0123456789abcdef' not in q.journal.read_text('utf8')+capsys.readouterr().out


@pytest.mark.parametrize('source', ['bad-key','deny-key'])
def test_key_rejected_no_publish_no_retry(env, origin, source):
    root, private, cfg, q, create, indexed = env
    create(endpoint='/hls/'+source+'.m3u8')
    result=wait(q,'failed')
    assert result['error']==('key_forbidden' if source=='deny-key' else 'key_invalid')
    assert sum(x[0]=='/hls/'+source for x in origin[1])==1
    assert not indexed and not list(root.rglob('*.ts'))


def test_clear_probe_sums_long_durations_without_repeated_rounding():
    from core.mobile_hls import parse_playlist
    from urllib.parse import urljoin
    lines=['#EXTM3U'] + ['#EXTINF:4.0005,\np.ts']*3386 + ['#EXT-X-ENDLIST']
    _, parts, _ = parse_playlist('\n'.join(lines).encode(),'https://example.test/a.m3u8',urljoin)
    assert parts.duration_ms == 13545693 and len(parts)==3386


def test_hls_identity_rules_and_unsupported_formats():
    from core.mobile_hls import parse_playlist
    from urllib.parse import urljoin
    def parse(tag, init=''):
        data=('#EXTM3U\n'+tag+'\n'+init+'#EXTINF:1,\np.ts\n#EXT-X-ENDLIST\n').encode()
        return parse_playlist(data,'https://example.test/asset/file.m3u8',urljoin)[1]
    directive='#EXT-X-KEY:METHOD=AES-128,URI="sample.key"'
    stream=parse(directive+',IV=0xA1')
    assert stream.keys[0][0]=='https://example.test/asset/sample.key'
    assert int(stream.keys[0][1],16)==161
    for unsupported in (directive+',KEYFORMAT="com.example"',directive.replace('AES-128','SAMPLE-AES')):
        with pytest.raises(DownloadError,match='protected'):parse(unsupported)
    for invalid in (directive+',IV=999',directive+',IV=0x'+'2'*33,'#EXT-X-KEY:METHOD=AES-128'):
        with pytest.raises(DownloadError,match='format'):parse(invalid)
    with pytest.raises(DownloadError,match='format'):
        parse(directive,'#EXT-X-MAP:URI="start.mp4"\n')


@pytest.mark.parametrize('endpoint,choice,suffix,expected', [
    ('vod.m3u8', 'auto', '.ts', b''.join(TS)),
    ('vod.m3u8', 'ts', '.ts', b''.join(TS)),
    ('fmp4.m3u8', 'mp4', '.mp4', INIT + FRAGMENT),
    ('vod.m3u8', 'mp4', '.mp4', MOVIE),
    ('auto', 'mkv', '.mkv', b'\x1a\x45\xdf\xa3' + b'0' * 500),
    ('fmp4.m3u8', 'ts', '.ts', b''.join(TS)),
], ids=['ts-auto', 'ts-native', 'mp4-native', 'ts-to-mp4', 'sniffed-to-mkv', 'mp4-to-ts'])
def test_hls_chosen_output_has_real_container(env, monkeypatch, endpoint, choice, suffix, expected):
    from core import mobile_remux
    folder, private, cfg, q, create, indexed = env
    calls = []
    def mux(src, dst, before, after, progress):
        assert src.read() == (INIT + FRAGMENT if before == '.mp4' else b''.join(TS))
        assert after == suffix and before != after
        progress(40)
        assert q.command('list', {})['items'][0]['mux_progress'] == 40
        calls.append((before, after))
        dst.write(expected)
    monkeypatch.setattr(mobile_remux, 'convert', mux)
    create(endpoint='/hls/' + endpoint, hls_format=choice)
    result = wait(q, 'done')
    target = folder/'Fixture'/('Fixture' + suffix)
    assert list(target.parent.iterdir()) == [target] and target.read_bytes() == expected
    assert result['ext'] == suffix and result['received'] == result['total'] == len(expected)
    assert result['segments_total'] == (1 if endpoint == 'fmp4.m3u8' else len(TS))
    assert result['mux_progress'] is None and len(indexed) == 1
    converted = {('vod.m3u8', 'mp4'), ('auto', 'mkv'), ('fmp4.m3u8', 'ts')}
    assert bool(calls) == ((endpoint, choice) in converted)
    q.stop()
    restored = DownloadQueue(private, lambda: cfg)
    data = restored.command('list', {})
    assert data['preferred_format'] == choice
    assert data['items'][0]['received'] == len(expected)


@pytest.mark.parametrize('endpoint,preferred,replace', [
    ('auto', None, False),      # Playlist MIME, no suffix and no preview.
    ('plain', 'mkv', False),   # Sniffed from the response body.
    ('auto', 'mkv', True),     # Replace a failed direct file with a playlist.
    ('plain', 'auto', False),  # Auto is an explicit preference, too.
])
def test_unprobed_link_inherits_hls_format(env, origin, monkeypatch, endpoint, preferred, replace):
    from core import mobile_remux
    root, _, _, q, create, indexed = env
    if replace:
        create(endpoint='/deny')
        job = wait(q, 'failed')
    if preferred is not None:
        q.preferred_format = preferred
    expected = preferred or 'mp4'
    suffix = '.ts' if expected == 'auto' else '.' + expected
    sample = {'.ts': b''.join(TS), '.mp4': MOVIE,
              '.mkv': b'\x1a\x45\xdf\xa3' + bytes(512)}[suffix]

    def mux(src, dst, before, after, progress):
        assert before == '.ts' and after == suffix and before != after
        assert src.read() == b''.join(TS)
        dst.write(sample)

    monkeypatch.setattr(mobile_remux, 'convert', mux)
    path = '/hls/' + endpoint
    if replace:
        q.command('replace', {'id': job['id'], 'url': origin[0] + path})
    else:
        create(endpoint=path)
    item = wait(q, 'done')
    assert item['hls_format'] == expected and item['ext'] == suffix
    assert q.command('list', {})['preferred_format'] == expected
    assert sum(p[0] == path for p in origin[1]) == 1
    assert len(indexed) == 1 and (root/'Fixture'/('Fixture' + suffix)).read_bytes() == sample


def test_replacing_unprobed_hls_keeps_task_choice_without_overwriting_default(env, origin):
    root, _, _, q, create, _ = env
    create(endpoint='/hls/blocked.m3u8', hls_format='ts')
    job = wait(q, 'failed')
    q.preferred_format = 'mkv'
    q.command('replace', {'id': job['id'], 'url': origin[0] + '/hls/plain'})
    result = wait(q, 'done')
    assert result['hls_format'] == 'ts' and result['ext'] == '.ts'
    assert (root/'Fixture/Fixture.ts').read_bytes() == b''.join(TS)
    assert q.command('list', {})['preferred_format'] == 'mkv'
    create(name='Direct', endpoint='/video')
    direct = wait(q, 'done', 'Direct')
    assert direct['ext'] == '.mp4' and not direct['hls']
    assert (root/'Direct/Direct.mp4').read_bytes() == MOVIE
    assert q.command('list', {})['preferred_format'] == 'mkv'


def test_format_is_allowlisted_and_does_not_relabel_direct_files(env, monkeypatch):
    from core import mobile_remux
    folder, _, _, q, create, _ = env
    def unexpected(*args):
        pytest.fail('direct files and matching formats must not be remuxed')
    monkeypatch.setattr(mobile_remux, 'convert', unexpected)
    for bad in ('../movie', 'flv', '.mp4', 'MP4', 1, ['ts']):
        with pytest.raises(DownloadError, match='output'):
            create(endpoint='/hls/vod.m3u8', hls_format=bad)
    assert not q.items and not list(folder.iterdir())
    create(endpoint='/video', hls_format='ts')
    item = wait(q, 'done')
    assert not item['hls'] and item['ext'] == '.mp4'
    assert (folder/'Fixture/Fixture.mp4').read_bytes() == MOVIE


@pytest.mark.parametrize('failure', ['space','remux','mislabel'])
def test_failed_mux_keeps_complete_source_and_retries_locally(env, origin, monkeypatch, failure):
    from core import mobile_remux
    folder, private, cfg, q, create, indexed = env
    def fail(src, dst, before, after, progress):
        dst.write(b''.join(TS))
        if failure != 'mislabel':
            raise DownloadError(failure)
    monkeypatch.setattr(mobile_remux, 'convert', fail)
    create(endpoint='/hls/vod.m3u8', hls_format='mp4')
    item = wait(q, 'failed')
    assert not indexed and item['error'] == ('space' if failure == 'space' else 'remux')
    assert item['local_ready'] and item['ext'] == '.mp4'
    saved = list((folder/'Fixture').iterdir())
    assert len(saved) == 1 and saved[0].suffix == '.part'
    assert saved[0].read_bytes() == b''.join(TS)
    q.stop()
    origin[1].clear()
    again = DownloadQueue(private, lambda: cfg, lambda p,meta: indexed.append(p))
    try:
        changed = again.command('output', {'id': item['id'], 'hls_format': 'auto'})['items'][0]
        assert changed['ext'] == '.ts' and changed['state'] == 'paused'
        again.command('resume', item)
        result = wait(again, 'done')
        assert not origin[1] and len(indexed) == 1 and result['ext'] == '.ts'
        assert (folder/'Fixture/Fixture.ts').read_bytes() == b''.join(TS)
    finally:
        again.stop()


@pytest.mark.parametrize('action', ['pause', 'remove'])
def test_mux_can_be_interrupted_without_showing_partial_movie(env, origin, monkeypatch, action):
    from core import mobile_remux
    root, _, _, q, create, indexed = env
    started = threading.Event()
    def converting(src, dst, before, after, progress):
        dst.write(MOVIE[:900])
        started.set()
        for _ in range(250):
            progress(27)
            time.sleep(.01)
    monkeypatch.setattr(mobile_remux, 'convert', converting)
    item = create(endpoint='/hls/vod.m3u8', hls_format='mp4')
    assert started.wait(timeout=6)
    q.command(action, item)
    if action == 'pause':
        assert wait(q, 'paused')['local_ready']
        assert len(list(root.rglob('*.part'))) == 1
        assert not list(root.rglob('*.mp4'))
        q.command('remove', item)
    q.stop()
    assert not q.items and not indexed and not list(root.iterdir())


def test_publish_restart_indexes_verified_movie_and_drops_only_owned_source(env, origin, monkeypatch):
    from core import mobile_remux
    root, private, cfg, q, create, _ = env
    pending = []
    save = q._save

    def record():
        save()
        if any(i.get('publishing') and i.get('url') for i in q.items.values()):
            pending.append(q.journal.read_bytes())

    monkeypatch.setattr(q, '_save', record)
    monkeypatch.setattr(mobile_remux, 'convert', lambda src, dst, *args: dst.write(MOVIE))
    job = create(endpoint='/hls/vod.m3u8', hls_format='mp4')
    wait(q, 'done')
    q.stop()
    assert len(pending) == 1
    # Simulate termination immediately after the atomic publish, before cleanup.
    folder = root / 'Fixture'
    source = folder / ('.openaver_' + job['id'] + '.part')
    source.write_bytes(b''.join(TS))
    neighbour = folder / '.openaver_00000000000000000000000000000000.part'
    neighbour.write_bytes(b'unrelated')
    q.journal.write_bytes(pending[0])
    origin[1].clear()
    indexed = []
    again = DownloadQueue(private, lambda: cfg, lambda path,meta: indexed.append(path))
    try:
        row = again.command('list', {})['items'][0]
        assert row['state'] == 'paused' and row['received'] == len(MOVIE)
        again.command('resume', job)
        assert wait(again, 'done')['received'] == len(MOVIE)
        assert not source.exists() and neighbour.read_bytes() == b'unrelated'
        assert (folder/'Fixture.mp4').read_bytes() == MOVIE
        assert len(indexed) == 1 and not origin[1]
    finally:
        again.stop()


def test_changed_staging_file_is_not_published_or_reported_as_ready(env, monkeypatch):
    from core import mobile_remux
    root, _, _, q, create, indexed = env
    def reject(*args):
        raise DownloadError('remux')
    monkeypatch.setattr(mobile_remux, 'convert', reject)
    job = create(endpoint='/hls/vod.m3u8', hls_format='mp4')
    assert wait(q, 'failed')['local_ready']
    stage = next(root.rglob('*.part'))
    stage.write_bytes(b'not the video')
    q.command('resume', job)
    failed = wait(q, 'failed')
    assert failed['error'] == 'changed' and not failed['local_ready']
    assert not indexed and not list(root.rglob('*.mp4')) and stage.read_bytes() == b'not the video'


def test_multibyte_download_keeps_suffix_and_full_title(env):
    root, private, cfg, queue, create, indexed = env
    name = 'ABC-123 ' + '長' * 69 + ' 完結-CD1'
    full = name + '追加' * 300
    create(name=name + '.mp4', meta={'title': full})
    item = wait(queue, 'done', name)
    actual = root / name / (name + '.mp4')
    assert item['name'] == name and actual.is_file()
    assert indexed == [(actual, {'title': full})]


@pytest.mark.parametrize("hls", [False, True])
def test_speed_and_eta_expire_on_byte_silence_not_on_queue_polls(tmp_path, monkeypatch, hls):
    from types import SimpleNamespace
    from core import mobile_download, mobile_transfer

    now = [100.0]
    for module in (mobile_download, mobile_transfer):
        monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    queue = DownloadQueue(tmp_path)
    row = dict(id="one", name="Movie", root="", state="running", speed=0,
               total=0 if hls else 10000, received=5000, error="", ext=".mp4",
               hls_ext=".mp4", hls_id="x" if hls else "", resumable=True,
               segments_total=101 if hls else 0, segments_done=51 if hls else 0)
    queue.items["one"] = row
    writer = mobile_transfer.TransferWriter(queue, row, None, None)

    def sample(t, delta=0):
        now[0] = 100 + t
        row["received"] += delta
        if hls:
            row["segments_done"] += delta // 100
        writer.observe(delta)
        item, = queue.command("list", {})["items"]
        return item["speed"], item["download_eta"]

    sample(0, 100)
    speed, eta = sample(2, 1000)
    assert speed > 0 and eta
    now[0] += 1
    assert queue.command("list", {})["items"][0]["speed"] == speed
    now[0] += 4
    stalled = queue.command("list", {})["items"][0]
    assert stalled["speed"] == 0 and stalled["download_eta"] is None
    assert sample(8) == (0, None)
    assert sample(10, 200)[1] is None
    speed, eta = sample(12, 1000)
    assert speed > 0 and eta
    row['mux_progress'] = 7
    assert sample(13) == (0, None)
    queue._save()
    assert "last_progress" not in queue.journal.read_text(encoding="utf-8")


@pytest.mark.parametrize("old_number,manual", [("SYN-450", False), ("syn450", True), ("SYN-999", False), ("", False)])
def test_reused_media_path_refreshes_facts_without_overwriting_manual_fields(tmp_path, monkeypatch, old_number, manual):
    from core import database, mobile_download
    from core.path_utils import to_file_uri

    db = tmp_path / "library.db"
    database.init_db(db)
    repo = database.VideoRepository(db)
    monkeypatch.setattr(database, "get_db_path", lambda: db)
    monkeypatch.setattr(mobile_download, "load_config", lambda: {"gallery": {"directories": [str(tmp_path)]}})
    file = tmp_path / "SYN-450.mp4"
    uri = to_file_uri(str(file))
    old = database.Video(path=uri, number=old_number, title="Previous", size_bytes=456,
                         original_title="Original" if manual else "", actresses=["Previous cast"],
                         user_tags=["Keep"], mtime=100.0)
    repo.upsert(old)
    repo.set_user_rating(uri, 2)
    if manual:
        from contextlib import closing
        with closing(repo._get_connection()) as conn:
            conn.execute("UPDATE videos SET cast_original='[]' WHERE path=?", (uri,))
            conn.commit()
    file.write_bytes(MOVIE)
    meta = {"title": "New copy", "number": "SYN-450", "actor": "New cast"}
    if old_number in ("SYN-999", ""):
        with pytest.raises(DownloadError, match="index_conflict"):
            mobile_download._index(file, meta)
        assert repo.get_by_path(uri).size_bytes == 456
    else:
        assert mobile_download._index(file, meta) == uri
        fresh = repo.get_by_path(uri)
        assert fresh.size_bytes == len(MOVIE)
        assert fresh.mtime == pytest.approx(file.stat().st_mtime, abs=.001)
        assert fresh.title == ("Previous" if manual else "New copy")
        assert fresh.actresses == (["Previous cast"] if manual else ["New cast"])
        assert fresh.original_title == old.original_title
        # Repeated indexing of the exact same file is idempotent.
        assert mobile_download._index(file, dict(meta, title="Late search result")) == uri
        assert repo.get_by_path(uri).title == fresh.title
    saved = repo.get_by_path(uri)
    assert saved.user_rating == 2 and saved.user_tags == ["Keep"]
    assert file.read_bytes() == MOVIE


def test_identifier_conflict_marks_saved_file_for_review_without_retransfer(env, origin):
    root, _, _, queue, create, _ = env
    def conflict(path, meta):
        raise DownloadError("index_conflict")
    queue.index = conflict
    create()
    job = wait(queue, "unindexed")
    assert job["error"] == "index_conflict" and (root / "Fixture/Fixture.mp4").is_file()
    queue.index = lambda path, meta: "file:///verified.mp4"
    queue.command("resume", job)
    assert wait(queue, "done")["path"] == "file:///verified.mp4"
    assert len(origin[1]) == 1


def test_detached_removal_retains_unreachable_parts(env):
    root, private, cfg, queue, create, _ = env
    create(endpoint="/slow")
    row = wait(queue, "started")
    queue.command("pause", row)
    row = wait(queue, "paused")
    parts = list(root.rglob("*.part"))
    assert parts
    cfg["gallery"]["directories"] = []
    assert queue.command("list", {})["items"][0]["record_only"]
    before = [p.read_bytes() for p in parts]
    assert queue.command("remove", row)["items"] == []
    assert [p.read_bytes() for p in parts] == before
    assert "SecretKey" not in queue.backup.read_text(encoding="utf8")


def test_unindexed_requires_same_contents_even_if_size_and_timestamp_match(env, origin):
    import os
    root, _, _, queue, create, indexed = env
    write = queue.index
    queue.index = lambda *a: (_ for _ in ()).throw(OSError("db busy"))
    create(meta={"number": "QA-123", "actor": "First"})
    row = wait(queue, "unindexed")
    target = root / "Fixture" / "Fixture.mp4"
    stamp = target.stat().st_mtime_ns
    with target.open("r+b") as stream:
        stream.seek(len(MOVIE) // 2)
        stream.write(b"changed")
    os.utime(target, ns=(stamp, stamp))
    queue.index = write
    queue.command("resume", row)
    assert wait(queue, "unindexed")["error"] == "saved_changed"
    assert not indexed and len(origin[1]) == 1 and target.is_file()


@pytest.mark.parametrize("conflict", ["name", "nfo"])
def test_index_conflict_allows_explicit_local_recovery(env, origin, monkeypatch, conflict):
    from core import database, mobile_download
    from core.path_utils import to_file_uri
    root, private, cfg, queue, create, _ = env
    db = private / "library.db"
    database.init_db(db)
    repo = database.VideoRepository(db)
    monkeypatch.setattr(database, "get_db_path", lambda: db)
    monkeypatch.setattr(mobile_download, "load_config", lambda: cfg)
    name = "XYZ-999" if conflict == "name" else "Fixture"
    folder = root / name
    folder.mkdir()
    file = folder / (name + ".mp4")
    uri = to_file_uri(str(file))
    nfo = file.with_suffix(".nfo")
    xml = "<movie><num>WRONG-662</num><genre>Other</genre><actor><name>Wrong</name></actor></movie>"
    nfo.write_text(xml)
    queue.index = mobile_download._index
    create(name=name, meta={"number": "ABC-123", "actor": "First"})
    result = wait(queue, "unindexed", name)
    assert not repo.get_by_path(uri)
    assert result["error"] == ("name_conflict" if conflict == "name" else "nfo_conflict")
    queue.command("index_file", result)
    assert wait(queue, "done", name)["path"] == uri
    row = repo.get_by_path(uri)
    assert row.number == ("XYZ-999" if conflict == "name" else "ABC-123")
    assert row.actresses == ([] if conflict == "name" else ["First"])
    assert not row.tags and nfo.read_text() == xml and len(origin[1]) == 1


def test_truncated_download_record_falls_back_to_saved_copy(env):
    root, private, cfg, queue, create, _ = env
    create()
    wait(queue, "done")
    queue.stop()
    assert "SecretKey" not in queue.backup.read_text(encoding="utf-8")
    queue.journal.write_bytes(b'{"items":[')
    restored = DownloadQueue(private, lambda: cfg)
    try:
        data = restored.command("list", {})
        assert data["notice"] == "recovered"
        assert data["items"][0]["state"] == "done"
        assert restored.damaged.read_bytes() == b'{"items":['
        assert (root / "Fixture/Fixture.mp4").read_bytes() == MOVIE
    finally:
        restored.stop()


def test_unrecoverable_download_queue_needs_explicit_rebuild(tmp_path):
    damaged = tmp_path / "video-downloads.json"
    damaged.write_bytes(b"bad")
    queue = DownloadQueue(tmp_path, lambda: {})
    try:
        assert queue.command("list", {})["notice"] == "rebuild"
        with pytest.raises(DownloadError, match="journal"):
            queue.command("settings", dict(max_files=1, threads=1, limit_kib=0))
        queue.command("recover", {})
        assert queue.command("list", {})["notice"] == ""
        assert queue.damaged.read_bytes() == b"bad"
    finally:
        queue.stop()


def test_bad_row_cannot_hide_all_other_downloads(env):
    _, private, cfg, queue, create, _ = env
    create()
    wait(queue, "done")
    queue.stop()
    data = json.loads(queue.journal.read_text("utf-8"))
    data["items"][:0] = [
        None, {}, {"id": "e" * 32, "state": "paused"}, 4,
        dict(data["items"][0], id="1" * 32, state="paused", url="https://[broken"),
        dict(data["items"][0], id="2" * 32, state="paused", url="https://example.test",
             pending_stamp={"unexpected": "value"}),
        dict(data["items"][0], id="3" * 32, received=2**72),
    ]
    queue.journal.write_text(json.dumps(data), encoding="utf8")
    repaired = DownloadQueue(private, lambda: cfg)
    try:
        reply = repaired.command("list", {})
        assert reply["notice"] in {"partial", "recovered"}
        assert len(reply["items"]) == 1 and reply["items"][0]["state"] == "done"
    finally:
        repaired.stop()


def test_hls_prefetch_depth_is_bounded_with_six_files_and_sixteen_workers():
    from core.mobile_hls import _prefetch_depth

    assert _prefetch_depth(4, 1) >= 12
    for files in range(1, 7):
        for threads in range(1, 17):
            depth = _prefetch_depth(threads, files)
            assert 2 <= depth <= 16
            assert files * threads * depth * 65536 <= 12 * 1024**2


def test_same_volume_mp4_overlaps_and_exposes_only_verified_progress(env, monkeypatch, origin):
    from core import mobile_download, mobile_remux
    root, private, cfg, q, create, indexed = env
    seen = []
    phases = []
    entered = threading.Event()
    lock_acquired = threading.Event()
    release = threading.Event()

    def convert(src, dst, advance, source, target):
        assert (source, target) == ('.ts', '.mp4')
        entered.set()
        pos = 0
        while True:
            end = advance(pos)
            if end <= 0:
                break
            source = root/'Fixture'
            data = next(f for f in source.glob('*.part') if f.stat().st_size >= end).read_bytes()
            seen.append(data[pos:end])
            pos = end
            dst.write(MOVIE[:512] if len(seen) == 1 else MOVIE[512:640])
            dst.flush()
        assert release.wait(6)

    def observe():
        row = q.command('list', {})['items'][0]
        phases.append(row)
        return row

    publish = mobile_download._publish
    def publish_blocked(*args):
        def poll():
            observe()
            lock_acquired.set()
        t = threading.Thread(target=poll, daemon=True)
        t.start()
        assert lock_acquired.wait(2)
        with pytest.raises(DownloadError, match='busy'):
            q.command('pause', {'id': phases[-1]['id']})
        return publish(*args)

    sync = mobile_download.os.fsync
    def check_sync(fd):
        row = next(iter(q.items.values()), {})
        if row.get('mux_id'):
            for f in (root/'Fixture').glob('*.part'):
                if f.stem.endswith(row['mux_id']) and f.stat().st_size > 0:
                    import os
                    if os.path.samestat(os.fstat(fd), f.stat()):
                        observe()
        return sync(fd)

    monkeypatch.setattr(mobile_download, '_publish', publish_blocked)
    monkeypatch.setattr(mobile_download.os, 'fsync', check_sync)
    monkeypatch.setattr(mobile_remux, 'supports_live', lambda source, target: target == '.mp4')
    monkeypatch.setattr(mobile_remux, 'convert_live', convert)
    create(endpoint='/hls/cut.m3u8', hls_format='mp4')
    try:
        assert entered.wait(3)
        row = q.command('list', {})['items'][0]
        assert row['inline_mux'] and not row['private_stage']
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = q.command('list', {})['items'][0]
            if (row.get('finish_stage') == 'merging' and row.get('output_bytes', 0) > 0
                    and row.get('mux_progress') == 99):
                break
            time.sleep(.02)
        assert row['finish_stage'] == 'merging'
        assert row['output_bytes'] >= 512
        assert row['download_eta'] is None and row['mux_progress'] == 99
        assert not (root/'Fixture/Fixture.mp4').exists()
    finally:
        release.set()
    row = wait(q, 'done')
    assert not row['finish_stage'] and not row['output_bytes']
    assert [x['finish_stage'] for x in phases] == ['syncing', 'publishing']
    assert all(x['download_eta'] is None and x['mux_progress'] is None for x in phases)
    assert b''.join(seen) == TS[1]+TS[0]+TS[2] and len(indexed) == 1
    assert not list(root.rglob('*.part')) and not list(private.glob('*.part'))


def test_live_reader_yields_aligned_updates_inside_a_large_committed_prefix(monkeypatch):
    from core import mobile_remux

    ends = []
    size = 188 * 75000
    def convert(src, dst, advance, source, target):
        assert (source, target) == ('.ts', '.mp4')
        pos = 0
        while (end := advance(pos)) > 0:
            ends.append(end)
            pos = end

    monkeypatch.setattr(mobile_remux, 'convert_live', convert)
    mux = mobile_remux.Progressive(None, None, lambda: None, lambda percent: None, size, '.ts', '.mp4')
    try:
        mux.finish()
    finally:
        mux.close()
    assert len(ends) >= 4 and ends[-1] == size
    assert all(n % 188 == 0 and 0 < n-p <= 4*1024*1024 for p, n in zip([0]+ends, ends))


def test_sd_stage_uses_active_claims_and_reserves_space_for_the_system(env, monkeypatch):
    from types import SimpleNamespace
    from core import mobile_download

    root, private, cfg, q, create, indexed = env
    monkeypatch.setattr(mobile_download, 'separate_storage', lambda *_: True)
    mb = 1024 * 1024
    tune(q, threads=4, files=6)
    def preview(size, free):
        monkeypatch.setattr(mobile_download.shutil, 'disk_usage',
                            lambda p: SimpleNamespace(free=(free if p == private else 8192)*mb))
        return q.command('space', dict(root=str(root), source_ext='.ts', hls_format='mp4',
                                       size=size*mb))['private_stage']

    assert preview(1000, 2400)
    assert not preview(1000, 1900)
    assert preview(0, 3300)
    assert not preview(0, 2900)
    q.staging_claims['another'] = 850 * mb
    assert not preview(1000, 2400)
    assert preview(1000, 3400)


def test_hls_idle_reader_prefetches_without_waiting_for_the_first_segment(env, monkeypatch):
    from core import mobile_hls
    root, _, _, q, create, indexed = env
    tune(q, threads=2)
    reached = threading.Event()
    attempt = mobile_hls._part_attempt
    running = 0
    peak = 0
    guard = threading.Lock()
    order = []
    def controlled(index, *args):
        nonlocal running, peak
        with guard:
            running += 1
            peak = max(peak, running)
        try:
            if index == 0:
                assert reached.wait(2)
            if index == 2:
                reached.set()
            if index == 1:
                # Fill all payload slots. Finishing a segment must not wait
                # for the reader to free a slot just to post its sentinel.
                put = args[-2]
                size = len(TS[0]) // 4
                for start in range(0, len(TS[0]), size):
                    put(TS[0][start:start+size])
            else:
                attempt(index, *args)
            order.append(index)
        finally:
            with guard:
                running -= 1

    monkeypatch.setattr(mobile_hls, '_part_attempt', controlled)
    create(endpoint='/hls/parallel.m3u8', hls_format='auto')
    assert reached.wait(3)
    done = wait(q, 'done')
    assert peak == 2 and order[0] == 1 and sorted(order) == list(range(23))
    assert len(indexed) == 1 and done['segments_done'] == 23
    assert (root/'Fixture/Fixture.ts').read_bytes() == TS[1] + TS[0] + b''.join(TS)*3


def test_hls_reader_memory_budget_includes_lookahead():
    from core.mobile_hls import _prefetch_plan
    for files in range(1, 7):
        for threads in range(1, 17):
            pending, depth, chunk = _prefetch_plan(threads, files)
            assert threads <= pending <= 2 * threads
            assert 2 <= depth <= 16
            assert 65536 <= chunk <= 262144
            assert pending * depth * chunk * files <= 12 * 1024**2
    assert _prefetch_plan(1, 1)[0] == 1


def test_one_settings_read_per_queue_poll_for_paused_downloads(env):
    root, _, cfg, q, _, _ = env
    calls = []
    def read_config():
        calls.append(True)
        return cfg

    q.config = read_config
    for i in range(16):
        key = f"{i:032x}"
        q.items[key] = dict(id=key, root=str(root), name=f"Test{i}", state="paused",
                            error="", ext=".mp4", resumable=True, received=0, total=30,
                            speed=0, url="https://example.test/sample")
    assert not any(row['record_only'] for row in q.command('list', {})['items'])
    assert len(calls) == 1
    cfg["gallery"]["directories"] = []
    assert all(row['record_only'] for row in q.command('list', {})['items'])
    assert len(calls) == 2


@pytest.mark.parametrize('volume,mode', [
    ('same', 'live'), ('removable', 'live'), ('same', 'older_library'),
    ('removable', 'need_seek'), ('same', 'wrong_output'),
])
def test_ts_matroska_progressive_and_compatible_local_retry(env, monkeypatch, origin, volume, mode):
    from core import mobile_download, mobile_remux
    root, private, _, q, create, indexed = env
    stream = b''.join(TS)
    mkv = b'\x1a\x45\xdf\xa3' + b'M' * 508
    calls = []
    checks = []
    monkeypatch.setattr(mobile_download, 'separate_storage', lambda *_: volume == 'removable')

    def supports(source, target):
        checks.append((source, target))
        return mode != 'older_library'

    def live(src, dst, advance, source, target):
        assert source == '.ts'
        pos = 0
        while (end := advance(pos)) > 0:
            pos = end
        calls.append(('stream', target, pos))
        if mode == 'need_seek':
            raise DownloadError('remux')
        dst.write(MOVIE[:512] if mode == 'wrong_output' else mkv)

    def local(src, dst, before, after, progress):
        data = src.read()
        assert data == stream
        calls.append(('local', before, after))
        dst.write(mkv)

    monkeypatch.setattr(mobile_remux, 'supports_live', supports)
    monkeypatch.setattr(mobile_remux, 'convert_live', live)
    monkeypatch.setattr(mobile_remux, 'convert', local)
    create(endpoint='/hls/vod.m3u8', hls_format='mkv')
    row = wait(q, 'done')
    expected = []
    if mode != 'older_library':
        expected.append(('stream', '.mkv', len(stream)))
    if mode != 'live':
        expected.append(('local', '.ts', '.mkv'))
    assert calls == expected and set(checks) == {('.ts', '.mkv')}
    assert row['ext'] == '.mkv' and len(indexed) == 1
    assert (root/'Fixture'/'Fixture.mkv').read_bytes() == mkv
    assert not list(root.rglob('*.part')) and not list(private.glob('*.part'))


@pytest.mark.parametrize('choice', ['ts', 'mkv', 'mp4', 'auto'])
def test_fragmented_playlist_overlaps_only_when_changing_container(env, monkeypatch, origin, choice):
    from core import mobile_download, mobile_remux
    root, private, _, q, create, indexed = env
    monkeypatch.setattr(mobile_download, 'separate_storage', lambda *_: True)
    converted = choice in ('ts', 'mkv')
    expected = {'ts': TS[0], 'mkv': b'\x1a\x45\xdf\xa3' + b'M'*508}.get(choice, INIT + FRAGMENT)
    target = '.' + choice if converted else '.mp4'
    capability = []
    consumed = []

    def supports(source, dest):
        capability.append((source, dest))
        return True

    def live(src, dst, advance, source, dest):
        pos = 0
        while (end := advance(pos)) > 0:
            prefix = next(private.glob('*.part')).read_bytes()
            consumed.append((source, dest, prefix[pos:end]))
            pos = end
        dst.write(expected)

    monkeypatch.setattr(mobile_remux, 'supports_live', supports)
    monkeypatch.setattr(mobile_remux, 'convert_live', live)
    create(endpoint='/hls/fmp4.m3u8', hls_format=choice)
    row = wait(q, 'done')
    assert row['ext'] == target and row['segments_total'] == 1 and len(indexed) == 1
    assert capability == ([('.mp4', target)] if converted else [])
    assert all((a, b) == ('.mp4', target) for a, b, data in consumed)
    assert b''.join(chunk for _, _, chunk in consumed) == (INIT + FRAGMENT if converted else b'')
    assert (root/'Fixture'/('Fixture'+target)).read_bytes() == expected
    assert not list(private.glob('*.part')) and not list(root.rglob('*.part'))

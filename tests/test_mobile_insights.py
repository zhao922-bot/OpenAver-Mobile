"""Read-only mobile analytics must match the actual scoped, paged gallery."""
import json
import sqlite3
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import mobile_media
from core.database import AliasRepository, TagAliasRepository, Video, VideoRepository, init_db
from core.path_utils import to_file_uri
from web.routers import insights, showcase

SNAP = '/api/insights/snapshot?mobile_view=true'
AUDIT = '/api/insights/audit'
BROWSE = '/api/showcase/videos?mobile_view=true&paged=true&per_page=1'


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / 'movies'
    root.mkdir()
    db = tmp_path / 'library.db'
    init_db(db)
    cfg = {'gallery': {'directories': [{'path': str(root)}], 'min_size_mb': 0}}
    app = FastAPI()
    reads = []

    def probe(path):
        reads.append(path)
        return dict(width=1920, height=1080, codec='AVC', duration_ms=10000, subtitle_tracks=1)

    index = mobile_media.MediaIndex(tmp_path / 'media.sqlite', probe)
    monkeypatch.setattr(mobile_media, 'library_index', lambda path: index)
    for mod in (insights, showcase):
        monkeypatch.setattr(mod, 'get_db_path', lambda: db)
        monkeypatch.setattr(mod, 'load_config', lambda: cfg)
        app.include_router(mod.router)

    def add(name, num='ABC-123', **kw):
        file = root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(b'video')
        uri = to_file_uri(str(file))
        VideoRepository(db).upsert(Video(path=uri, number=num, title='Fixture', size_bytes=5,
                                         mtime=file.stat().st_mtime, **kw))
        return file

    showcase._clear_showcase_groups_cache()
    yield TestClient(app), add, db, cfg, index, reads
    index.stop()
    showcase._clear_showcase_groups_cache()


def test_gallery_scope_versions_segments_and_selection(library, monkeypatch):
    # Volatile disk free space is itself part of the representation and ETag.
    from core import mobile_insights
    monkeypatch.setattr(mobile_insights, 'disk_space', lambda *args: [])
    c, add, db, cfg, index, reads = library
    add('ABC-123/ABC-123-CD1.mp4', duration=90)
    add('ABC-123/ABC-123-CD2.mp4', duration=90)
    add('DEF-234.mp4', 'DEF-234', duration=40)
    add('DEF-234 UHD.mkv', 'DEF-234', duration=40)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE videos SET created_at='2024-02-01 08:09:10',user_rating=3")
        conn.execute("UPDATE videos SET user_rating=1,created_at='2023-08-12 01:02:03' WHERE path LIKE '%.mkv'")
        conn.execute("INSERT INTO videos(path) VALUES('file:///not-in-library/out.mp4')")
    resp = c.get(SNAP)
    data = resp.json()
    assert data['success'], data
    assert data['logicalTitles'] == c.get(BROWSE).json()['total'] == 2
    assert data['physicalRows'] == 4
    assert 'file:' not in resp.text and 'ABC-123' not in resp.text and 'Fixture' not in resp.text
    one, two = sorted(data['records'], key=lambda r: r['versions'])
    assert (one['files'], one['bytes'], one['minutes'], one['grade']) == (2, 10, 90, 3)
    assert (two['files'], two['bytes'], two['minutes'], two['grade']) == (2, 10, 40, 1)
    assert two['added'] == '2023-08-12T01:02:03Z'
    assert not reads
    assert 'id' not in c.get('/api/insights/snapshot').json()['records'][0]
    selected = c.post(BROWSE, json=[two['id'], two['id'], 999999]).json()
    assert selected['total'] == 1 and selected['videos'][0]['number'] == 'DEF-234'
    assert c.post(BROWSE, json=[]).json()['total'] == 0
    assert c.post(BROWSE, json=[one['id'], two['id']]).json()['total_pages'] == 2
    assert c.post(BROWSE + '&q=ZZZZ', json=[one['id']]).json()['total'] == 0
    assert c.get(SNAP, headers={'If-None-Match': resp.headers['etag']}).status_code == 304
    assert c.get('/api/insights/snapshot', headers={'If-None-Match': resp.headers['etag']}).status_code == 200


def test_alias_hidden_tags_unstarred_profiles_and_metadata(library):
    c, add, db, cfg, index, reads = library
    add('ABC-123.mp4', actresses=['A', 'AA', 'B'], maker=' Studio ', release_date='2024-03-21',
        tags=['Rare', 'X', 'Alias'], series='One', director='Z')
    AliasRepository(db).add('A', ['AA'])
    TagAliasRepository(db).add('X', ['Alias'])
    from core.mobile_tags import tag_preferences
    tag_preferences(db, add=['Rare'])
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO actresses (name,birth,height) VALUES ('A','1991-05-01','166')")
        for key, value in [('person.card:A', {'grade': 2, 'values': {'cup': 'F'}}),
                           ('person.profile:B', {'text': {'height': '158', 'birth': '1992-07-08'}})]:
            conn.execute('INSERT INTO app_meta (key,value) VALUES (?,?)', (key, json.dumps(value)))
    data = c.get(SNAP).json()
    assert data['success'], data
    r, = data['records']
    assert r['actresses'] == ['A', 'B'] and r['tags'] == ['X']
    assert r['maker'] == 'Studio' and 'tags' not in r['issues']
    assert 'nfo' in r['issues'] and 'cover' in r['issues']
    actors = data['actors']
    assert actors['A']['grade'] == 2 and actors['A']['cup'] == 'F'
    assert actors['A']['birth'] == '1991-05-01'
    assert actors['B']['grade'] == 0 and actors['B']['height'] == '158'
    assert 'Rare' not in json.dumps(data)


def test_opt_in_audit_sidecars_is_read_only_and_reports_unknown_separately(library):
    c, add, db, cfg, index, reads = library
    file = add('ABC-123/ABC-123.mp4', tags=['cached'])
    file.with_suffix('.srt').write_text('sub', encoding='utf8')
    file.with_suffix('.nfo').write_text('<movie><num>ABC-123</num></movie>', encoding='utf8')
    other = add('DEF-234/DEF-234.mp4', 'DEF-234')
    other.unlink()
    before = {p: p.read_bytes() for p in file.parent.iterdir()}
    initial = c.get(SNAP).json()
    a, b = sorted(initial['records'], key=lambda r: r['id'])
    assert a['embedded'] is None and not reads
    report = c.post(AUDIT, json={'ids': [a['id'], b['id'], 99999]}).json()
    assert report['success'], report
    assert set(report['rows']) == {str(a['id']), str(b['id'])}
    result = report['rows'][str(a['id'])]
    assert result['external'] is True and 'nfo' not in result['issues']
    assert 'tags' in result['issues'] and 'original' in result['issues']
    assert 'unreadable' in report['rows'][str(b['id'])]['issues']
    assert before == {p: p.read_bytes() for p in file.parent.iterdir()}
    assert c.post(AUDIT, json={'ids': ['../a.mp4']}).status_code == 422
    assert not reads
    index.pulse(active=True)
    deadline = time.monotonic() + 4
    while index.status()['pending'] and time.monotonic() < deadline:
        time.sleep(.02)
    done = c.get(SNAP).json()
    loaded = next(r for r in done['records'] if r['id'] == a['id'])
    assert loaded['quality'] == 'FHD' and loaded['embedded'] is True
    assert loaded['codec'] == 'AVC' and loaded['minutes'] == pytest.approx(1/6)
    assert reads == [str(file)]


def test_delta_avoids_duplicate_profiles_tracks_photo_changes_and_respects_ids(library, monkeypatch):
    c, add, db, cfg, index, reads = library
    from core import actress_photo
    photos = db.parent / 'photos'
    photos.mkdir()
    monkeypatch.setattr(actress_photo, 'GFRIENDS_DIR', photos)
    file = add('ABC-123.mp4', actresses=['A'])
    first = c.get(SNAP).json()
    row, = first['records']
    ids = [row['id'], row['id'], 90000000]
    same = c.get(SNAP, params={'mobile_view': True, 'after': first['revision']}).json()
    assert same['changes'] == same['removed'] == []
    assert 'actors' not in same and 'records' not in same and 'duplicates' not in same
    (photos / 'A.jpg').write_bytes(b'fixture')
    import os
    os.utime(photos, (time.time() + 5,) * 2)
    picture = c.get(SNAP, params={'mobile_view': True, 'after': first['revision']}).json()
    assert picture['actors']['A']['hasPhoto']
    assert picture['revision'] != first['revision']
    assert picture['changes'] == []
    response = c.post('/api/insights/labels', json=ids)
    assert response.json()['labels'] == {str(row['id']): 'ABC-123'}
    assert file.name not in response.text
    for url, payload in [('/api/insights/labels', [1] * 33), (AUDIT, {'ids': [1] * 33})]:
        assert c.post(url, json=payload).status_code == 400
    with sqlite3.connect(db) as conn:
        conn.execute('DELETE FROM videos')
    deleted = c.get(SNAP, params={'mobile_view': True, 'after': picture['revision']}).json()
    assert deleted['removed'] == [row['id']]
    assert not deleted['changes']
    assert c.post('/api/insights/labels', json=ids).json()['labels'] == {}
    assert not reads


def test_audit_key_ignores_grade_and_probe_but_tracks_source_files_and_nfo(library):
    c, add, db, cfg, index, reads = library
    add('ABC-123.mp4')
    data = c.get(SNAP).json()
    row, = data['records']
    check = c.post(AUDIT, json={'ids': [row['id']]}).json()['rows'][str(row['id'])]
    assert check['auditKey'] == row['auditKey']
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE videos SET user_rating=2')
    changed = c.get(SNAP, params={'mobile_view': True, 'after': data['revision']}).json()
    assert changed['changes'][0]['grade'] == 2
    assert changed['changes'][0]['auditKey'] == check['auditKey']
    assert 'actors' not in changed
    index.pulse(active=True, retry=True, refresh_tracks=True)
    deadline = time.monotonic() + 3
    while index.status()['pending'] and time.monotonic() < deadline:
        time.sleep(.02)
    probed = c.get(SNAP).json()
    assert probed['records'][0]['embedded']
    assert probed['records'][0]['auditKey'] == check['auditKey']
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE videos SET nfo_mtime=22.0")
    edited = c.get(SNAP).json()['records'][0]
    assert edited['auditKey'] != check['auditKey']
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE videos SET size_bytes=567")
    assert c.get(SNAP).json()['records'][0]['auditKey'] != edited['auditKey']


def test_storage_counts_once_and_temporary_files_are_never_removed(library, monkeypatch):
    c, add, db, cfg, index, reads = library
    file = add('ABC-123/ABC-123.mp4')
    other = file.parent.parent / 'Other'
    other.mkdir()
    cfg['gallery']['directories'].append({'path': str(other)})
    from core import mobile_download
    monkeypatch.setattr(mobile_download, '_instance', None)
    part = file.parent / ('.openaver_' + '1' * 32 + '.part')
    part.write_bytes(b'still needed')
    (file.parent / '.openaver_not-mine.part').write_bytes(b'ignore')
    snap = c.get(SNAP).json()
    volume, = snap['storage']
    assert 0 < volume['free'] <= volume['total']
    assert set(volume['folders']) == {'movies', 'Other'}
    result = c.post(AUDIT, json={'ids': [], 'downloads': True}).json()
    assert result['temporary'] == {'bytes': len(b'still needed'), 'count': 1, 'untracked': None}
    assert part.read_bytes() == b'still needed'


def test_file_audit_does_not_lose_originals_known_by_the_library_or_local_title_cache(library, monkeypatch):
    c, add, db, cfg, index, reads = library
    from core import mobile_name_online as titles
    monkeypatch.setattr(titles, 'providers', lambda: ['javbus'])
    add('ABC-123.mp4', original_title='春の日')
    cached = add('DEF-234.mp4', 'DEF-234')
    added = c.get(SNAP).json()
    before = sorted(added['records'], key=lambda item: item['id'])
    assert 'original' not in before[0]['issues']
    assert 'original' in before[1]['issues']
    titles.TitleCache(db).store('javbus', 'DEF-234', '夏の日')
    changed = c.get(SNAP).json()
    a, b = sorted(changed['records'], key=lambda item: item['id'])
    assert 'original' not in b['issues'] and 'nfo' in b['issues']
    assert changed['revision'] != added['revision']
    report = c.post(AUDIT, json={'ids': [a['id'], b['id']]}).json()
    for item in report['rows'].values():
        assert 'original' not in item['issues']
        assert 'nfo' in item['issues']
    assert not cached.with_suffix('.nfo').exists() and not reads


def test_bad_optional_profile_does_not_hide_the_rest_of_the_dashboard(library):
    c, add, db, cfg, index, reads = library
    add('ABC-123.mp4', actresses=['A', 'B', 'C'])
    with sqlite3.connect(db) as conn:
        for n, value in [('A', '{'), ('B', '{"text":"invalid"}'), ('C', '{"text":{"birth":"2001-05-06"}}')]:
            conn.execute('INSERT INTO app_meta (key,value) VALUES (?,?)', ('person.profile:' + n, value))
    data = c.get(SNAP).json()
    assert data['success'] and data['actors']['C']['birth'] == '2001-05-06'
    assert data['duplicates'] == []


def test_rating_change_only_rebuilds_affected_records_and_never_reuses_stale_ones(library, monkeypatch):
    from core import mobile_insights
    from core.mobile_tags import tag_preferences
    c, add, db, cfg, index, reads = library
    add('ABC-123.mp4', tags=['Visible'], actresses=['Artist'])
    add('DEF-234.mp4', 'DEF-234', tags=['Visible'])
    first = c.get(SNAP).json()
    rebuilt = []
    original = mobile_insights.record

    def count(work, *args, **kwargs):
        rebuilt.append(work.lead.members[0].number)
        return original(work, *args, **kwargs)

    monkeypatch.setattr(mobile_insights, 'record', count)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE videos SET user_rating=2 WHERE number='DEF-234'")
    change = c.get(SNAP, params={'mobile_view': True, 'after': first['revision']}).json()
    assert change['changes'][0]['grade'] == 2 and len(change['changes']) == 1
    assert rebuilt == ['DEF-234']
    tag_preferences(db, add=['Visible'])
    assert all(row['tags'] == [] for row in c.get(SNAP).json()['records'])
    add('more/ABC-123.mp4')
    assert sum('duplicate' in row['issues'] for row in c.get(SNAP).json()['records']) == 2
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE videos SET maker='Different' WHERE number='DEF-234'")
    assert any(row['maker'] == 'Different' for row in c.get(SNAP).json()['records'])
    assert not reads

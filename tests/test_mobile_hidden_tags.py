"""Tag hiding must be reversible even for aliases and downloaded personal tags."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from core.database import TagAliasRepository, VideoRepository, init_db
from core.database.video import Video
from core.path_utils import to_file_uri
from web.routers import collection, insights, showcase, tags


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    db = tmp_path / 'app.db'
    folder = tmp_path / 'media'
    folder.mkdir()
    film = folder / 'sample.mp4'
    film.write_bytes(b'fixture')
    nfo = film.with_suffix('.nfo')
    nfo.write_text('<movie><tag>Hd</tag><usertag>UHD</usertag></movie>', encoding='utf8')
    init_db(db)
    app = FastAPI()
    for mod in [tags, showcase, insights, collection]:
        monkeypatch.setattr(mod, 'get_db_path', lambda: db)
        if hasattr(mod, 'load_config'):
            monkeypatch.setattr(mod, 'load_config', lambda: {'gallery': {'directories': [{'path': str(folder)}]}})
        app.include_router(mod.router)
    app.include_router(collection.user_tags_router)
    uri = to_file_uri(str(film))
    VideoRepository(db).upsert(Video(path=uri, tags=['Hd', 'Other'], user_tags=['UHD', 'Mine']))
    TagAliasRepository(db).add('HiDef', ['hd', 'UHD'])
    return TestClient(app), db, uri, nfo


def test_hide_and_restore_aliases_from_browse_detail_stats_and_filters_without_writes(catalog):
    c, db, uri, nfo = catalog
    disk = nfo.read_bytes()
    def browse(**extra):
        return c.get('/api/showcase/videos', params=dict(mobile_view=True, **extra)).json()
    def insight():
        return c.get('/api/insights/snapshot').json()['records'][0]['tags']
    assert browse()['videos'][0]['tags'] == 'Hd,Other'
    before = insight()
    r = c.post('/api/tags/hidden', json={'add':[' HiDef ', 'HIDEF', 'Bonus']})
    assert r.status_code == 200, r.text
    assert r.json()['entries'] == ['HiDef', 'Bonus']
    assert set(r.json()['effective']) >= {'hd', 'uhd', 'hidef', 'bonus'}
    assert browse(tag='Hd')['total'] == 0
    assert browse(q='uhd')['total'] == 0
    assert browse(tag='Other')['total'] == 1
    for row in [browse()['videos'][0], c.get('/api/showcase/video', params={
        'mobile_view':True, 'path':uri}).json()['video']]:
        assert row['tags'] == 'Other' and row['user_tags'] == ['Mine']
    assert insight() == ['Other']
    top = c.get('/api/tags/top?min_count=1').json()
    assert top['items'] == [{'tag':'Other','count':1}] and top['total_unique_tags'] == 1
    assert VideoRepository(db).get_by_path(uri).user_tags == ['UHD','Mine']
    assert c.post('/api/tags/hidden', json={'remove':['hidef']}).json()['entries'] == ['Bonus']
    row = browse()['videos'][0]
    assert row['user_tags'] == ['UHD','Mine'] and row['tags'] == 'Hd,Other'
    assert insight() == before and nfo.read_bytes() == disk


def test_alias_change_and_hidden_personal_tag_guard(catalog):
    c, db, uri, nfo = catalog
    disk = nfo.read_bytes()
    assert c.post('/api/tags/hidden', json={'add':['HiDef']}).status_code == 200
    row = c.post('/api/user-tags', json={'file_path':uri, 'add':['hd']}).json()
    assert not row['success'] and row['code'] == 'tag_hidden'
    assert nfo.read_bytes() == disk
    TagAliasRepository(db).delete('HiDef')
    hidden = c.get('/api/tags/hidden').json()
    assert hidden['effective'] == ['hidef']
    assert c.get('/api/showcase/videos').json()['videos'][0]['tags'] == 'Hd,Other'


def test_invalid_batch_writes_nothing(catalog):
    c, db, uri, nfo = catalog
    assert c.post('/api/tags/hidden', json={'add':['Good', '  ']}).status_code == 400
    assert c.get('/api/tags/hidden').json()['entries'] == []

"""A merge is a reversible change of identity, never a media rewrite."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.database import Actress, ActressRepository, AliasRepository, Video, VideoRepository, init_db
from core.database import connection
from web.routers import actress


@pytest.fixture
def cards(tmp_path, monkeypatch):
    path = tmp_path / 'profiles.db'
    monkeypatch.setattr(connection, 'get_db_path', lambda: path)
    monkeypatch.setattr(actress, 'get_local_photo_path', lambda name: None)
    monkeypatch.setattr(actress, 'load_config', lambda: {'gallery': {}})
    init_db(path)
    actors, aliases, videos = ActressRepository(path), AliasRepository(path), VideoRepository(path)
    actors.save(Actress(name='Ada', birth='1994-01-01', height='161cm', aliases=['AA']))
    actors.save(Actress(name='Bea', birth='1996-10-03', hobby='Reading', hometown='Tokyo'))
    aliases.add('Ada', ['AA'])
    aliases.add('Bea', ['BB'])
    for i, people in enumerate([['AA'], ['Bea'], ['BB','Ada'], ['Cara'], ['Dora']]):
        videos.upsert(Video(path=f'file:///media/X-{100+i}.mp4', actresses=people))
    app = FastAPI()
    app.include_router(actress.router)
    with TestClient(app) as client:
        yield client, actors, aliases, videos


BASE = '/api/actresses/cards/'


def info(c, name='Ada'):
    r = c.get(BASE + 'info', params={'name':name})
    assert r.status_code == 200, r.text
    return r.json()


def edit(c, name='Ada', **kw):
    body = {'name': name, 'revision': info(c, name)['revision'], **kw}
    return c.post(BASE + 'edit', json=body)


def pair(c, name='Ada', other='Bea'):
    data = dict(name=name, other=other)
    r = c.post(BASE + 'preview', json=data)
    assert r.status_code == 200, r.text
    return data, r.json()


def test_edit_preserves_unspecified_fields_and_locks_exclude_later_updates(cards):
    c, actors, aliases, _ = cards
    assert edit(c, fields={'height':'165', 'hobby':'Swim'}, aliases=['AA','A2'],
                locked=['height','hobby']).status_code == 200
    assert actors.get_by_name('Ada').height == '165cm'
    assert actors.get_by_name('Ada').birth == '1994-01-01'
    assert aliases.resolve('A2') == {'Ada','AA','A2'}
    actors.update_fields('Ada', {'hobby':'Lost', 'hometown':'Osaka'})
    assert actors.get_by_name('Ada').hobby == 'Swim'
    assert actors.get_by_name('Ada').hometown == 'Osaka'
    actors.save(Actress(name='Ada', height='153cm', hobby='Overwrite', cup='B'))
    data = info(c)
    assert data['fields']['height'] == '165cm' and data['fields']['cup'] == 'B'
    assert set(data['locked']) == {'height','hobby'}
    assert edit(c, fields={'hobby':''}, locked=['height']).status_code == 200
    assert not actors.get_by_name('Ada').hobby
    actors.update_fields('Ada', {'hobby':'Music'})
    assert actors.get_by_name('Ada').hobby == 'Music'


def test_manual_card_never_adds_a_favorite_and_survives_later_favorite(cards):
    c, actors, aliases, _ = cards
    assert edit(c, 'Cara', fields={'name_en':'Carol','hobby':'Music'}, locked=['hobby']).status_code == 200
    assert not actors.exists('Cara')
    detail = c.get('/api/actresses/Cara').json()
    assert detail['actress']['hobby'] == 'Music' and not detail['is_favorite']
    actors.save(Actress(name='Cara', hobby='Web', birth='1993-01-01'))
    assert actors.get_by_name('Cara').hobby == 'Music'
    assert actors.get_by_name('Cara').birth == '1993-01-01'


@pytest.mark.parametrize('bad', [{'birth':'2020-02-31'}, {'height':'50'}, {'name':'BAD'},
                                  {'cup':'77'}, {'waist':'85oops'}, {'blog_url':'javascript:bad'}])
def test_invalid_field_rolls_back_alias_edits(cards, bad):
    c, actors, aliases, _ = cards
    assert edit(c, fields=bad, aliases=['X']).status_code == 400
    assert aliases.resolve('Ada') == {'Ada','AA'}
    assert actors.get_by_name('Ada').height == '161cm'


def test_reject_conflicting_alias_and_stale_form(cards):
    c, actors, aliases, _ = cards
    before = info(c)
    assert edit(c, aliases=['BB']).status_code == 409
    assert edit(c, aliases=['Bea']).status_code == 409
    assert aliases.resolve('AA') == {'Ada','AA'}
    assert edit(c, fields={'agency':'A Studio'}).status_code == 200
    assert c.post(BASE+'edit',json={'name':'Ada','fields':{'agency':'stale'},
                                    'revision':before['revision']}).status_code == 409
    assert actors.get_by_name('Ada').agency == 'A Studio'


def test_merge_preview_deduplicates_counts_and_undo_restores_both_groups(cards):
    c, actors, aliases, videos = cards
    original = {v.path:v.actresses for v in videos.get_all()}
    assert edit(c, fields={'hometown':''}, locked=['hometown']).status_code == 200
    data, preview = pair(c)
    assert preview['affected'] == 3
    assert preview['keep']['count'] == 2 and preview['other']['count'] == 2
    assert actors.exists('Bea') and aliases.resolve('Ada') == {'Ada','AA'}
    assert c.post(BASE+'merge',json={**data,'revision':preview['revision']}).status_code == 200
    assert not actors.exists('Bea')
    merged = actors.get_by_name('Ada')
    assert merged.hobby == 'Reading' and merged.birth == '1994-01-01' and not merged.hometown
    assert aliases.resolve('BB') == {'Ada','AA','Bea','BB'}
    after = info(c)
    assert after['undo'] == 'Bea'
    assert c.post(BASE+'undo',json={'name':'Ada','revision':after['revision']}).status_code == 200
    assert actors.get_by_name('Bea').hobby == 'Reading' and not actors.get_by_name('Ada').hobby
    assert aliases.resolve('AA') == {'Ada','AA'} and aliases.resolve('BB') == {'Bea','BB'}
    assert not info(c)['undo']
    assert {v.path:v.actresses for v in videos.get_all()} == original


def test_stale_merge_or_undo_does_not_overwrite_new_data(cards):
    c, actors, aliases, _ = cards
    data, before = pair(c)
    actors.update_fields('Bea', {'agency':'Changed'})
    assert c.post(BASE+'merge',json={**data,'revision':before['revision']}).status_code == 409
    data, latest = pair(c)
    assert c.post(BASE+'merge',json={**data,'revision':latest['revision']}).status_code == 200
    undo = info(c)['revision']
    actors.update_fields('Ada', {'agency':'Changed again'})
    assert c.post(BASE+'undo',json={'name':'Ada','revision':undo}).status_code == 409
    assert actors.get_by_name('Ada').agency == 'Changed again'
    assert aliases.resolve('BB') == {'Ada','AA','Bea','BB'}


def test_library_only_cards_merge_and_undo_without_becoming_favorites(cards):
    c, actors, aliases, _ = cards
    assert edit(c, 'Dora', fields={'hobby':'Hiking'}).status_code == 200
    data, preview = pair(c,'Cara','Dora')
    assert preview['affected'] == 2
    assert c.post(BASE+'merge',json={**data,'revision':preview['revision']}).status_code == 200
    assert info(c,'Cara')['fields']['hobby'] == 'Hiking' and not actors.exists('Cara')
    assert aliases.resolve('Dora') == {'Cara','Dora'}
    assert c.post(BASE+'undo',json={'name':'Cara','revision':info(c,'Cara')['revision']}).status_code == 200
    assert aliases.resolve('Dora') == {'Dora'}
    assert info(c,'Dora')['fields']['hobby'] == 'Hiking'


def test_changing_primary_retains_old_name_and_favorite(cards):
    c, actors, aliases, _ = cards
    assert edit(c, primary='AA', aliases=['AA']).status_code == 200
    assert actors.get_by_name('AA').birth == '1994-01-01' and not actors.exists('Ada')
    assert aliases.get_by_primary('AA').aliases == ['Ada']
    assert edit(c,'AA',primary='Bea').status_code == 409


def test_actor_grades_survive_photo_refresh_and_undo(cards):
    c, actors, aliases, _ = cards
    assert c.get(BASE+'choices').json()['names'] == ['Ada','Bea','Cara','Dora']
    assert c.post(BASE+'grade', json={'name':'Ada', 'tier':'silver'}).status_code == 200
    actors.update_fields('Ada', {'photo_source':'local_crop'})
    assert c.get('/api/actresses/Ada').json()['actress']['grade'] == 2
    assert c.post(BASE+'grade', json={'name':'Cara', 'tier':'bronze'}).status_code == 404
    assert c.get('/api/actresses').json()['actresses'][0]['grade'] == 2
    data, preview = pair(c)
    assert c.post(BASE+'merge', json={**data,'revision':preview['revision']}).status_code == 200
    assert c.get('/api/actresses/Ada').json()['actress']['grade'] == 1
    assert c.post(BASE+'undo', json={'name':'Ada','revision':info(c)['revision']}).status_code == 200
    assert c.get('/api/actresses/Ada').json()['actress']['grade'] == 2


def test_preview_can_keep_either_side_after_comparison(cards):
    c, actors, aliases, _ = cards
    data, preview = pair(c)
    swapped = dict(name='Bea',other='Ada',revision=preview['revision'])
    assert c.post(BASE+'merge',json=swapped).status_code == 200
    assert not actors.exists('Ada') and actors.get_by_name('Bea').birth == '1996-10-03'
    assert actors.get_by_name('Bea').height == '161cm'


def test_renamed_actor_keeps_photo_in_detail_and_list_without_moving_it(cards, monkeypatch, tmp_path):
    c, actors, aliases, _ = cards
    image = tmp_path / 'Ada.jpg'
    image.write_bytes(b'actor-original')
    monkeypatch.setattr(actress, 'get_local_photo_path', lambda n: image if n == 'Ada' else None)
    assert edit(c, primary='Adriana').status_code == 200
    url = '/api/actresses/photo/Adriana'
    assert c.get('/api/actresses/Adriana').json()['actress']['photo_url'] == url
    rows = c.get('/api/actresses').json()['actresses']
    assert next(a for a in rows if a['name'] == 'Adriana')['photo_url'] == url
    assert c.get(url).content == image.read_bytes() == b'actor-original'


def test_unfavorite_drops_grade_but_keeps_manual_fields(cards, monkeypatch):
    c, actors, aliases, _ = cards
    monkeypatch.setattr(actress, 'delete_local_photo', lambda n: None)
    assert edit(c, fields={'nickname':'Adele'}, locked=['nickname']).status_code == 200
    assert c.post(BASE+'grade', json={'name':'Ada', 'tier':'bronze'}).status_code == 200
    assert c.delete('/api/actresses/Ada').status_code == 200
    unstarred = c.get('/api/actresses/Ada').json()
    assert not unstarred['is_favorite'] and not unstarred['actress']['is_favorite']
    assert unstarred['actress']['nickname'] == 'Adele' and unstarred['actress']['grade'] == 0
    actors.save(Actress(name='Ada', nickname='Replacement'))
    profile = c.get('/api/actresses/Ada').json()['actress']
    assert profile['grade'] == 1 and profile['nickname'] == 'Adele'

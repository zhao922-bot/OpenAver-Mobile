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

def test_unstarred_detail_is_local_first_and_lookup_never_adds_a_favorite(cards, monkeypatch):
    from types import SimpleNamespace
    c, actors, aliases, _ = cards
    calls = []

    def lookup(name, **options):
        calls.append(name)
        return SimpleNamespace(data={
            'text': {'birth': '1995-06-10', 'height': '163cm', 'aliases': ['New Name'],
                     'hobby': 'Movie', 'hometown': 'Tokyo'},
            'photo_url': 'https://upload.wikimedia.org/wikipedia/commons/f/f1/Person.jpg',
            'photo_source': 'wiki', 'primary_text_source': 'wiki',
        }, source_issues={}, timed_out=False)

    monkeypatch.setattr(actress, 'get_actress_profile', lookup)
    path = '/api/actresses/Cara'
    detail = c.get(path)
    assert detail.status_code == 200 and detail.json()['lookup_needed']
    assert detail.json()['actress']['video_count'] == 1
    assert not detail.json()['actress']['is_favorite'] and not calls
    assert c.get('/api/actresses/Unknown').status_code == 404
    assert c.post('/api/actresses/Unknown/profile-lookup').status_code == 404
    assert c.post('/api/actresses/Ada/profile-lookup').json()['is_favorite']
    assert not calls

    response = c.post(path + '/profile-lookup').json()
    assert response['actress']['hometown'] == 'Tokyo'
    assert response['actress']['grade'] == 0 and not response['is_favorite']
    assert response['actress']['photo_url'].startswith('/api/proxy-image?')
    assert 'New Name' in response['actress']['aliases']
    assert aliases.resolve('New Name') == {'New Name'}  # preview aliases are display-only
    assert not c.get(path).json()['lookup_needed']
    assert c.get(path).json()['actress']['birth'] == '1995-06-10'
    assert info(c, 'Cara')['fields']['height'] == '163cm'
    assert edit(c, 'Cara', fields={'hobby': 'Painting'}, locked=['hobby']).status_code == 200
    result = c.post(path + '/profile-lookup').json()
    assert result['actress']['hobby'] == 'Painting'
    assert result['actress']['hometown'] == 'Tokyo'
    assert not actors.exists('Cara')
    assert c.get('/api/actresses').json()['total'] == 2
    wall = c.get('/api/actresses/library').json()['actresses']
    card, = [a for a in wall if a['primary_name'] == 'Cara']
    assert not card['is_favorite'] and card['photo_url'].startswith('/api/proxy-image?')
    assert set(calls) == {'Cara'}


def test_unstarred_failure_keeps_local_fields_and_does_not_invent_a_favorite(cards, monkeypatch):
    from types import SimpleNamespace
    c, actors, _, _ = cards
    assert edit(c, 'Cara', fields={'hobby': 'Paint'}).status_code == 200
    monkeypatch.setattr(actress, 'get_actress_profile', lambda name, **kwargs: SimpleNamespace(
        data=None, source_issues={'wiki': 'timeout'}, timed_out=True))
    result = c.post('/api/actresses/Cara/profile-lookup').json()
    assert not result['is_favorite'] and result['actress']['hobby'] == 'Paint'
    assert result['source_issues'] == {'wiki': 'timeout'}
    assert not actors.exists('Cara')


def test_photo_upload_and_picking_work_before_favorite_and_survive_toggle(cards, tmp_path, monkeypatch):
    import io
    from PIL import Image
    from core import actress_photo

    c, actors, _, videos = cards
    monkeypatch.setattr(actress, 'GFRIENDS_DIR', tmp_path)
    monkeypatch.setattr(actress_photo, 'GFRIENDS_DIR', tmp_path)
    monkeypatch.setattr(actress, 'get_local_photo_path', actress_photo.get_local_photo_path)
    photo = io.BytesIO()
    Image.new('RGB', (160, 200), 'navy').save(photo, 'JPEG')
    path = '/api/actresses/Cara'
    assert c.get(path + '/photo-candidates', params={'album': 'local'}).status_code == 200
    assert c.get('/api/actresses/Missing/photo-candidates', params={'album': 'local'}).status_code == 404
    response = c.post(path + '/photo/upload', files={'file': ('custom.jpg', photo.getvalue(), 'image/jpeg')})
    assert response.status_code == 200, response.text
    assert not actors.exists('Cara')
    assert c.get(path).json()['actress']['photo_source'] == 'upload'
    assert c.get('/api/actresses/photo/Cara').content == photo.getvalue()
    assert edit(c, 'Cara', fields={'hobby': 'My own text'}).status_code == 200
    monkeypatch.setattr(actress, 'get_cached_profile', lambda n: {
        'text': {'hobby':'Remote'}, 'photo_url':'https://upload.wikimedia.org/sample.jpg',
        'photo_source':'wiki'})
    monkeypatch.setattr(actress, 'download_actress_photo', lambda *a: pytest.fail('would replace portrait'))
    r = c.post('/api/actresses/favorite', json={'name': 'Cara'})
    assert r.status_code == 200, r.text
    assert actors.exists('Cara') and r.json()['actress']['photo_source'] == 'upload'
    assert r.json()['actress']['hobby'] == 'My own text'
    assert c.post(BASE + 'grade', json={'name': 'Cara', 'tier': 'silver'}).status_code == 200
    assert c.delete(path, params={'keep_profile': True}).status_code == 200
    detail = c.get(path).json()['actress']
    assert detail['grade'] == 0 and not detail['is_favorite']
    assert detail['hobby'] == 'My own text' and detail['photo_source'] == 'upload'
    assert c.get('/api/actresses/photo/Cara').content == photo.getvalue()
    assert not actors.exists('Cara')
    assert 'grade' not in actress.cards.extras('Cara')

def test_locking_unchanged_suggestions_and_renaming_keep_the_library_profile(cards):
    c, actors, _, _ = cards
    actress.cards.cache_profile('Cara', {'text': {'birth': '1996-02-01', 'hobby': 'Reading'}})
    assert edit(c, 'Cara', locked=['birth']).status_code == 200
    actress.cards.cache_profile('Cara', {'text': {'birth': '1997-05-02', 'hobby': 'New hobby'}})
    data = info(c, 'Cara')
    assert data['fields']['birth'] == '1996-02-01'
    assert data['fields']['hobby'] == 'New hobby'
    assert edit(c, 'Cara', primary='Carla').status_code == 200
    assert c.get('/api/actresses/Carla').json()['actress']['hobby'] == 'New hobby'
    assert not actress.cards.cached_profile('Cara')
    assert not actors.exists('Carla')


def test_unstarred_profile_merge_does_not_lose_or_null_out_cached_fields(cards):
    c, actors, _, _ = cards
    actress.cards.cache_profile('Cara', {'text': {'hobby': 'Reading'}})
    actress.cards.cache_profile('Dora', {'text': {'hometown': 'Town'}})
    data, compare = pair(c, 'Cara', 'Dora')
    assert compare['keep']['fields']['hobby'] == 'Reading'
    assert compare['other']['fields']['hometown'] == 'Town'
    result = c.post(BASE + 'merge', json={**data, 'revision': compare['revision']}).json()
    assert result['fields']['hometown'] == 'Town'
    actress.cards.cache_profile('Cara', {'text': {'height': '169cm'}})
    assert info(c, 'Cara')['fields']['height'] == '169cm'
    assert not actors.exists('Cara')


def test_photo_only_or_partial_results_do_not_hide_missing_text_for_a_week(cards, monkeypatch):
    c, _, _, _ = cards
    from types import SimpleNamespace
    monkeypatch.setattr(actress, 'get_actress_profile', lambda *a, **kw: SimpleNamespace(
        data={'photo_source': 'wiki', 'photo_url': 'https://upload.wikimedia.org/a.jpg'},
        timed_out=True, source_issues={'xcity':'timeout'}))
    result = c.post('/api/actresses/Cara/profile-lookup').json()
    assert result['no_text'] and not result['lookup_needed']
    stamp = actress.cards.cached_profile('Cara')['saved_at']
    monkeypatch.setattr(actress.cards.time, 'time', lambda: stamp + 3601)
    assert c.get('/api/actresses/Cara').json()['lookup_needed']


def test_library_favorite_commits_requested_tier_without_network_or_cover_io(cards, monkeypatch):
    c, actors, _, _ = cards
    def blocked(*args, **kwargs):
        pytest.fail("saving a library favorite must not wait for network or image work")
    monkeypatch.setattr(actress, 'get_actress_profile', blocked)
    monkeypatch.setattr(actress, 'download_actress_photo', blocked)
    monkeypatch.setattr(actress, '_try_local_crop_photo', blocked)
    assert edit(c, 'Cara', fields={'hobby': 'Local'}, locked=['hobby']).is_success
    r = c.post('/api/actresses/favorite', json={'name': 'Cara', 'tier': 'silver'})
    assert r.status_code == 200 and r.json()['lookup_needed']
    assert actors.get_by_name('Cara').hobby == 'Local'
    assert c.get('/api/actresses/Cara').json()['actress']['grade'] == 2
    assert c.post('/api/actresses/favorite', json={'name':'Cara', 'tier':'gold'}).status_code == 409
    assert c.get('/api/actresses/Cara').json()['actress']['grade'] == 2
    assert c.post('/api/actresses/favorite', json={'name':'Dora', 'tier':'none'}).status_code == 422
    assert not actors.exists('Dora')


def test_slow_lookup_crossing_star_keeps_grade_and_edits_and_never_stars_again(cards, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    c, actors, _, _ = cards
    started = threading.Event()
    release = threading.Event()
    def lookup(name, **kw):
        assert not started.is_set(), 'duplicate lookup'
        started.set()
        assert release.wait(4)
        return SimpleNamespace(data={'text': {'hobby':'Remote', 'height':'165cm', 'aliases':['Other']},
                                     'primary_text_source':'wiki'}, source_issues={})
    monkeypatch.setattr(actress, 'get_actress_profile', lookup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(c.post, '/api/actresses/Cara/profile-lookup')
        try:
            assert started.wait(2)
            r = c.post('/api/actresses/favorite', json={'name':'Cara', 'tier':'bronze'})
            assert r.is_success and actors.exists('Cara')
            assert edit(c, 'Cara', fields={'hobby':'Manual'}).is_success
        finally:
            release.set()
        updated = result.result().json()['actress']
    assert updated['grade'] == 3 and updated['height'] == '165cm'
    assert updated['hobby'] == 'Manual' and updated['is_favorite']
    assert not c.get('/api/actresses/Cara').json()['lookup_needed']
    assert c.delete('/api/actresses/Cara?keep_profile=true').is_success
    actress.cards.cache_profile('Cara', {'text': {'height':'166cm'}})
    assert not actors.exists('Cara')


def test_cached_grade_and_local_focal_survive_fast_star(cards, monkeypatch):
    c, actors, _, _ = cards
    actress.cards.cache_profile('Cara', {'text': {'hometown':'Osaka'}})
    actress.cards.update_library_photo('Cara', photo_source='upload', auto_focal='0.65,0.1', crop_mode='manual')
    monkeypatch.setattr(actress, 'get_actress_profile', lambda *a, **kw: pytest.fail("no scrape"))
    response = c.post('/api/actresses/favorite', json={'name':'Cara', 'tier':'bronze'}).json()
    assert response['success'] and not response['lookup_needed']
    row = actors.get_by_name('Cara')
    assert (row.hometown, row.photo_source, row.auto_focal) == ('Osaka','upload','0.65,0.1')
    assert c.get('/api/actresses/Cara').json()['actress']['grade'] == 3


def test_named_favorite_outside_library_also_accepts_tier(cards, monkeypatch):
    c, actors, _, _ = cards
    monkeypatch.setattr(actress, 'get_cached_profile', lambda _: {'text':{'hobby':'Running'}})
    r = c.post('/api/actresses/favorite', json={'name':'Outside','tier':'silver'})
    assert r.status_code == 200 and r.json()['actress']['grade'] == 2
    assert actors.get_by_name('Outside').hobby == 'Running'


def test_explicit_favorite_refresh_fills_missing_data_without_replacing_custom_profile(cards,monkeypatch):
    from types import SimpleNamespace
    c, actors, aliases, _ = cards
    assert edit(c, 'Ada', fields={'hobby':'Drawing'},locked=['hobby']).is_success
    monkeypatch.setattr(actress,'get_actress_profile',lambda *a,**kw:SimpleNamespace(
        data={'lookup_names':['別名テスト'], 'text':{'height':'168cm','hobby':'Swim','hometown':'Osaka'}}))
    r = c.post('/api/actresses/Ada/profile-lookup?refresh=true').json()
    assert r['is_favorite'] and r['actress']['hometown']=='Osaka'
    assert r['actress']['hobby']=='Drawing' and r['actress']['height']=='161cm'
    assert aliases.resolve('別名テスト')=={'別名テスト'}
    def collect(source,names):
        if '別名テスト' in names:
            return [{'source':source,'full_url':'https://example.org/matched.jpg','thumb_url':''}]
        return []
    monkeypatch.setattr(actress.photo_albums,'fetch',collect)
    assert 'matched.jpg' in c.get('/api/actresses/Ada/photo-candidates?album=official').text


def test_wall_includes_sort_values_for_library_only_actors_without_scraping(cards, monkeypatch):
    c, actors, _, _ = cards
    actress.cards.cache_profile('Cara', {'text': {
        'birth':'1998-06-12', 'height':'161cm', 'cup':'E', 'bust':90, 'waist':61, 'hip':88,
        'hobby':'not needed on the wall'
    }})
    actress.cards.update_library_photo('Cara', photo_source='upload', auto_focal='0.45,0.12', crop_mode='manual')
    assert edit(c, 'Cara', fields={'height':'159','cup':''}, locked=['height','cup']).status_code == 200
    monkeypatch.setattr(actress, 'get_actress_profile', lambda *a, **kw: pytest.fail('no online lookups'))
    monkeypatch.setattr(actress.cards, 'cached_profile', lambda *a: pytest.fail('no per-person queries'))
    monkeypatch.setattr(actress.cards, 'extras', lambda *a: pytest.fail('no per-person queries'))
    result = c.get('/api/actresses/library').json()['actresses']
    row, = [r for r in result if r['primary_name']=='Cara']
    assert row['age'] == actress._compute_age('1998-06-12')
    assert row['height']=='159cm' and not row.get('cup')
    assert (row['bust'],row['waist'],row['hip']) == (90,61,88)
    assert row['latest_added_at'] and row['grade']==0 and not actors.exists('Cara')
    assert row['auto_focal']=='0.45,0.12' and row['crop_mode']=='manual'
    assert 'hobby' not in row


def test_wall_preserves_favorite_tier_if_a_secondary_list_is_unavailable(cards):
    c, actor, _, _ = cards
    assert c.post(BASE + 'grade', json={'name':'Ada','tier':'bronze'}).status_code == 200
    result = c.get('/api/actresses/library').json()['actresses']
    row, = [r for r in result if r['primary_name']=='Ada']
    assert row['is_favorite'] and row['grade']==3
    assert row['video_count']==2 and row['latest_added_at']


def test_duplicate_review_links_exact_translations_and_variants_only_after_confirmation(cards):
    c, actors, aliases, videos = cards
    for i, name in enumerate(['示例芽衣','見本めい','范例美咲','範例みさき','範例みさき子','Ａｄａ','路人']):
        videos.upsert(Video(path=f'file:///media/DU-{i}.mp4',actresses=[name]))
    actress.cards.cache_profile('示例芽衣', {'lookup_names':['見本めい','示例芽衣'], 'text':{'height':'162cm'}})
    actress.cards.cache_profile('範例みさき',{'lookup_names':['范例美咲'],'text':{'height':'169cm'}})
    actress.cards.cache_profile('路人',{'text':{'aliases':['Bea']}})
    res=c.get(BASE+'duplicates')
    assert res.status_code == 200
    pending={frozenset((p['name'],p['other'])):p['reason'] for p in res.json()['pairs']}
    assert pending == {
        frozenset(('示例芽衣','見本めい')):'linked',
        frozenset(('范例美咲','範例みさき')):'linked',
        frozenset(('Ａｄａ','Ada')):'spelling',
        frozenset(('路人','Bea')):'alias',
    }
    assert aliases.resolve('示例芽衣')=={'示例芽衣'}
    data,preview=pair(c,'示例芽衣','見本めい')
    result=c.post(BASE+'merge',json={'name':'見本めい','other':'示例芽衣','revision':preview['revision']})
    assert result.json()['name']=='見本めい'
    assert aliases.resolve('示例芽衣') == {'示例芽衣','見本めい'}
    assert len(c.get(BASE+'duplicates').json()['pairs'])==3
    assert c.post(BASE+'undo',json={'name':'見本めい','revision':result.json()['revision']}).json()['success']
    assert len(c.get(BASE+'duplicates').json()['pairs'])==4
    assert not actors.exists('示例芽衣')


def test_lookup_alias_suggestions_cannot_merge_a_third_person_on_unrelated_edit(cards):
    c, actors, aliases, videos = cards
    actress.cards.cache_profile('Cara', {'text':{'aliases':['Dora'],'height':'161cm'}})
    assert c.post('/api/actresses/favorite',json={'name':'Cara','tier':'silver'}).json()['success']
    assert info(c,'Cara')['aliases']==[]
    assert edit(c,'Cara',fields={'height':'162'}).status_code==200
    assert aliases.resolve('Dora') == {'Dora'}
    assert len(c.get(BASE+'duplicates').json()['pairs'])==1


def test_tiered_manual_add_keeps_linked_names_visible_but_waits_for_merge_consent(cards,monkeypatch):
    c, actors, aliases, videos=cards
    monkeypatch.setattr(actress,'get_cached_profile',lambda _: {
      'text':{'height':'164cm','aliases':['Dora']},'lookup_names':['Dora']})
    r=c.post('/api/actresses/favorite',json={'name':'Online','tier':'bronze'})
    assert r.status_code==200
    assert aliases.resolve('Dora')=={'Dora'}
    assert info(c,'Online')['aliases']==[]
    detail=c.get('/api/actresses/Online').json()['actress']
    assert detail['suggested_aliases']==['Dora'] and detail['confirmed_aliases']==[]
    assert c.get(BASE+'duplicates').json()['pairs'][0]['reason']=='linked'


def test_unconfirmed_links_are_separate_from_saved_aliases(cards):
    c,_,aliases,_=cards
    aliases.add('Cara',['Sibling'])
    actress.cards.cache_profile('Cara', {'lookup_names':['Dora'],'text':{'aliases':['Sibling','Dora']}})
    row=c.get('/api/actresses/Cara').json()['actress']
    assert row['confirmed_aliases']==['Sibling']
    assert row['suggested_aliases']==['Dora']
    assert aliases.resolve('Dora')=={'Dora'}


@pytest.mark.parametrize("primary,secondary", [("Cara","Dora"), ("Ada","Cara"), ("Cara","Ada")])
def test_merge_respects_manual_portrait_and_focal_point_even_for_unstarred_cards(cards, primary, secondary):
    c, actors, _, _ = cards
    original = "Cara" if secondary == "Ada" else secondary
    assert actress.cards.update_library_photo(original, photo_source="upload",
                                               auto_focal="0.42,0.14", crop_mode="manual")
    data, preview = pair(c, primary, secondary)
    result = c.post(BASE+"merge", json={**data, "revision": preview["revision"]})
    assert result.status_code == 200
    local = actress.cards.extras(primary)
    assert local.get("photo") == original
    merged = actors.get_by_name(primary)
    actual = (merged.photo_source, merged.crop_mode, merged.auto_focal) if merged else (
        local.get("photo_source"), local.get("crop_mode"), local.get("auto_focal"))
    assert actual == ("upload","manual","0.42,0.14")
    restored = c.post(BASE+"undo", json={"name":primary,"revision":result.json()["revision"]})
    assert restored.status_code == 200
    assert actress.cards.extras(original)["auto_focal"] == "0.42,0.14"


def test_alias_only_result_remains_a_suggestion_and_does_not_suppress_future_lookup(cards):
    c, _, _, _ = cards
    api = actress.cards
    api.cache_profile("Cara", {"text":{"aliases":["Dora"]}})
    assert api.cached_profile("Cara")["no_text"]
    assert api.profile_due({**api.cached_profile("Cara"), "saved_at":api.time.time()-601})
    assert c.post('/api/actresses/favorite',json={'name':'Cara','tier':'silver'}).json()['success']
    assert api.extras("Cara")["pending_profile"]
    api.cache_profile("Cara",{"text":{"height":"165cm"}})
    assert not api.extras("Cara").get("pending_profile")
    assert info(c,"Cara")["fields"]["height"] == "165cm"

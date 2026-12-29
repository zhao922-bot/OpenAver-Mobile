"""Mobile grades keep the legacy 1 and scope updates to one logical work."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.database import VideoRepository, init_db
from core.database.video import Video
from core.path_utils import to_file_uri
from web.routers import showcase, collection


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / 'media'
    path = tmp_path / 'catalog.db'
    init_db(path)
    repo = VideoRepository(path)
    for mod in [showcase, collection]:
        monkeypatch.setattr(mod, 'get_db_path', lambda: path)
        monkeypatch.setattr(mod, 'load_config', lambda: {'gallery': {'directories': [{'path': str(root)}]}})
    app = FastAPI()
    app.include_router(showcase.router)
    app.include_router(collection.user_rating_router)
    client = TestClient(app)

    def add(file, number, old=False):
        name = to_file_uri(str(root / file))
        repo.upsert(Video(path=name, number=number, title=number, size_bytes=4096))
        if old:
            assert repo.set_user_rating(name, 1)
        return name

    def rate(name, value):
        data = {'file_path': name, 'picked': value != 'none'}
        if value != 'legacy':
            data['tier'] = value
        return client.post('/api/user-rating', json=data)

    def view(tier='', op='eq', **fields):
        data = client.get('/api/showcase/videos', params={
            'mobile_view': True, 'favorite_tier': tier, 'favorite_op': op, **fields,
        }).json()
        assert data['success']
        return data

    return add, rate, view, repo


def test_old_favorite_keeps_gold_and_exact_and_range_filters_run_before_paging(library):
    add, rate, view, repo = library
    gold = add('AA-100.mp4', 'AA-100', True)
    silver = add('AA-101.mp4', 'AA-101')
    bronze = add('AA-102.mp4', 'AA-102')
    add('AA-103.mp4', 'AA-103')
    assert rate(silver, 'silver').json()['success']
    assert rate(bronze, 'bronze').json()['success']
    assert [repo.get_by_path(p).user_rating for p in (gold, silver, bronze)] == [1, 2, 3]
    assert {v['path'] for v in view('gold')['videos']} == {gold}
    assert {v['path'] for v in view('silver', 'lte')['videos']} == {bronze, silver}
    assert {v['path'] for v in view('silver', 'gte')['videos']} == {gold, silver}
    data = view('silver', 'gte', paged=True, per_page=1)
    assert data['total'] == 2 and len(data['videos']) == 1
    assert view(favorites_only=True)['total'] == 3
    assert view('bronze', q='AA-101')['total'] == 0
    assert rate(bronze, 'legacy').json()['success']
    assert repo.get_by_path(bronze).user_rating == 1


def test_all_editions_share_best_grade_but_another_folder_is_independent(library):
    add, rate, view, repo = library
    a = add('same/ABC-123.mp4', 'ABC-123', True)
    b = add('same/ABC-123-4k.mkv', 'ABC-123')
    c = add('separate/ABC-123-4k.mkv', 'ABC-123')
    assert repo.set_user_rating(b, 3)
    work, = view('gold')['videos']
    assert [work['user_rating'], work['other_versions'][0]['user_rating']] == [1, 1]
    assert view('bronze')['total'] == 0
    assert rate(b, 'silver').json()['success']
    assert [repo.get_by_path(p).user_rating for p in (a, b, c)] == [2, 2, 0]
    assert rate(a, 'none').json()['success']
    assert view(favorites_only=True)['total'] == 0


def test_bad_grade_never_writes_a_favorite(library):
    add, rate, view, repo = library
    name = add('X-110.mp4', 'X-110')
    assert rate(name, 'platinum').status_code in (400, 422)
    assert repo.get_by_path(name).user_rating == 0


def test_repath_collision_keeps_stronger_grade(library):
    add, _, _, repo = library
    old = add('one.mp4', 'AA-123', True)
    new = add('two.mp4', 'AA-123')
    assert repo.set_user_rating(new, 3)
    repo.repath(old, new, Video(path=new, number='AA-123'))
    assert repo.get_by_path(new).user_rating == 1

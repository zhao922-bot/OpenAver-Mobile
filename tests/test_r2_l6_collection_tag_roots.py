from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.path_utils import to_file_uri
from web.routers import collection


@pytest.fixture
def tags(tmp_path, monkeypatch):
    config = {'gallery': {'directories': []}, 'search': {}}
    repo = Mock()
    repo.paths_in_managed_output.return_value = []
    records = {}
    repo.get_by_path.side_effect = records.get
    repo.upsert.side_effect = lambda video: records.update({video.path: video})
    repo.update_user_tags.return_value = True
    monkeypatch.setattr(collection, 'load_config', lambda: config)
    monkeypatch.setattr(collection, 'get_db_path', lambda: tmp_path / 'mock.db')
    monkeypatch.setattr(collection, 'VideoRepository', lambda _: repo)
    app = FastAPI()
    app.include_router(collection.user_tags_router)
    with TestClient(app) as client:
        yield client, config, repo, records


@pytest.mark.parametrize('use_favorites', [False, True], ids=['configured-library', 'explicit-favorites'])
def test_allowed_new_video_and_sidecar(tags, tmp_path, use_favorites):
    client, config, repo, _ = tags
    if use_favorites:
        config['search']['favorite_folder'] = str(tmp_path)
    else:
        config['gallery']['directories'] = [to_file_uri(str(tmp_path))]
    media = tmp_path / 'Movie %20.mp4'
    media.touch()
    sidecar = media.with_suffix('.NFO')
    sidecar.write_text('<movie/>', encoding='utf-8')
    observed = sidecar.stat().st_mtime
    uri = to_file_uri(str(media))
    response = client.post('/api/user-tags', json={'file_path': uri, 'add': ['pick', 'pick', 'old'], 'remove': ['old']})
    assert response.status_code == 200
    assert response.json()['nfo_updated'] is True
    assert '<user_tag>pick</user_tag>' in sidecar.read_text(encoding='utf-8')
    repo.update_user_tags.assert_called_once_with(uri, ['pick'], nfo_user_tags_mtime=observed)
    repo.upsert.assert_called_once()


@pytest.mark.parametrize('mode', ['unset-favorites', 'sibling', 'resolved-outside'])
def test_unapproved_video_rejected_before_database_access(tags, tmp_path, monkeypatch, mode):
    client, config, _, _ = tags
    root = tmp_path / 'media'
    outside = tmp_path / 'media-archive' / 'clip.mp4'
    requested = root / 'alias.mp4' if mode == 'resolved-outside' else outside
    config['gallery']['directories'] = [{'path': str(root)}] if mode != 'unset-favorites' else []
    config['search']['favorite_folder'] = '  '
    monkeypatch.setenv('OPENAVER_STANDALONE', '1')
    if mode == 'unset-favorites':
        monkeypatch.setattr(collection, 'resolve_favorite_folder', lambda _: pytest.fail('implicit favorites used'))
    if mode == 'resolved-outside':
        resolve = Path.resolve
        monkeypatch.setattr(Path, 'resolve', lambda self, *a, **kw: outside if self == requested else resolve(self, *a, **kw))
    monkeypatch.setattr(collection, 'get_db_path', lambda: pytest.fail('out-of-library request touched database'))
    response = client.post('/api/user-tags', json={'file_path': str(requested), 'add': ['pick']})
    assert response.status_code == 403 and response.json()['success'] is False


def test_sidecar_realpath_checked_before_new_stub(tags, tmp_path, monkeypatch):
    client, config, repo, _ = tags
    root = tmp_path / 'library'
    root.mkdir()
    config['gallery']['directories'] = [str(root)]
    media = root / 'title.mp4'
    media.touch()
    resolve = Path.resolve
    monkeypatch.setattr(Path, 'resolve', lambda self, *a, **kw: tmp_path / 'archive.nfo' if self == media.with_suffix('.nfo') else resolve(self, *a, **kw))
    monkeypatch.setattr(collection, 'get_db_path', lambda: pytest.fail('unapproved sidecar touched database'))
    assert client.post('/api/user-tags', json={'file_path': str(media)}).status_code == 403
    repo.upsert.assert_not_called()
    repo.update_user_tags.assert_not_called()


@pytest.mark.parametrize('output', ['produced', 'unproduced', 'stale'])
def test_readonly_source_nested_in_library(tags, tmp_path, output):
    client, config, repo, records = tags
    root = tmp_path / 'media'
    source = root / 'readonly'
    source.mkdir(parents=True)
    output_root = tmp_path / 'produced'
    output_dir = (output_root if output == 'produced' else tmp_path / 'old-location') / 'movie'
    output_dir.mkdir(parents=True)
    config['gallery']['directories'] = [str(root), {'path': str(source), 'readonly': True, 'output_path': str(output_root)}]
    config['scraper'] = {'external_manager': 'jellyfin'}
    media = source / 'title.mp4'
    uri = to_file_uri(str(media))
    records[uri] = SimpleNamespace(user_tags=['old'], output_dir='' if output == 'unproduced' else to_file_uri(str(output_dir)))
    for sidecar in (media.with_suffix('.nfo'), output_dir / 'movie.NFO'):
        sidecar.write_text('<movie/>', encoding='utf-8')
    observed = (output_dir / 'movie.NFO').stat().st_mtime
    response = client.post('/api/user-tags', json={'file_path': uri, 'add': ['keep']})
    assert media.with_suffix('.nfo').read_text(encoding='utf-8') == '<movie/>'
    if output == 'stale':
        assert response.status_code == 403
        repo.update_user_tags.assert_not_called()
    else:
        result = response.json()
        expected = {'nfo_user_tags_mtime': observed} if output == 'produced' else {}
        repo.update_user_tags.assert_called_once_with(uri, ['old', 'keep'], **expected)
        assert result['success'] is True
        assert result['readonly_no_output'] == (output == 'unproduced')
        assert result['nfo_updated'] == (output == 'produced')
    assert ('<user_tag>' in (output_dir / 'movie.NFO').read_text(encoding='utf-8')) == (output == 'produced')

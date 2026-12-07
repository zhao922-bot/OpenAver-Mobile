"""Full readonly publication and stale cleanup on the actual output filesystem."""

from pathlib import Path
from xml.etree import ElementTree

import pytest
from PIL import Image

from core import readonly_assets
from core.media_io import write_bytes


@pytest.fixture
def publication(tmp_path, monkeypatch):
    movie_dir = tmp_path / 'output'
    movie_dir.mkdir()
    video = tmp_path / 'ABC-123.mp4'
    video.touch()
    cover = tmp_path / 'fixture.jpg'

    def download(_url, destination):
        write_bytes(destination, cover.read_bytes())
        return True

    monkeypatch.setattr(readonly_assets, 'download_image', download)

    def publish(title, *, old_base='', manager='jellyfin', color='navy'):
        Image.new('RGB', (160, 100), color).save(cover)
        meta = {'number': 'ABC-123', 'title': title}
        config = {
            'external_manager': manager,
            'filename_format': '{title}',
            'nfo_title_format': '{title}',
        }
        return readonly_assets._write_movie_assets(
            str(movie_dir), meta, meta, str(video), config,
            cover_strategy=('download', 'fixture'), old_base=old_base,
        )

    return movie_dir, video, cover, publish


@pytest.mark.parametrize('new_base', ['MOVIE [CUT]', 'Renamed [cut]'])
@pytest.mark.parametrize('plain_cover', [False, True])
def test_full_republication_keeps_new_files_and_cleans_distinct_old_files(
    publication, new_base, plain_cover,
):
    movie_dir, video, cover, publish = publication
    old_base = 'Movie [cut]'
    old_cover = movie_dir / f'{old_base}.jpg'
    if plain_cover:
        old_cover.touch()  # Select the plain cover layout on the first run.
    old = publish(old_base)
    assert Path(old['cover_fs']).name == (
        old_cover.name if plain_cover else f'{old_base}-fanart.jpg'
    )
    old_nfo = movie_dir / f'{old_base}.nfo'
    new_nfo = movie_dir / f'{new_base}.nfo'
    aliases = new_nfo.exists() and new_nfo.samefile(old_nfo)
    old_files = [movie_dir / f'{old_base}{suffix}' for suffix in (
        '.nfo', '.strm', '-poster.jpg', '-fanart.jpg',
    )] + [Path(old['cover_fs'])]
    assert all(path.is_file() for path in old_files)
    (movie_dir / f'{old_base}.strm').write_text('old playback path', encoding='utf-8')
    extra_old_poster = movie_dir / f'{old_base}-poster.webp'
    extra_old_poster.touch()
    unrelated_poster = movie_dir / 'Movie c-poster.jpg'
    unrelated_poster.write_bytes(b'unrelated')

    new = publish(new_base, old_base=old_base, color='maroon')

    assert ElementTree.parse(new_nfo).findtext('title') == new_base
    assert new['nfo_mtime'] == new_nfo.stat().st_mtime
    assert (movie_dir / f'{new_base}.strm').read_text(encoding='utf-8') == str(video)
    new_cover = Path(new['cover_fs'])
    cover_suffix = '.jpg' if plain_cover and aliases else '-fanart.jpg'
    assert new_cover.name == new_base + cover_suffix
    assert new_cover.read_bytes() == cover.read_bytes()
    assert (movie_dir / f'{new_base}-fanart.jpg').read_bytes() == cover.read_bytes()
    with Image.open(movie_dir / f'{new_base}-poster.jpg') as poster:
        assert 0 < poster.width < poster.height == 100
        red, _, blue = poster.getpixel((0, 0))
        assert red > blue
    assert not extra_old_poster.exists()
    assert unrelated_poster.read_bytes() == b'unrelated'
    if aliases:
        assert all(path.is_file() for path in old_files)
    else:
        assert all(not path.exists() for path in old_files)


def test_cleanup_protects_the_actual_cover_when_it_uses_an_old_slot(publication):
    movie_dir, _, cover, publish = publication
    previous_cover = movie_dir / 'Movie-fanart.jpg'
    previous_cover.touch()
    publish('Movie-fanart')

    new = publish('Movie', old_base='Movie-fanart', manager='off', color='maroon')

    assert Path(new['cover_fs']) == previous_cover
    assert previous_cover.read_bytes() == cover.read_bytes()
    assert (movie_dir / 'Movie.nfo').is_file()
    assert not (movie_dir / 'Movie-fanart.nfo').exists()


@pytest.mark.parametrize('nfo_fails', [False, True])
def test_stale_cleanup_requires_a_successful_replacement(publication, monkeypatch, nfo_fails):
    movie_dir, _, _, publish = publication
    publish('Movie')
    old_outputs = {path: path.read_bytes() for path in movie_dir.iterdir()}
    if nfo_fails:
        monkeypatch.setattr(readonly_assets, 'generate_nfo', lambda **_: False)
        with pytest.raises(RuntimeError, match='NFO write failed'):
            publish('Renamed', old_base='Movie')
    else:
        monkeypatch.setattr(readonly_assets, 'download_image', lambda *_: False)
        monkeypatch.setattr(readonly_assets, '_write_strm', lambda *_, **__: False)
        publish('Renamed', old_base='Movie')
        assert (movie_dir / 'Renamed.nfo').is_file()
        assert not (movie_dir / 'Movie.nfo').exists()
        old_outputs.pop(movie_dir / 'Movie.nfo')

    assert all(path.read_bytes() == content for path, content in old_outputs.items())

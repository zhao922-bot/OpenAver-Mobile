"""Only temporary, synthetic files are moved in this suite."""
from pathlib import Path

import pytest

from core import organizer


@pytest.fixture
def arrange(tmp_path, monkeypatch):
    monkeypatch.setattr(organizer, '_acquire_cover', lambda *args, **kwargs: None)
    monkeypatch.setattr(organizer, 'generate_nfo', lambda **kwargs: False)
    config = {
        'create_folder': True, 'folder_layers': ['{num} {title}'],
        'filename_format': '{num} {title}{suffix}', 'suffix_keywords': ['-cd1', '-cd2', '-4k'],
        'external_manager': 'off',
    }

    def run(name, title='blue', number='ABC-123', **options):
        data = dict(number=number, title='original', translated_title=title)
        result = organizer.organize_file(str(tmp_path / name), data, {**config, **options})
        assert result['success'], result.get('error')
        return Path(result['new_filename'])

    return run


@pytest.mark.parametrize('a,b', [('part01', 'part02'), ('partA', 'partB'), ('R1', 'R2'), ('cd1', 'cd2')])
def test_later_part_keeps_first_translation_and_dir(tmp_path, arrange, a, b):
    x, y = (f'ABC-123-{marker}-4k.mp4' for marker in (a, b))
    (tmp_path / x).write_bytes(b'one')
    (tmp_path / y).write_bytes(b'two')
    (tmp_path / y).with_suffix('.ja.srt').write_bytes(b'sub')
    first = arrange(x)
    last = arrange(y, 'green')
    assert first.stem.lower() == 'abc-123 blue-4k-' + a.lower()
    assert last.stem.lower() == 'abc-123 blue-4k-' + b.lower()
    assert first.parent == last.parent == tmp_path / 'ABC-123 blue'
    assert (first.read_bytes(), last.read_bytes()) == (b'one', b'two')
    assert last.with_suffix('.ja.srt').read_bytes() == b'sub'


@pytest.mark.parametrize('variant', ['other number', 'replaced file', 'removed target', 'updated config', 'new file', 'version'])
def test_only_a_verified_existing_peer_can_reuse_first_title(tmp_path, arrange, variant):
    x, y = 'ABC-123-part01.mp4', 'ABC-123-part02.mp4'
    if variant == 'version':
        y = 'ABC-123-part02-4k.mp4'
    (tmp_path / x).write_bytes(b'one')
    if variant != 'new file':
        (tmp_path / y).write_bytes(b'two')
    first = arrange(x)
    if variant == 'removed target':
        first.unlink()
    if variant in ('replaced file', 'new file'):
        (tmp_path / y).write_bytes(b'different')
    number = 'ABC-124' if variant == 'other number' else 'ABC-123'
    options = {'folder_layers': ['{title}']} if variant == 'updated config' else {}
    last = arrange(y, 'green', number, **options)
    assert 'green' in last.stem and 'green' in last.parent.name
    assert last.stem.lower().endswith('-part02')


def test_weak_markers_are_preserved_without_assuming_parts(tmp_path, arrange):
    for tail in ['_1', '_2', '-A', '-B', '-C']:
        name = 'ABC-123' + tail + '.mp4'
        (tmp_path / name).write_bytes(tail.encode())
        result = arrange(name, create_folder=False, filename_format='{num} {title}')
        assert result.stem == 'ABC-123 blue' + tail
        assert result.read_bytes() == tail.encode()


def test_single_number_in_an_identifier_is_not_an_extra_marker(tmp_path, arrange):
    name = 'ABC-001.mp4'
    (tmp_path / name).write_bytes(b'ok')
    assert arrange(name, number='ABC-001').stem == 'ABC-001 blue'

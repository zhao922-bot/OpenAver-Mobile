from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest

from core.database.alias import AliasRepository
from core.database.connection import get_connection, init_db
from core.database.tag_alias import TagAliasRepository


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'groups.db'
    init_db(path)
    return path


def test_favorite_resolves_latest_alias_inside_write_transaction(db_path, monkeypatch):
    repo = AliasRepository(db_path)
    repo.add('Aki', ['A'])
    attempted_write = Event()

    def traced_connection():
        conn = get_connection(db_path)
        conn.set_trace_callback(lambda sql: attempted_write.set() if sql.startswith('BEGIN') else None)
        return conn

    monkeypatch.setattr(repo, '_get_connection', traced_connection)
    with closing(get_connection(db_path)) as writer, ThreadPoolExecutor(1) as pool:
        writer.execute('BEGIN IMMEDIATE')
        writer.execute('UPDATE actress_aliases SET aliases = ? WHERE primary_name = ?',
                       ('["A", "Akiko"]', 'Aki'))
        sync = pool.submit(repo.sync_from_favorite, 'Akiko', ['Kiko'])
        try:
            assert attempted_write.wait(3)
        finally:
            writer.commit()
        assert sync.result(timeout=5) == {'primary_name': 'Aki', 'skipped_aliases': []}
    assert repo.get_by_primary('Aki').aliases == ['A', 'Akiko', 'Kiko']
    assert repo.get_by_primary('Akiko') is None


def test_favorite_only_inserts_after_filtering_conflicts_and_self(db_path):
    repo = AliasRepository(db_path)
    repo.add('Owner', ['Taken'])
    assert repo.sync_from_favorite('New', ['New', ' ', 'Owner', 'Taken']) == {
        'primary_name': 'New', 'skipped_aliases': ['Owner', 'Taken']}
    assert repo.get_by_primary('New') is None
    repo.sync_from_favorite('New', ['New', 'Taken', 'Fresh', 'Fresh'])
    assert repo.get_by_primary('New').aliases == ['Fresh']


@pytest.mark.parametrize('repository', [AliasRepository, TagAliasRepository])
def test_manual_self_alias_rejected_without_changing_group(db_path, repository):
    repo = repository(db_path)
    with pytest.raises(ValueError):
        repo.add('A', ['Other', 'A'])
    assert repo.get_by_primary('A') is None
    assert repo.add('A', ['Other']).aliases == ['Other']
    assert repo.add_alias('A', 'A')[0] is False
    assert repo.get_by_primary('A').aliases == ['Other']

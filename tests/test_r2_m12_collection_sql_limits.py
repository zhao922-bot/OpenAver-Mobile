import sqlite3
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from web.routers import collection


@pytest.fixture
def sql_api(tmp_path, monkeypatch):
    path = tmp_path / 'media #1%.sqlite'
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('CREATE TABLE videos(title TEXT, cover BLOB, score REAL, tags TEXT)')
        conn.execute('INSERT INTO videos VALUES (?, ?, ?, ?)', ('日本語', b'\x00\xff', float('inf'), '["first"]'))
        conn.commit()
    monkeypatch.setattr(collection, 'get_db_path', lambda: path)
    app = FastAPI()
    app.include_router(collection.router)
    with TestClient(app) as client:
        yield client, path


def test_readonly_sql_preserves_json_types_and_binary_data(sql_api):
    client, _ = sql_api
    response = client.post('/api/collection/sql', json={'sql': 'SELECT title, cover, score, 2, 2.5, NULL FROM videos'})
    assert response.status_code == 200
    assert response.json() == {
        'success': True, 'columns': ['title', 'cover', 'score', '2', '2.5', 'NULL'],
        'rows': [['日本語', {'base64': 'AP8='}, None, 2, 2.5, None]], 'count': 1,
    }
    joined = client.post('/api/collection/sql', json={'sql': 'SELECT j.value FROM videos, json_each(videos.tags) j'})
    assert joined.json()['rows'] == [['first']]


def test_readonly_sql_limit_applies_to_stored_text(sql_api, monkeypatch):
    client, path = sql_api
    assert collection._SQL_VALUE_BYTES == 1024 * 1024
    monkeypatch.setattr(collection, '_SQL_VALUE_BYTES', 512)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute('UPDATE videos SET title = ?', ('a' * 513,))
        conn.commit()
    body = client.post('/api/collection/sql', json={'sql': 'SELECT title FROM videos'}).json()
    assert body == {'success': False, 'error': 'SQL 資料超過大小限制', 'rows': [], 'columns': [], 'count': 0}
    assert client.post('/api/collection/sql', json={'sql': 'SELECT 1'}).json()['rows'] == [[1]]


def test_readonly_sql_bounds_combined_rows(sql_api, monkeypatch):
    client, path = sql_api
    monkeypatch.setattr(collection, '_SQL_RESULT_BYTES', 40)
    with closing(sqlite3.connect(path)) as conn:
        conn.executemany('INSERT INTO videos(title) VALUES (?)', [('regular title',)] * 4)
        conn.commit()
    body = client.post('/api/collection/sql', json={'sql': 'SELECT title FROM videos'}).json()
    assert body['success'] is False and body['rows'] == []
    partial = client.post('/api/collection/sql', json={'sql': 'SELECT title FROM videos', 'limit': 1}).json()
    assert partial['rows'] == [['日本語']]


def test_readonly_sql_vm_deadline_interrupts_regular_aggregate(sql_api, monkeypatch):
    client, path = sql_api
    with closing(sqlite3.connect(path)) as conn:
        conn.executemany('INSERT INTO videos(title) VALUES (?)', [('film',)] * 400)
        conn.commit()
    assert collection._SQL_TIMEOUT_SECONDS == 5
    times = iter([100.0, 105.0])
    monkeypatch.setattr(collection, 'monotonic', lambda: next(times))
    interrupted = []
    original_connect = sqlite3.connect

    class ObservedConnection(sqlite3.Connection):
        def set_progress_handler(self, callback, steps):
            def observe():
                stopped = callback()
                interrupted.append(stopped)
                return stopped
            super().set_progress_handler(observe, steps)

    monkeypatch.setattr(collection.sqlite3, 'connect', lambda *a, **kw: original_connect(*a, **kw, factory=ObservedConnection))
    result = client.post('/api/collection/sql', json={'sql': 'SELECT SUM(LENGTH(title)) FROM videos'}).json()
    assert interrupted == [True]
    assert result['success'] is False and result['error'] == 'SQL 查詢逾時'


@pytest.mark.parametrize('payload,status', [({'sql': []}, 422), ({'sql': 'SELECT 1', 'limit': 501}, 422),
                                          ({'sql': 'SELECTED'}, 400), ({'sql': 'SELECT \x00'}, 400)])
def test_invalid_sql_request_is_rejected_before_database_access(sql_api, monkeypatch, payload, status):
    client, _ = sql_api
    monkeypatch.setattr(collection, 'get_db_path', lambda: pytest.fail('invalid request opened database'))
    assert client.post('/api/collection/sql', json=payload).status_code == status

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers, UploadFile

from core.database import Video, connection
from core.database.video import VideoRepository
from web.routers import database_backup


def _initialize_database(path: Path, video_path: str) -> None:
    connection._clear_db_init_cache()
    connection.init_db(path)
    VideoRepository(path).upsert(Video(path=video_path))


def _make_backup(source_db: Path, zip_path: Path) -> None:
    database_backup.write_database_backup_zip(source_db, zip_path)


def _upload(path: Path, filename: str = "backup.zip") -> UploadFile:
    return UploadFile(
        io.BytesIO(path.read_bytes()),
        filename=filename,
        headers=Headers({"content-type": "application/zip"}),
    )


def _patch_live_database(monkeypatch, path: Path) -> None:
    monkeypatch.setattr(database_backup, "get_db_path", lambda: path)
    monkeypatch.setattr(connection, "get_db_path", lambda: path)
    monkeypatch.setattr(database_backup, "is_generate_in_progress", lambda: False)


def test_database_import_replaces_live_database_and_keeps_backup(
    tmp_path,
    monkeypatch,
):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)

    result = database_backup.import_database(_upload(backup_zip))

    assert result["ok"] is True
    assert result["backup"].startswith("openaver.db.bak-")
    assert (tmp_path / result["backup"]).exists()
    repo = VideoRepository(live_db)
    assert repo.get_by_path("file:///library/source.mp4") is not None
    assert repo.get_by_path("file:///library/live.mp4") is None


def test_database_import_rejects_hash_mismatch_without_touching_live_db(
    tmp_path,
    monkeypatch,
):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    valid_zip = tmp_path / "valid.zip"
    tampered_zip = tmp_path / "tampered.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, valid_zip)

    with zipfile.ZipFile(valid_zip) as source, zipfile.ZipFile(
        tampered_zip,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as target:
        for name in source.namelist():
            payload = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(payload)
                manifest["database_sha256"] = "0" * 64
                payload = json.dumps(manifest).encode("utf-8")
            target.writestr(name, payload)

    _patch_live_database(monkeypatch, live_db)
    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(tampered_zip))

    assert error.value.status_code == 422
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None


def test_database_import_rejects_non_zip(tmp_path, monkeypatch):
    live_db = tmp_path / "openaver.db"
    upload_path = tmp_path / "not-a-zip.zip"
    upload_path.write_bytes(b"not a zip archive")
    _initialize_database(live_db, "file:///library/live.mp4")
    _patch_live_database(monkeypatch, live_db)

    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(upload_path))

    assert error.value.status_code == 422
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None


def test_database_import_rejects_path_traversal(tmp_path, monkeypatch):
    live_db = tmp_path / "openaver.db"
    upload_path = tmp_path / "traversal.zip"
    _initialize_database(live_db, "file:///library/live.mp4")
    with zipfile.ZipFile(upload_path, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("../../evil.db", b"not sqlite")
    _patch_live_database(monkeypatch, live_db)

    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(upload_path))

    assert error.value.status_code == 422
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None


def test_database_import_rejects_active_task(tmp_path, monkeypatch):
    live_db = tmp_path / "openaver.db"
    upload_path = tmp_path / "empty.zip"
    upload_path.write_bytes(b"")
    _patch_live_database(monkeypatch, live_db)
    monkeypatch.setattr(database_backup, "is_generate_in_progress", lambda: True)

    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(upload_path))

    assert error.value.status_code == 409


def test_database_import_rolls_back_when_init_fails(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)

    real_init_db = database_backup.init_db
    calls = {"count": 0}

    def flaky_init_db(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("simulated init failure")
        return real_init_db(*args, **kwargs)

    monkeypatch.setattr(database_backup, "init_db", flaky_init_db)

    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(backup_zip))

    assert error.value.status_code == 500
    assert calls["count"] == 2
    repo = VideoRepository(live_db)
    assert repo.get_by_path("file:///library/live.mp4") is not None
    assert repo.get_by_path("file:///library/source.mp4") is None


def test_database_import_prunes_old_backups(tmp_path, monkeypatch):
    live_db = tmp_path / "openaver.db"
    _initialize_database(live_db, "file:///library/live.mp4")
    for index in range(4):
        (
            tmp_path / f"openaver.db.bak-2026010{index}-000000-{index}"
        ).write_bytes(b"old")

    source_db = tmp_path / "source.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)

    database_backup.import_database(_upload(backup_zip))

    assert len(list(tmp_path.glob("openaver.db.bak-*"))) == 3


def test_database_import_creates_missing_live_database(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)

    result = database_backup.import_database(_upload(backup_zip))

    assert result["ok"] is True
    assert result["backup"] is None
    assert VideoRepository(live_db).get_by_path("file:///library/source.mp4") is not None


def test_database_import_rejects_when_disk_is_full(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)
    monkeypatch.setattr(
        database_backup.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=1, used=1, free=1024),
    )

    with pytest.raises(HTTPException) as error:
        database_backup.import_database(_upload(backup_zip))

    assert error.value.status_code == 507
    assert "1 MB" in error.value.detail
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None
    assert VideoRepository(live_db).get_by_path("file:///library/source.mp4") is None


def test_export_and_restore_compressible_database_larger_than_upload_limit(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "large-compressible.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _patch_live_database(monkeypatch, live_db)
    limit = 64 * 1024
    monkeypatch.setattr(database_backup, "_BACKUP_MAX_BYTES", limit)

    _make_backup(source_db, backup_zip)

    assert backup_zip.stat().st_size < limit
    with zipfile.ZipFile(backup_zip) as archive:
        assert sum(member.file_size for member in archive.infolist()) > limit
    assert database_backup.import_database(_upload(backup_zip))["ok"] is True
    assert VideoRepository(live_db).get_by_path("file:///library/source.mp4") is not None

@pytest.mark.parametrize(
    ("size_limit", "detail_fragment"),
    [("_BACKUP_MAX_UNPACKED_BYTES", "unpacked"), ("_BACKUP_MAX_BYTES", "ZIP")],
)
def test_export_refuses_to_deliver_oversize_zip(tmp_path, monkeypatch, size_limit, detail_fragment):
    live_db = tmp_path / "openaver.db"
    _initialize_database(live_db, "file:///library/live.mp4")
    _patch_live_database(monkeypatch, live_db)
    monkeypatch.setattr(database_backup, "get_config_locale", lambda: "en")
    monkeypatch.setattr(database_backup, size_limit, 1024)
    monkeypatch.setattr(database_backup.tempfile, "tempdir", str(tmp_path))

    with pytest.raises(HTTPException) as error:
        database_backup.export_database()

    assert error.value.status_code == 413
    assert detail_fragment in error.value.detail
    assert not list(tmp_path.glob("openaver-db-export-*"))


def test_restore_space_check_only_reserves_extraction_before_snapshot(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    source = connection.get_connection(source_db)
    try:
        source.execute("CREATE TABLE fixture (payload BLOB)")
        source.execute("INSERT INTO fixture VALUES (zeroblob(1048576))")
        source.commit()
    finally:
        source.close()
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)
    with zipfile.ZipFile(backup_zip) as archive:
        unpacked = sum(member.file_size for member in archive.infolist())
    live_size = live_db.stat().st_size
    free_after_extracting = live_size + 4096
    assert free_after_extracting < unpacked
    monkeypatch.setattr(
        database_backup.shutil, "disk_usage", lambda _: SimpleNamespace(free=unpacked + free_after_extracting)
    )

    restored = database_backup.import_database(_upload(backup_zip))

    assert restored["ok"]
    assert (tmp_path / restored["backup"]).exists()


def test_restore_cleans_partial_rollback_snapshot_on_sqlite_full(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)
    monkeypatch.setattr(database_backup, "get_config_locale", lambda: "en")

    def partial_snapshot(_source, destination):
        destination.write_bytes(b"partial snapshot")
        error = sqlite3.OperationalError("database or disk is full")
        error.sqlite_errorcode = sqlite3.SQLITE_FULL
        raise error

    with monkeypatch.context() as storage_full:
        storage_full.setattr(database_backup, "create_database_snapshot", partial_snapshot)
        with pytest.raises(HTTPException) as error:
            database_backup.import_database(_upload(backup_zip))

    assert error.value.status_code == 507
    assert "back up the current database" in error.value.detail
    assert not list(tmp_path.glob("openaver.db.bak-*"))
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None
    assert database_backup.import_database(_upload(backup_zip))["ok"] is True


def test_restore_can_retry_after_temp_directory_creation_fails(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    live_db = tmp_path / "openaver.db"
    backup_zip = tmp_path / "backup.zip"
    _initialize_database(source_db, "file:///library/source.mp4")
    _initialize_database(live_db, "file:///library/live.mp4")
    _make_backup(source_db, backup_zip)
    _patch_live_database(monkeypatch, live_db)
    upload = _upload(backup_zip)

    def fail_directory_creation(*args, **kwargs):
        raise OSError("temporary storage unavailable")

    with monkeypatch.context() as temporary_error:
        temporary_error.setattr(database_backup.tempfile, "mkdtemp", fail_directory_creation)
        with pytest.raises(HTTPException) as error:
            database_backup.import_database(upload)

    assert error.value.status_code == 500
    assert upload.file.closed
    assert VideoRepository(live_db).get_by_path("file:///library/live.mp4") is not None
    assert database_backup.import_database(_upload(backup_zip))["ok"] is True
    assert VideoRepository(live_db).get_by_path("file:///library/source.mp4") is not None


@pytest.mark.parametrize("state", ["queued", "running", "pausing", "removing", "indexing"])
def test_restore_refuses_inflight_download_or_pending_ack(tmp_path, monkeypatch, state):
    from core import mobile_download as dl

    source, db, archive = tmp_path / "source.db", tmp_path / "live.db", tmp_path / "backup.zip"
    _initialize_database(source, "file:///previous.mp4")
    _initialize_database(db, "file:///download.mp4")
    _make_backup(source, archive)
    _patch_live_database(monkeypatch, db)
    queue = dl.DownloadQueue(tmp_path)
    queue.items["test"] = dict(state=state, received=42, mux_progress=99)
    monkeypatch.setattr(dl, "_instance", queue)
    with pytest.raises(HTTPException) as blocked:
        database_backup.import_database(_upload(archive))
    assert blocked.value.status_code == 409
    assert VideoRepository(db).get_by_path("file:///download.mp4") is not None


def test_restore_closes_the_last_admission_window_and_rechecks_done_paths(tmp_path, monkeypatch):
    from core import mobile_download as dl

    source, db, archive = tmp_path / "source.db", tmp_path / "live.db", tmp_path / "backup.zip"
    _initialize_database(source, "file:///previous.mp4")
    _initialize_database(db, "file:///download.mp4")
    _make_backup(source, archive)
    _patch_live_database(monkeypatch, db)
    queue = dl.DownloadQueue(tmp_path)
    queue.items["old"] = dict(id="old", state="done", path="file:///download.mp4", total=52, url="")
    queue.items["paused"] = dict(state="paused", url="https://example.invalid/video")
    monkeypatch.setattr(dl, "_instance", queue)
    monkeypatch.setattr(queue, "_schedule", lambda: None)
    restore = database_backup._restore_snapshot

    def delayed(*args):
        with pytest.raises(dl.DownloadError, match="busy"):
            queue.command("resume", {"id": "paused"})
        return restore(*args)

    monkeypatch.setattr(database_backup, "_restore_snapshot", delayed)
    assert database_backup.import_database(_upload(archive))["ok"]
    assert queue.items["old"]["state"] == "unindexed"
    assert queue.items["paused"]["state"] == "paused"
    assert VideoRepository(db).get_by_path("file:///previous.mp4") is not None


def test_restore_reconciles_a_persisted_queue_before_download_page_was_opened(tmp_path, monkeypatch):
    from core import mobile_download as dl

    source, db, archive = tmp_path / "source.db", tmp_path / "live.db", tmp_path / "backup.zip"
    _initialize_database(source, "file:///previous.mp4")
    _initialize_database(db, "file:///download.mp4")
    VideoRepository(source).upsert(Video(path="file:///same.mp4", size_bytes=52, mtime=100))
    _make_backup(source, archive)
    _patch_live_database(monkeypatch, db)
    private = tmp_path / "queue"
    private.mkdir()
    queue = dl.DownloadQueue(private)
    for key, name, stamp in [("a", "download", 200), ("b", "same", 200), ("c", "same", 100)]:
        queue.items[key * 32] = dict(
            id=key * 32, state="done", path=f"file:///{name}.mp4", total=52, url="",
            indexed_mtime=stamp, received=52, ext=".mp4", name=name, root=str(tmp_path),
        )
    queue._save()
    monkeypatch.setattr(dl, "_instance", None)
    monkeypatch.setenv("OPENAVER_DOWNLOAD_DIR", str(private))
    monkeypatch.setenv("OPENAVER_MOBILE", "1")
    assert database_backup.import_database(_upload(archive))["ok"]
    rows = dl.DownloadQueue(private).items
    assert rows["a" * 32]["state"] == rows["b" * 32]["state"] == "unindexed"
    assert rows["a" * 32]["url"] == rows["b" * 32]["url"] == ""
    assert rows["c" * 32]["state"] == "done"
    assert dl._instance is None

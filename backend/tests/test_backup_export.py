"""Backup export fails closed using only disposable SQLite and synthetic keys."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import settings as route
from app.deps import get_current_user
from app.middleware.error_handler import register_exception_handlers


@pytest.fixture
def export_api(tmp_path, monkeypatch):
    database = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE evidence (message TEXT NOT NULL)")
        db.execute("INSERT INTO evidence VALUES ('synthetic-original')")
        db.commit()
    key = tmp_path / "synthetic.key"
    key.write_bytes(b"synthetic-test-key-never-production")
    temporary_root = tmp_path / "export-temporary"
    temporary_root.mkdir()
    directories = []

    def temporary_directory(*args, **kwargs):
        temporary = tempfile.TemporaryDirectory(*args, dir=temporary_root, **kwargs)
        directories.append(Path(temporary.name))
        return temporary

    monkeypatch.setattr(route, "get_settings", lambda: SimpleNamespace(
        database_url=f"sqlite:///{database.as_posix()}", encryption_key_path=key,
    ))
    monkeypatch.setattr(route, "tempfile", SimpleNamespace(TemporaryDirectory=temporary_directory))
    app = FastAPI()
    app.include_router(route.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: object()
    register_exception_handlers(app)
    with TestClient(app) as client:
        yield SimpleNamespace(
            client=client, database=database, key=key,
            temporary_root=temporary_root, directories=directories,
        )
    assert list(temporary_root.iterdir()) == []
    assert all(not path.exists() for path in directories)


def _assert_error_without_archive(response, *, status, stage):
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert "content-disposition" not in response.headers
    assert response.json()["error"]["details"]["stage"] == stage
    assert "未生成" in response.json()["error"]["message"]


@pytest.mark.parametrize("key_exists", [False, True])
def test_default_export_never_includes_key_and_cleans_snapshot(export_api, key_exists):
    if not key_exists:
        export_api.key.unlink()
    response = export_api.client.post("/api/v1/settings/backup/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {"db.sqlite3", "meta.json"}
        assert json.loads(archive.read("meta.json"))["includes_key"] is False
        assert archive.read("db.sqlite3").startswith(b"SQLite format 3\x00")
    assert len(export_api.directories) == 1
    assert list(export_api.temporary_root.iterdir()) == []


def test_explicit_key_export_metadata_matches_actual_archive(export_api):
    response = export_api.client.post("/api/v1/settings/backup/export?include_key=true")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == {"db.sqlite3", "meta.json", "encryption.key"}
        assert json.loads(archive.read("meta.json"))["includes_key"] is True
        assert archive.read("encryption.key") == b"synthetic-test-key-never-production"
    assert list(export_api.temporary_root.iterdir()) == []


@pytest.mark.parametrize("key_state", ["missing", "directory"])
def test_explicit_missing_or_nonfile_key_fails_before_snapshot(export_api, monkeypatch, key_state):
    export_api.key.unlink()
    if key_state == "directory":
        export_api.key.mkdir()
    monkeypatch.setattr(route, "_sqlite_online_backup", lambda *_: pytest.fail("no snapshot for unavailable key"))
    response = export_api.client.post("/api/v1/settings/backup/export?include_key=true")
    _assert_error_without_archive(response, status=422, stage="key")
    assert export_api.directories == []


def test_snapshot_failure_never_falls_back_to_raw_database_and_removes_partial_files(export_api, monkeypatch):
    def fail_snapshot(_source, destination):
        destination.write_bytes(b"incomplete-snapshot")
        destination.with_name("db.sqlite3-journal").write_bytes(b"incomplete-journal")
        raise sqlite3.OperationalError("synthetic snapshot failure")

    original_read = Path.read_bytes

    def reject_raw_source_read(path):
        if path == export_api.database:
            pytest.fail("raw database fallback would ignore committed WAL transactions")
        return original_read(path)

    monkeypatch.setattr(route, "_sqlite_online_backup", fail_snapshot)
    monkeypatch.setattr(Path, "read_bytes", reject_raw_source_read)
    response = export_api.client.post("/api/v1/settings/backup/export")
    _assert_error_without_archive(response, status=500, stage="snapshot")
    assert len(export_api.directories) == 1
    assert list(export_api.temporary_root.iterdir()) == []


@pytest.mark.parametrize("failure_member", ["db.sqlite3", "encryption.key", "meta.json", "finalize"])
def test_archive_write_failure_returns_no_zip_and_cleans_snapshot(export_api, monkeypatch, failure_member):
    class FailingZip(ZipFile):
        def __exit__(self, *args):
            result = super().__exit__(*args)
            if failure_member == "finalize":
                raise OSError("synthetic archive finalization failure")
            return result

        def write(self, filename, arcname=None, *args, **kwargs):
            if arcname == failure_member:
                raise OSError("synthetic archive write failure")
            return super().write(filename, arcname, *args, **kwargs)

        def writestr(self, name, data, *args, **kwargs):
            if name == failure_member:
                raise OSError("synthetic archive write failure")
            return super().writestr(name, data, *args, **kwargs)

    monkeypatch.setattr(route, "ZipFile", FailingZip)
    response = export_api.client.post("/api/v1/settings/backup/export?include_key=true")
    _assert_error_without_archive(response, status=500, stage="archive")
    assert len(export_api.directories) == 1
    assert list(export_api.temporary_root.iterdir()) == []


def test_key_disappearing_after_precheck_fails_entire_export(export_api, monkeypatch):
    original_backup = route._sqlite_online_backup

    def snapshot_then_remove_key(source, destination):
        original_backup(source, destination)
        export_api.key.unlink()

    monkeypatch.setattr(route, "_sqlite_online_backup", snapshot_then_remove_key)
    response = export_api.client.post("/api/v1/settings/backup/export?include_key=true")
    _assert_error_without_archive(response, status=500, stage="archive")
    assert list(export_api.temporary_root.iterdir()) == []


def test_online_snapshot_includes_committed_transactions_still_in_wal(export_api, tmp_path):
    source = sqlite3.connect(export_api.database)
    try:
        assert source.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        source.execute("PRAGMA wal_autocheckpoint=0")
        source.execute("INSERT INTO evidence VALUES ('committed-only-in-wal')")
        source.commit()
        assert Path(f"{export_api.database}-wal").stat().st_size > 0
        response = export_api.client.post("/api/v1/settings/backup/export")
        assert response.status_code == 200
        restored = tmp_path / "restore-verification.sqlite3"
        with ZipFile(io.BytesIO(response.content)) as archive:
            restored.write_bytes(archive.read("db.sqlite3"))
        with closing(sqlite3.connect(restored)) as restored_db:
            assert restored_db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert restored_db.execute("SELECT message FROM evidence ORDER BY rowid").fetchall() == [
                ("synthetic-original",), ("committed-only-in-wal",),
            ]
    finally:
        source.close()
    assert list(export_api.temporary_root.iterdir()) == []

import io
import json
import sqlite3
from contextlib import closing
from zipfile import ZipFile, ZIP_DEFLATED

import pytest
from cryptography.fernet import Fernet

from app.core.exceptions import PayloadTooLarge, ValidationError
from app.services import backup_import_service as service


def archive(tmp_path, *, key=None, declared_key=False, invalid_db=False):
    source = tmp_path / "fixture.sqlite3"
    if not source.exists():
        with closing(sqlite3.connect(source)) as db:
            for name in ("users", "scripts", "instances", "runs", "settings"):
                db.execute(f"CREATE TABLE {name} (id INTEGER PRIMARY KEY)")
            db.commit()
    out = io.BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("db.sqlite3", b"not-a-database" if invalid_db else source.read_bytes())
        z.writestr("meta.json", json.dumps({"version": "0.1.0", "schema_version": 1,
            "exported_at": "2026-09-22T00:00:00Z", "includes_key": declared_key}))
        if key is not None:
            z.writestr("encryption.key", key)
    out.seek(0)
    return out


def test_valid_import_is_unique_staging_and_never_changes_live_files(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    live = data / "db.sqlite3"
    live.write_bytes(b"synthetic-live-untouched")
    key = Fernet.generate_key()
    _, first = service.stage_backup(archive(tmp_path, key=key, declared_key=True), data)
    _, second = service.stage_backup(archive(tmp_path), data)
    assert first != second
    assert (first / "encryption.key").read_bytes() == key
    assert not (second / "encryption.key").exists()
    assert live.read_bytes() == b"synthetic-live-untouched"


@pytest.mark.parametrize("kind", ["invalid_db", "missing_key", "unexpected_key", "bad_key"])
def test_invalid_backup_cleans_only_its_staging(tmp_path, kind):
    args = {"invalid_db": {"invalid_db": True}, "missing_key": {"declared_key": True},
            "unexpected_key": {"key": Fernet.generate_key()},
            "bad_key": {"key": b"bad", "declared_key": True}}[kind]
    with pytest.raises(ValidationError):
        service.stage_backup(archive(tmp_path, **args), tmp_path / "data")
    assert list((tmp_path / "data" / "backups").iterdir()) == []
    assert (tmp_path / "fixture.sqlite3").exists()


def test_expanded_limit_checked_before_extraction(tmp_path, monkeypatch):
    monkeypatch.setitem(service._LIMITS, "db.sqlite3", 1024)
    with pytest.raises(PayloadTooLarge):
        service.stage_backup(archive(tmp_path), tmp_path / "data")
    assert list((tmp_path / "data" / "backups").iterdir()) == []


def test_unknown_and_duplicate_zip_entries_rejected(tmp_path):
    for name in ("../escape", "meta.json"):
        source = archive(tmp_path)
        with pytest.warns(UserWarning) if name == "meta.json" else _no_warning():
            with ZipFile(source, "a") as z:
                z.writestr(name, "synthetic")
        with pytest.raises(ValidationError):
            service.stage_backup(source, tmp_path / "data")


from contextlib import nullcontext as _no_warning

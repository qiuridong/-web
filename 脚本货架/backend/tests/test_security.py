"""Public shelf security regressions; synthetic accounts/files and temporary DB."""
import io
from datetime import datetime, timedelta, timezone
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db.base import Base
from app.db.models.user import User
from app.db.session import _build_engine, get_db
from app.main import create_app
from app.services import script_store


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    engine = _build_engine(f"sqlite:///{(tmp_path / 'hub.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app = create_app()
    def database():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = database
    settings = get_settings().model_copy(update={"scripts_dir": tmp_path / "scripts"})
    monkeypatch.setattr(script_store, "get_settings", lambda: settings)
    client = TestClient(app)
    public = TestClient(app)
    account = {"username": "fixture-admin", "password": "Synthetic-Only-123!"}
    assert client.post("/api/auth/setup", json=account).status_code == 200
    yield client, public, factory, tmp_path, account
    client.close()
    public.close()
    engine.dispose()


def upload(client, **extra):
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("manifest.yaml", "slug: fixture\nname: Fixture\nversion: 1.0.0\n")
        z.writestr("main.py", "# synthetic, never executed\n")
        for name, value in extra.items():
            z.writestr(name, value)
    return client.post("/api/scripts/upload", files={"file": ("fixture.zip", data.getvalue(), "application/zip")})


def test_failed_logins_persist_and_lockout_expires_in_utc(isolated):
    client, _, factory, _, account = isolated
    for count in range(1, 6):
        response = client.post("/api/auth/login", json={**account, "password": "wrong-password"})
        assert response.status_code == 401
        with factory() as db:
            assert db.scalar(select(User)).failed_login_count == count
    assert client.post("/api/auth/login", json=account).status_code == 401
    with factory() as db:
        db.scalar(select(User)).locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.post("/api/auth/login", json=account).status_code == 200


def test_password_change_revokes_other_sessions_but_keeps_current(isolated):
    client, other, _, _, account = isolated
    assert other.post("/api/auth/login", json=account).status_code == 200
    assert client.post("/api/auth/change-password", json={"old_password": account["password"],
        "new_password": "Synthetic-Replaced-123!"}).status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("name", [".env", "helpers/.env", "private.pem", "cookies.json", "data/config.json"])
def test_upload_rejects_private_artifacts(isolated, name):
    client, *_ = isolated
    assert upload(client, **{name: "SYNTHETIC_ONLY"}).status_code == 403


def test_legacy_private_files_not_publicly_readable_listed_or_bundled(isolated):
    client, public, _, root, _ = isolated
    assert upload(client).status_code == 200
    folder = root / "scripts" / "fixture"
    (folder / ".env").write_text("SYNTHETIC_ONLY", encoding="utf-8")
    assert public.get("/api/scripts/fixture/files/.env").status_code == 403
    assert ".env" not in [x["path"] for x in public.get("/api/scripts/fixture/files").json()["files"]]
    with ZipFile(io.BytesIO(public.get("/api/scripts/fixture/bundle.zip").content)) as z:
        assert ".env" not in z.namelist()


def test_svg_is_static_and_has_sandbox_csp(isolated):
    client, public, *_ = isolated
    svg = '<svg xmlns="http://www.w3.org/2000/svg" onload="window.__fixture=true"><script>fixture</script><foreignObject/><path d="M0 0h1"/></svg>'
    assert upload(client, **{"icon.svg": svg}).status_code == 200
    response = public.get("/api/scripts/fixture/icon")
    assert response.status_code == 200
    assert "script" not in response.text and "onload" not in response.text and "foreignObject" not in response.text
    assert "path" in response.text
    assert "sandbox" in response.headers["content-security-policy"]
    assert "<script" not in public.get("/api/scripts/fixture").json()["icon_svg"]


def test_invalid_manifest_edit_leaves_original_bytes(isolated):
    client, _, _, root, _ = isolated
    assert upload(client).status_code == 200
    manifest = root / "scripts" / "fixture" / "manifest.yaml"
    original = manifest.read_bytes()
    response = client.put("/api/scripts/fixture/files/manifest.yaml", json={
        "content": original.decode().replace("slug: fixture", "slug: different")})
    assert response.status_code == 422
    assert manifest.read_bytes() == original


def test_failed_metadata_refresh_rolls_back_file(isolated, monkeypatch):
    client, _, _, root, _ = isolated
    assert upload(client).status_code == 200
    main = root / "scripts" / "fixture" / "main.py"
    previous = main.read_bytes()
    from app.core.exceptions import ValidationError
    def fail(*args):
        raise ValidationError("synthetic metadata failure")
    monkeypatch.setattr(script_store, "refresh_metadata", fail)
    assert client.put("/api/scripts/fixture/files/main.py", json={"content": "# replacement"}).status_code == 422
    assert main.read_bytes() == previous


def test_hub_upload_rejects_urlencoded(isolated):
    client, *_ = isolated
    assert client.post("/api/scripts/upload", content="x=1", headers={
        "Content-Type": "application/x-www-form-urlencoded"}).status_code == 415

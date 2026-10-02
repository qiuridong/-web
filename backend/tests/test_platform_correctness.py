"""Platform integration checks use synthetic scripts and isolated SQLite only."""
from __future__ import annotations

import asyncio
import sys
import time
from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.models.run import Run
from app.db.models.script import Script
from app.db.models.user import User
from app.services import settings_service


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    from app import main
    from app.scheduler import engine as scheduling, executor
    for module in (main, scheduling, executor):
        monkeypatch.setattr(module, "SessionLocal", factory)
    yield factory
    engine.dispose()


@pytest.fixture
def api(factory):
    from app.main import create_app
    from app.deps import get_db_session
    app = create_app()
    def get_test_db():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db_session] = get_test_db
    # No production lifespan; lifecycle is tested separately with stubs.
    with _client_without_lifespan(app) as client:
        yield app, client


@contextmanager
def _client_without_lifespan(app):
    client = TestClient(app, base_url="http://test")
    try:
        yield client
    finally:
        client.close()


HEADERS = {"X-Requested-With": "fetch"}
ACCOUNT = {"username": "fixture-admin", "password": "SyntheticPassword123!"}


def setup(client):
    response = client.post("/api/v1/auth/setup", json=ACCOUNT, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response


def test_failed_logins_persist_and_lock_then_unlock_after_utc_window(api, factory):
    _, client = api
    setup(client)
    for attempt in range(1, 6):
        response = client.post("/api/v1/auth/login", json={**ACCOUNT, "password": "wrong-password"}, headers=HEADERS)
        assert response.status_code == 401
        with factory() as db:
            user = db.scalar(select(User))
            assert user.failed_login_count == attempt
            assert (user.locked_until is not None) == (attempt == 5)
    assert client.post("/api/v1/auth/login", json=ACCOUNT, headers=HEADERS).status_code == 401
    with factory() as db:
        db.scalar(select(User)).locked_until = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert client.post("/api/v1/auth/login", json=ACCOUNT, headers=HEADERS).status_code == 200
    with factory() as db:
        assert db.scalar(select(User)).failed_login_count == 0


def test_session_duration_and_lock_policy_read_saved_settings(api, factory):
    _, client = api
    setup(client)
    with factory() as db:
        for key, value in [("session_ttl_hours", 2), ("lockout_threshold", 2), ("lockout_minutes", 3)]:
            settings_service.set_value(db, key=key, value=value)
        db.commit()
    response = client.post("/api/v1/auth/login", json=ACCOUNT, headers=HEADERS)
    assert "Max-Age=7200" in response.headers["set-cookie"]
    for _ in range(2):
        response = client.post("/api/v1/auth/login", json={**ACCOUNT, "password": "wrong-password"}, headers=HEADERS)
    assert response.json()["error"]["details"]["retry_after_sec"] == 180


def test_settings_do_not_cache_uncommitted_or_cross_database_values(factory):
    with factory() as db:
        settings_service.set_value(db, key="concurrent_runs_max", value=2)
        assert settings_service.get(db, "concurrent_runs_max") == 2
        db.rollback()
    with factory() as db:
        assert settings_service.get(db, "concurrent_runs_max") == 4
        from app.core.exceptions import ValidationError
        with pytest.raises(ValidationError):
            settings_service.set_value(db, key="timezone", value="invalid/audit-zone")


def test_readiness_requires_database_and_scheduler_but_liveness_does_not(api):
    app, client = api
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503
    app.state.scheduler = SimpleNamespace(started=True)
    assert client.get("/ready").json() == {"status": "ready", "checks": {"database": True, "scheduler": True}}
    app.state.scheduler.started = False
    assert client.get("/ready").status_code == 503


@pytest.mark.asyncio
async def test_limiter_resize_never_starts_extra_work_until_active_jobs_drain():
    from app.scheduler.concurrency import ConcurrencyLimiter
    limiter = ConcurrencyLimiter(2)
    async with limiter.slot():
        async with limiter.slot():
            await limiter.resize(1)
            entered = asyncio.Event()
            async def waiting():
                async with limiter.slot():
                    entered.set()
            task = asyncio.create_task(waiting())
            await asyncio.sleep(0)
            assert not entered.is_set()
        await asyncio.sleep(0)
        assert not entered.is_set()
    await asyncio.wait_for(task, 1)
    assert entered.is_set() and limiter.active == 0


@pytest.mark.asyncio
async def test_live_scheduler_settings_apply_without_running_scripts(factory):
    from app.scheduler.engine import SchedulerService
    from app.scheduler.concurrency import get_limiter
    with factory() as db:
        for key, value in [("timezone", "UTC"), ("concurrent_runs_max", 2), ("script_scan_interval_sec", 0)]:
            settings_service.set_value(db, key=key, value=value)
        db.commit()
    scheduler = SchedulerService()
    await scheduler.start()
    try:
        assert str(scheduler.tz) == "UTC"
        assert get_limiter().max_concurrent == 2
        assert scheduler.scheduler.get_job("tasks:scan_scripts") is None
        with factory() as db:
            settings_service.set_value(db, key="script_scan_interval_sec", value=90)
            db.commit()
        await scheduler.apply_settings("script_scan_interval_sec")
        assert scheduler.scheduler.get_job("tasks:scan_scripts").trigger.interval.total_seconds() == 90
    finally:
        await scheduler.shutdown(wait=False)


def add_world(db, tmp_path):
    db.add_all([Node(id=1, slug="local", is_local=True), Node(id=2, slug="original"), Node(id=3, slug="new")])
    script = Script(slug="fixture", name="Fixture", version="1.0.0", manifest_path=str(tmp_path / "manifest.yaml"), manifest_hash="fixture")
    db.add(script)
    db.flush()
    instance = Instance(script_id=script.id, name="Fixture", node_id=3)
    db.add(instance)
    db.flush()
    return instance


def test_node_filters_use_execution_host_not_current_instance_assignment(factory, tmp_path):
    from app.services import instance_service, run_service
    with factory() as db:
        instance = add_world(db, tmp_path)
        for host in ("node:original", "node:new", "local-host"):
            db.add(Run(instance_id=instance.id, script_slug="fixture", status="success", trigger_type="manual", host=host, started_at=datetime.now(UTC)))
        db.commit()
        assert instance_service.list_instances(db, node_id=2)[1] == 0
        assert instance_service.list_instances(db, node_id=3)[1] == 1
        assert run_service.list_runs(db, node_id=2)[0][0].host == "node:original"
        assert run_service.list_runs(db, node_id=1)[0][0].host == "local-host"


def failed_parent(db, instance_id, *, planned=True):
    parent = Run(instance_id=instance_id, script_slug="fixture", status="failure", trigger_type="manual",
                 started_at=datetime.now(UTC) - timedelta(minutes=3), finished_at=datetime.now(UTC) - timedelta(minutes=2),
                 retry_at=datetime.now(UTC) + timedelta(minutes=1) if planned else None,
                 retry_attempt=2 if planned else None)
    db.add(parent)
    db.commit()
    return parent


def test_restart_only_restores_explicit_intent_and_never_replays_child_or_new_root(factory, tmp_path):
    from app.scheduler.retry_guard import recoverable_retries
    with factory() as db:
        instance = add_world(db, tmp_path)
        historical = failed_parent(db, instance.id, planned=False)
        assert recoverable_retries(db) == []
        parent = failed_parent(db, instance.id)
        plans = recoverable_retries(db)
        assert len(plans) == 1 and plans[0]["parent_run_id"] == parent.id
        assert 1 <= plans[0]["delay_sec"] <= 60
        child = Run(instance_id=instance.id, script_slug="fixture", status="running", trigger_type="retry",
                    parent_run_id=parent.id, started_at=datetime.now(UTC))
        db.add(child)
        db.commit()
        assert recoverable_retries(db) == []
        assert child.status == "running" and historical.status == "failure"
        parent = failed_parent(db, instance.id)
        newer = failed_parent(db, instance.id, planned=False)
        assert recoverable_retries(db) == []
        assert newer.status == "failure"


def test_dashboard_datetimes_are_unambiguous_utc():
    from app.schemas.dashboard import UpcomingItem, RecentFailureItem
    item = UpcomingItem(instance_id=1, instance_name="Fixture", script_slug="fixture", next_run_at=datetime(2026, 9, 9, 8))
    assert item.model_dump(mode="json")["next_run_at"] == "2026-09-09T08:00:00Z"
    failure = RecentFailureItem(run_id=1, instance_id=1, instance_name="Fixture", script_slug="fixture",
                                status="failure", started_at=datetime(2026, 9, 9, 8))
    assert failure.model_dump(mode="json")["started_at"].endswith("Z")


def synthetic_script(tmp_path, source):
    script_dir = tmp_path / "fixture"
    script_dir.mkdir()
    (script_dir / "manifest.yaml").write_text("slug: fixture\nname: Fixture\nversion: 1.0.0\nfields: []\n", encoding="utf-8")
    (script_dir / "main.py").write_text(source, encoding="utf-8")
    return script_dir


@pytest.mark.parametrize("output_size", [20000, 2000000])
def test_dry_run_filters_environment_and_preserves_result_after_log_limit(tmp_path, monkeypatch, output_size):
    from app.services.script_upload_service import dry_run_script, DRY_RUN_EXCERPT_LIMIT
    monkeypatch.setenv("ENCRYPTION_KEY", "synthetic-must-not-pass")
    script_dir = synthetic_script(tmp_path, "import os\ndef run(config, context):\n    assert 'ENCRYPTION_KEY' not in os.environ\n    print('x' * " + str(output_size) + ")\n    return {'success': True, 'message': 'fixture-ok'}\n")
    result = dry_run_script(script_dir)
    assert result.passed, result
    assert len(result.stdout_excerpt.encode()) <= DRY_RUN_EXCERPT_LIMIT


def test_dry_run_timeout_terminates_synthetic_script(tmp_path):
    from app.services.script_upload_service import dry_run_script
    script_dir = synthetic_script(tmp_path, "import time\ndef run(config, context):\n    time.sleep(60)\n")
    result = dry_run_script(script_dir, timeout_sec=1)
    assert result.timed_out and not result.passed


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process-tree integration")
def test_dry_run_timeout_closes_windows_helper_process(tmp_path):
    import ctypes
    from app.services.script_upload_service import dry_run_script
    source = (
        "import subprocess, sys, time\nfrom pathlib import Path\n"
        "def run(config, context):\n"
        "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "    Path(__file__).with_name('child.pid').write_text(str(child.pid))\n"
        "    time.sleep(60)\n"
    )
    script_dir = synthetic_script(tmp_path, source)
    assert dry_run_script(script_dir, timeout_sec=1).timed_out
    pid = int((script_dir / "child.pid").read_text())
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, pid)
    if handle:
        try:
            code = ctypes.c_ulong()
            assert kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            assert code.value != 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))


@pytest.mark.asyncio
async def test_linux_cleanup_targets_group_even_when_leader_already_exited(monkeypatch):
    from app.scheduler import executor
    signals = []
    monkeypatch.setattr(executor.sys, "platform", "linux")
    monkeypatch.setattr(executor.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(executor.os, "killpg", lambda pid, sig: signals.append((pid, sig)), raising=False)
    class ExitedLeader:
        pid = 123456
        returncode = 0
        async def wait(self):
            return 0
    await executor._terminate_subprocess(ExitedLeader())
    assert [pid for pid, _ in signals] == [123456, 123456]
    assert signals[0][1] == executor.signal.SIGTERM
    assert signals[1][1] == executor.signal.SIGKILL


@pytest.mark.asyncio
async def test_http_upload_does_not_block_event_loop(api, tmp_path, monkeypatch):
    from app.api.v1 import script_upload
    from app.deps import get_current_user
    from app.schemas.script_upload import UploadResponse
    app, _ = api
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
    monkeypatch.setattr(script_upload, "get_settings", lambda: SimpleNamespace(scripts_dir=tmp_path))
    monkeypatch.setattr(script_upload.script_upload_service, "extract_zip_to_tmp", lambda *_: [])
    def slow_ingest(*args, **kwargs):
        time.sleep(0.25)
        return UploadResponse(slug="fixture", saved_path="scripts/fixture", total_bytes=0)
    monkeypatch.setattr(script_upload, "_finalize_ingest", slow_ingest)
    transport = httpx.ASGITransport(app=app)
    ticks = []
    async def ticker():
        for _ in range(4):
            await asyncio.sleep(0.035)
            ticks.append(time.monotonic())
    started = time.monotonic()
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response, _ = await asyncio.gather(
            client.post("/api/v1/scripts/upload", content=b"synthetic", headers={**HEADERS, "Content-Type": "application/zip"}), ticker())
    assert response.status_code == 200, response.text
    assert ticks[-1] - started < 0.23


def test_first_failure_rule_compares_prior_chain_not_current_retries(factory, tmp_path):
    from app.notifications.dispatcher import _is_repeated_failure
    with factory() as db:
        instance = add_world(db, tmp_path)
        settings_service.set_value(db, key="notify_on_first_failure_only", value=True)
        parent = failed_parent(db, instance.id)
        child = Run(instance_id=instance.id, script_slug="fixture", status="failure", trigger_type="retry",
                    parent_run_id=parent.id, started_at=datetime.now(UTC))
        db.add(child)
        db.commit()
        assert not _is_repeated_failure(db, child)
        next_parent = failed_parent(db, instance.id)
        assert _is_repeated_failure(db, next_parent)
        next_parent.status = "success"
        db.commit()
        assert not _is_repeated_failure(db, failed_parent(db, instance.id))


def test_retry_migration_preserves_history_without_scheduling_it(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect, text
    from app import config as application_config

    url = f"sqlite:///{(tmp_path / 'migration.sqlite3').as_posix()}"
    monkeypatch.setattr(application_config, "get_settings", lambda: SimpleNamespace(database_url=url))
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "alembic"))
    command.upgrade(config, "0005_node_metrics")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO runs (id,instance_id,script_slug,trigger_type,status,started_at) VALUES (1,1,'fixture','manual','failure','2026-09-01 00:00:00')"))
    command.upgrade(config, "0006_retry_intent")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT id,retry_at,retry_attempt FROM runs")).one() == (1, None, None)
    command.downgrade(config, "0005_node_metrics")
    assert "retry_at" not in {column["name"] for column in inspect(engine).get_columns("runs")}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT status FROM runs WHERE id=1")).scalar() == "failure"
    engine.dispose()


@pytest.mark.asyncio
async def test_scheduler_rebuilds_explicit_retry_once_across_restart(factory, tmp_path):
    from app.scheduler.engine import SchedulerService
    with factory() as db:
        instance = add_world(db, tmp_path)
        parent = failed_parent(db, instance.id)
    scheduler = SchedulerService()
    await scheduler.start()
    try:
        jobs = [job for job in scheduler.scheduler.get_jobs() if "retry" in job.id]
        assert len(jobs) == 1
        assert jobs[0].args == (instance.id, parent.id, 2)
        assert scheduler.restore_retries() == 1
        assert len([job for job in scheduler.scheduler.get_jobs() if "retry" in job.id]) == 1
    finally:
        await scheduler.shutdown(wait=False)
    restarted = SchedulerService()
    await restarted.start()
    try:
        assert len([job for job in restarted.scheduler.get_jobs() if "retry" in job.id]) == 1
    finally:
        await restarted.shutdown(wait=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("raises", [False, True])
async def test_failed_retry_registration_does_not_suppress_final_notification(factory, tmp_path, monkeypatch, raises):
    from unittest.mock import AsyncMock
    from app.scheduler import executor
    from app.scheduler.concurrency import reset_limiter
    reset_limiter()
    with factory() as db:
        instance = add_world(db, tmp_path)
        instance.node_id = 1
        instance.max_retries = 1
        db.commit()
    now = datetime.now(UTC)
    monkeypatch.setattr(executor, "_run_subprocess", AsyncMock(return_value={
        "status": "failure", "exit_code": 0, "result_message": "Synthetic failure", "result_data": {},
        "stdout": "", "stderr": "", "stdout_truncated": False, "stderr_truncated": False,
        "started_at": now, "finished_at": now, "duration_ms": 0,
    }))
    notification = AsyncMock()
    monkeypatch.setattr(executor, "_dispatch_notification", notification)
    def schedule_retry(**kwargs):
        if raises:
            raise RuntimeError("Synthetic scheduler failure")
        return False
    run_id = await executor.execute_run(SimpleNamespace(schedule_retry=schedule_retry), instance.id, trigger_type="manual")
    notification.assert_awaited_once_with(run_id, "failure")


def test_dashboard_calendar_days_use_configured_zone(factory, tmp_path, monkeypatch):
    from app.services import dashboard_service
    now = datetime(2026, 9, 9, 17, 0, tzinfo=UTC)  # Shanghai: September 10, 01:00
    monkeypatch.setattr(dashboard_service, "_utcnow", lambda: now)
    with factory() as db:
        instance = add_world(db, tmp_path)
        settings_service.set_value(db, key="timezone", value="Asia/Shanghai")
        db.add(Run(instance_id=instance.id, script_slug="fixture", status="success", trigger_type="manual", started_at=now))
        db.commit()
        buckets = dashboard_service.get_timeline(db, bucket="day", days=2)
        assert len(buckets) == 2
        assert buckets[-1]["ts"] == datetime(2026, 9, 9, 16, tzinfo=UTC)
        assert buckets[-1]["success"] == 1
        assert dashboard_service._compute_sparklines_7d(db, now=now)[1][-1] == 1


def test_openapi_declares_the_actual_shared_error_envelope(api):
    from app.schemas.common import ErrorEnvelope
    app, client = api
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert ErrorEnvelope.model_validate(response.json()).error.code == "SESSION_EXPIRED"
    schema = app.openapi()
    for path in ("/api/v1/auth/me", "/api/v1/dashboard/overview", "/api/v1/runs"):
        errors = schema["paths"][path]["get"]["responses"]
        for code in ("401", "403", "422", "500", "503", "default"):
            assert errors[code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorEnvelope")

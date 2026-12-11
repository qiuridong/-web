"""Audit regressions: isolated SQLite, synthetic scripts, no business/network IO."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import AsyncMock
import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect, select

from app.api.v1 import agent as agent_api
from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.models.run import Run
from app.db.models.script import Script
from app.db.models.user import User
from app.db.session import _build_engine
from app.runner.log_broker import RunLogChannel, reset_log_broker
from app.scheduler import executor
from app.scheduler.concurrency import reset_limiter
from app.schemas.node import AgentResultRequest
from app.services import auth_service, run_service


@pytest.fixture
def world(tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    from app.config import get_settings
    from app.scheduler import engine as scheduler
    engine = _build_engine(f"sqlite:///{(tmp_path / 'db.sqlite3').as_posix()}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    for module in (agent_api, executor, scheduler):
        monkeypatch.setattr(module, "SessionLocal", factory)
    monkeypatch.setattr(executor, "get_settings", lambda: get_settings().model_copy(update={"app_data_dir": tmp_path}))
    notify = AsyncMock()
    monkeypatch.setattr(executor, "_dispatch_notification", notify)
    monkeypatch.setattr(agent_api, "safe_dispatch_run_notification", notify)
    reset_limiter()
    reset_log_broker()
    script_dir = tmp_path / "fixture"
    script_dir.mkdir()
    (script_dir / "manifest.yaml").write_text("slug: fixture\nname: Fixture\nversion: 1.0.0\nfields: []\n", encoding="utf-8")
    (script_dir / "main.py").write_text(
        "from pathlib import Path\ndef run(config, context):\n"
        "    Path(context.data_dir, 'executed').write_text('synthetic')\n"
        "    return {'success': True, 'message': 'fixture'}\n", encoding="utf-8")
    with factory() as db:
        db.add_all([Node(id=1, slug="local", is_local=True), Node(id=2, slug="remote", enabled=True)])
        script = Script(slug="fixture", name="Fixture", version="1.0.0", manifest_path=str(script_dir / "manifest.yaml"),
                        manifest_hash="synthetic", fields_schema_json="[]", enabled=True)
        db.add(script)
        db.flush()
        db.add_all([Instance(id=1, script_id=script.id, name="local", node_id=1, max_retries=0),
                    Instance(id=2, script_id=script.id, name="remote", node_id=2, max_retries=0)])
        db.commit()
    yield factory, notify, tmp_path, script_dir
    engine.dispose()


def make_run(factory, *, remote=True, status="running"):
    with factory() as db:
        run = Run(instance_id=2 if remote else 1, script_slug="fixture", trigger_type="manual",
                  status=status, host="node:remote" if remote else "local",
                  started_at=datetime.now(timezone.utc))
        db.add(run)
        db.commit()
        return run.id


async def report(factory, run_id, status="success"):
    with factory() as db:
        await agent_api.agent_result(run_id, AgentResultRequest(success=status == "success", status=status),
                                     db.get(Node, 2), db)


@pytest.mark.asyncio
async def test_result_receipt_is_idempotent_and_old_result_cannot_replace_newer_summary(world):
    factory, notify, *_ = world
    first = make_run(factory)
    await report(factory, first)
    await report(factory, first)
    with factory() as db:
        instance = db.get(Instance, 2)
        assert (instance.total_runs, instance.total_successes) == (1, 1)
    assert notify.await_count == 1
    old = make_run(factory)
    new = make_run(factory)
    await report(factory, new)
    await report(factory, old, "failure")
    with factory() as db:
        instance = db.get(Instance, 2)
        assert (instance.last_run_id, instance.last_run_status) == (new, "success")


def test_simultaneous_result_receipts_count_once(world):
    factory, *_ = world
    run_id = make_run(factory)
    gate = threading.Barrier(2)
    def deliver(_):
        gate.wait(timeout=10)
        asyncio.run(report(factory, run_id))
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(deliver, range(2)))
    with factory() as db:
        assert db.get(Instance, 2).total_runs == 1


@pytest.mark.parametrize("status,success", [("running", True), ("pending", False), ("success", False)])
def test_agent_result_rejects_nonterminal_or_inconsistent_status(status, success):
    with pytest.raises(ValidationError):
        AgentResultRequest(status=status, success=success)


@pytest.mark.asyncio
async def test_cancel_queued_local_run_never_starts_after_slot_released(world):
    factory, _, root, _ = world
    run_id = make_run(factory, remote=False, status="pending")
    limiter = reset_limiter(1)
    async with limiter.slot():
        task = asyncio.create_task(executor.execute_run(None, 1, pre_created_run_id=run_id))
        await asyncio.sleep(0.05)
        with factory() as db:
            run_service.cancel_run(db, run_id)
    assert await task == run_id
    assert not list(root.rglob("executed"))
    with factory() as db:
        assert db.get(Run, run_id).status == "cancelled"


@pytest.mark.asyncio
async def test_cancelled_remote_intent_is_not_dispatched(world, monkeypatch):
    factory, *_ = world
    run_id = make_run(factory, status='pending')
    with factory() as db:
        run_service.cancel_run(db, run_id)
    dispatch = AsyncMock()
    monkeypatch.setattr(executor, '_dispatch_remote_run', dispatch)
    assert await executor.execute_run(None, 2, pre_created_run_id=run_id) == run_id
    dispatch.assert_not_awaited()


def test_racing_completion_is_not_reported_as_accepted_cancellation(world, monkeypatch):
    from app.core.exceptions import ValidationError as AppValidationError
    factory, *_ = world
    run_id = make_run(factory, status='pending')
    original = run_service.get_run
    def completes_after_read(db, requested_id):
        run = original(db, requested_id)
        with factory() as other:
            other.get(Run, run_id).status = 'success'
            other.commit()
        return run
    monkeypatch.setattr(run_service, 'get_run', completes_after_read)
    with factory() as db, pytest.raises(AppValidationError, match='未发出取消'):
        run_service.cancel_run(db, run_id)


@pytest.mark.asyncio
async def test_cancelled_primary_cannot_activate_or_execute_standby(world, monkeypatch):
    factory, *_ = world
    run_id = make_run(factory, status='pending')
    with factory() as db:
        primary = db.get(Instance, 2)
        primary.relay_enabled = True
        primary.relay_target_instance_id = 1
        db.commit()
        run_service.cancel_run(db, run_id)
    execute = AsyncMock()
    monkeypatch.setattr(executor, 'execute_run', execute)
    monkeypatch.setattr(executor, '_dispatch_relay_notification', AsyncMock())
    with factory() as db:
        result = await executor._try_relay(db=db, primary=db.get(Instance, 2),
            node_slug='remote', pre_created_run_id=run_id, trigger_type='manual',
            trigger_user_id=None, scheduler=None)
        assert result == run_id
        assert db.get(Instance, 1).relay_active_since is None
    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_local_running_cancellation_requires_process_confirmation(world):
    factory, _, _, script = world
    (script / "main.py").write_text("import time\ndef run(config, context):\n    time.sleep(30)\n    return {'success': True}\n", encoding="utf-8")
    run_id = make_run(factory, remote=False, status="pending")
    task = asyncio.create_task(executor.execute_run(None, 1, pre_created_run_id=run_id))
    for _ in range(100):
        if executor.get_active_process(run_id):
            break
        await asyncio.sleep(0.02)
    assert executor.get_active_process(run_id) is not None
    with factory() as db:
        run = run_service.cancel_run(db, run_id)
        assert run.status == "running" and run.cancel_requested_at is not None
    assert await executor.terminate_active_process(run_id)
    await asyncio.wait_for(task, timeout=12)
    with factory() as db:
        assert db.get(Run, run_id).status == "cancelled"


@pytest.mark.asyncio
async def test_remote_cancel_intent_survives_sessions_and_waits_for_agent(world):
    factory, *_ = world
    run_id = make_run(factory)
    with factory() as db:
        run = run_service.cancel_run(db, run_id)
        assert run.status == "running" and run.finished_at is None
    with factory() as db:
        assert agent_api.agent_run_control(run_id, db.get(Node, 2), db) == {"cancel_requested": True}
    await report(factory, run_id, "cancelled")
    await report(factory, run_id, "success")
    with factory() as db:
        assert db.get(Run, run_id).status == "cancelled"
        assert db.get(Instance, 2).total_runs == 1


def test_first_admin_creation_serializes_sqlite_writers(world):
    factory, *_ = world
    gate = threading.Barrier(2)
    def create(n):
        from app.core.exceptions import ConflictError
        gate.wait(timeout=10)
        with factory() as db:
            try:
                auth_service.create_admin(db, username=f"fixture-{n}", password="Synthetic-Password-123!")
                db.commit()
                return True
            except ConflictError:
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(create, [1, 2])) == [False, True]
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_run_list_defers_log_columns(world):
    factory, *_ = world
    make_run(factory)
    with factory() as db:
        rows, _ = run_service.list_runs(db)
        assert {"stdout", "stderr", "result_data_json"} <= inspect(rows[0]).unloaded


@pytest.mark.asyncio
async def test_legacy_token_upgrades_in_heartbeat_and_then_uses_indexed_digest(world, monkeypatch):
    from app.core.security import hash_password
    from app.schemas.node import AgentHeartbeatRequest
    from app.services import node_service
    factory, *_ = world
    token = 'sa_' + 'v' * 43
    with factory() as db:
        db.get(Node, 2).auth_token_hash = hash_password(token)
        db.commit()
    with factory() as db:
        node = node_service.authenticate_agent(db, token)
        assert node is not None and node.auth_token_hash.startswith('$2')
        assert not db.dirty  # auth itself must not contend for the SQLite writer
        await agent_api.agent_heartbeat(AgentHeartbeatRequest(version='1.4.0'), node, db)
    def must_not_bcrypt(*args):
        raise AssertionError('new digests must not scan bcrypt candidates')
    monkeypatch.setattr(node_service, '_verify_token', must_not_bcrypt)
    with factory() as db:
        assert node_service.authenticate_agent(db, token).id == 2
        assert db.get(Node, 2).auth_token_hash.startswith('sha256:')
        from app.core.security import verify_password
        assert verify_password(token, db.get(Node, 2).auth_token_legacy_hash)
        assert node_service.authenticate_agent(db, 'sa_' + 'x' * 43) is None


@pytest.mark.asyncio
async def test_slow_sse_client_receives_end_instead_of_hanging():
    channel = RunLogChannel(1, queue_size=1)
    stream = channel.subscribe()
    waiter = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)
    channel.publish("stdout", "first")
    await waiter
    channel.publish("stdout", "second")
    channel.publish("stdout", "overflow")
    channel.close()
    assert await asyncio.wait_for(anext(stream), timeout=1) == {"event": "end", "data": "slow_consumer"}
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


def test_upload_rejects_urlencoded_before_form_parser(monkeypatch):
    from app.main import create_app
    from starlette.formparsers import FormParser
    parser = AsyncMock(side_effect=AssertionError("must not parse"))
    monkeypatch.setattr(FormParser, "parse", parser)
    with _without_lifespan(create_app()) as client:
        response = client.post("/api/v1/scripts/upload", content="fixture=1", headers={
            "X-Requested-With": "fetch", "Content-Type": "application/x-www-form-urlencoded"})
        assert response.status_code == 415
    parser.assert_not_called()


from contextlib import contextmanager

@contextmanager
def _without_lifespan(app):
    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()


def test_request_body_limits_cover_chunked_and_content_length():
    from app.main import create_app
    with _without_lifespan(create_app()) as client:
        for body in [b'x' * 17000, iter([b'x' * 9000, b'x' * 9000])]:
            response = client.post('/api/v1/auth/login', content=body, headers={
                'X-Requested-With': 'fetch', 'Content-Type': 'application/json'})
            assert response.status_code == 413


def test_real_agent_poll_execute_lost_ack_replay_is_one_execution(world, monkeypatch):
    """Exercise the real Bearer-authenticated HTTP routes with no network server."""
    import httpx
    from fastapi import FastAPI
    from app.deps import get_db_session
    from app.services import node_service
    factory, notify, root, script_dir = world
    token = node_service._generate_token()
    with factory() as db:
        db.get(Node, 2).auth_token_hash = node_service._hash_token(token)
        db.commit()
    run_id = make_run(factory, status='pending')
    source = Path(__file__).resolve().parents[2] / 'agent' / 'signin_agent.py'
    spec = importlib.util.spec_from_file_location('_agent_protocol_e2e', source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    app = FastAPI()
    app.include_router(agent_api.router, prefix='/api/v1')
    def database():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db_session] = database
    real = TestClient(app, headers={'Authorization': f'Bearer {token}'})
    lost = [False]
    class LostAcknowledgement:
        def get(self, *args, **kwargs):
            return real.get(*args, **kwargs)
        def post(self, path, **kwargs):
            response = real.post(path, **kwargs)
            if path.endswith('/result') and not lost[0]:
                lost[0] = True
                assert response.status_code == 204
                raise httpx.ReadTimeout('synthetic ack lost after commit')
            return response
    agent = module.Agent(module.AgentConfig(master_url='http://testserver', node_token=token,
        scripts_dir=script_dir.parent, data_dir=root/'agent-data', python_bin=sys.executable,
        sandbox_runner=source.parents[1]/'backend'/'sandbox_runner.py'))
    agent.client.close()
    agent.client = LostAcknowledgement()
    monkeypatch.setattr(agent, '_ensure_script_synced', lambda slug: None)
    try:
        task, _ = agent._poll()
        assert task['run_id'] == run_id
        agent._execute(task)
        assert len(list(agent._outbox.glob('*.json'))) == 1
        assert agent._flush_outbox()
        assert not list(agent._outbox.glob('*.json'))
        with factory() as db:
            assert db.get(Run, run_id).status == 'success'
            assert db.get(Instance, 2).total_runs == 1
            assert db.get(Instance, 2).total_successes == 1
        assert notify.await_count == 1
        assert len(list((root/'agent-data').rglob('executed'))) == 1
    finally:
        real.close()

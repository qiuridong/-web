"""A newer root run retires old retry chains, including already queued jobs."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.v1.agent import _pluck_pending_task
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.scheduler.retry_guard import cancel_obsolete_retry, retry_obsolete_reason


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def add_run(db, run_id, *, instance_id=5, status="failure", trigger="manual", parent=None):
    row = Run(id=run_id, instance_id=instance_id, script_slug="fixture", status=status,
              trigger_type=trigger, parent_run_id=parent, host="node:fixture",
              started_at=datetime.now(UTC))
    db.add(row)
    db.commit()
    return row


def test_current_retry_chain_is_allowed_and_other_instance_is_irrelevant(db):
    add_run(db, 1)
    add_run(db, 2, instance_id=6, status="success")
    assert retry_obsolete_reason(db, 5, 1) is None
    add_run(db, 3, trigger="retry", parent=1)
    assert retry_obsolete_reason(db, 5, 3) is None


@pytest.mark.parametrize("status", ["pending", "running", "success", "failure", "cancelled"])
def test_new_root_supersedes_old_chain_regardless_of_new_root_status(db, status):
    add_run(db, 1)
    add_run(db, 2, status=status)
    assert retry_obsolete_reason(db, 5, 1) == "superseded_by_run:2"
    if status == "failure":
        assert retry_obsolete_reason(db, 5, 2) is None


def test_success_in_same_chain_prevents_duplicate_retry(db):
    add_run(db, 1)
    add_run(db, 2, status="success", trigger="retry", parent=1)
    assert retry_obsolete_reason(db, 5, 1) == "already_succeeded_by_run:2"


def test_invalid_parent_and_cycle_fail_closed(db):
    assert retry_obsolete_reason(db, 5, None) == "retry_parent_missing"
    assert retry_obsolete_reason(db, 5, 99) == "retry_parent_invalid"
    add_run(db, 1, instance_id=6)
    assert retry_obsolete_reason(db, 5, 1) == "retry_parent_invalid"
    add_run(db, 2, trigger="retry", parent=3)
    add_run(db, 3, trigger="retry", parent=2)
    assert retry_obsolete_reason(db, 5, 2) == "retry_chain_invalid"


def test_agent_cancels_queued_old_retry_without_overwriting_success(db):
    add_run(db, 152)
    newer = add_run(db, 154, status="success")
    queued = add_run(db, 155, status="pending", trigger="retry", parent=152)
    instance = Instance(id=5, script_id=1, name="fixture", last_run_id=newer.id,
                        last_run_status="success", total_runs=3, total_successes=1)
    db.add(instance)
    db.commit()
    assert _pluck_pending_task(db, "fixture") is None
    db.refresh(queued)
    db.refresh(instance)
    assert queued.status == "cancelled"
    assert "superseded_by_run:154" in queued.result_message
    assert queued.duration_ms == 0
    assert (instance.last_run_id, instance.last_run_status, instance.total_runs) == (154, "success", 3)


def test_agent_continues_to_next_task_and_never_cancels_running_job(db):
    add_run(db, 1)
    old = add_run(db, 2, status="pending", trigger="retry", parent=1)
    running = add_run(db, 3, status="running", trigger="retry", parent=1)
    new = add_run(db, 4, status="pending")
    assert _pluck_pending_task(db, "fixture").id == new.id
    assert old.status == "cancelled"
    assert running.status == "running"
    with pytest.raises(ValueError):
        cancel_obsolete_retry(running, "superseded")


@pytest.mark.asyncio
async def test_executor_skips_obsolete_retry_before_creating_run(db, monkeypatch):
    from app.scheduler import executor

    add_run(db, 1)
    add_run(db, 2, status="success")
    db.add(Instance(id=5, script_id=1, name="fixture", node_id=4))
    db.commit()
    monkeypatch.setattr(executor, "SessionLocal", lambda: db)
    result = await executor.execute_run(None, 5, trigger_type="retry", parent_run_id=1, attempt=2)
    assert result == -1
    assert db.query(Run).count() == 2

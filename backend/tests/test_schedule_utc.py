"""Next-run timestamps round-trip through isolated SQLite as UTC.

Schedulers are started paused and execution is replaced with a mock, so these
checks cannot dispatch scripts, touch production data, or contact an Agent.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.models.script import Script
from app.scheduler import engine as scheduling
from app.schemas.instance import InstanceListItem
from app.schemas.script import ScriptDetail, ScriptListItem
from app.services import settings_service

SHANGHAI = ZoneInfo("Asia/Shanghai")
LOCAL_NEXT = datetime(2030, 9, 10, 8, 20, tzinfo=SHANGHAI)


@pytest.fixture
def factory(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(scheduling, "SessionLocal", factory)
    with factory() as db:
        db.add(Script(
            id=1, slug="utc-fixture", name="UTC fixture", version="1.0.0",
            manifest_path=str(tmp_path / "manifest.yaml"), manifest_hash="synthetic",
        ))
        db.add(Instance(
            id=1, script_id=1, node_id=None, name="UTC fixture",
            cron_expr="20 8 * * *", enabled=True,
        ))
        settings_service.set_value(db, key="timezone", value="Asia/Shanghai")
        db.commit()
    yield factory
    engine.dispose()


@pytest.fixture
async def service(factory, monkeypatch):
    original_start = AsyncIOScheduler.start

    def start_paused(scheduler, *args, **kwargs):
        original_start(scheduler, paused=True)

    monkeypatch.setattr(AsyncIOScheduler, "start", start_paused)
    monkeypatch.setattr(scheduling.SchedulerService, "_register_builtin_tasks", lambda self: None)
    execute = AsyncMock()
    monkeypatch.setattr(scheduling, "execute_run", execute)
    service = scheduling.SchedulerService()
    # Individual tests choose when to start, including after seeding bad caches.
    yield service
    await service.shutdown(wait=False)
    await asyncio.sleep(0)
    execute.assert_not_called()
    with factory() as db:
        assert db.scalar(select(Run.id).limit(1)) is None


def assert_round_trip(factory, expected, serialized):
    # A fresh session is essential: identity-map values retain input tzinfo,
    # whereas the actual SQLite read loses it.
    with factory() as db:
        instance = db.get(Instance, 1)
        assert instance.next_run_at == expected
        assert expected is None or instance.next_run_at.tzinfo is None
        assert InstanceListItem.model_validate(instance).model_dump(mode="json")["next_run_at"] == serialized
        script = db.get(Script, 1)
        for schema in (ScriptListItem, ScriptDetail):
            payload = schema.model_validate(script).model_dump()
            payload["next_run_at"] = instance.next_run_at
            assert schema.model_validate(payload).model_dump(mode="json")["next_run_at"] == serialized


@pytest.mark.parametrize(("next_run", "expected", "serialized"), [
    pytest.param(LOCAL_NEXT, datetime(2030, 9, 10, 0, 20), "2030-09-10T00:20:00Z", id="shanghai"),
    pytest.param(datetime(2030, 9, 10, 0, 20, tzinfo=UTC), datetime(2030, 9, 10, 0, 20), "2030-09-10T00:20:00Z", id="utc"),
    pytest.param(datetime(2030, 9, 10, 0, 20), datetime(2030, 9, 10, 0, 20), "2030-09-10T00:20:00Z", id="naive-is-utc"),
    pytest.param(datetime(2030, 7, 10, 8, 20, tzinfo=ZoneInfo("America/New_York")), datetime(2030, 7, 10, 12, 20), "2030-07-10T12:20:00Z", id="negative-offset-dst"),
    pytest.param(datetime(2030, 1, 10, 8, 20, tzinfo=ZoneInfo("America/New_York")), datetime(2030, 1, 10, 13, 20), "2030-01-10T13:20:00Z", id="negative-offset-standard"),
    pytest.param(datetime(2030, 11, 3, 1, 20, tzinfo=ZoneInfo("America/New_York"), fold=0), datetime(2030, 11, 3, 5, 20), "2030-11-03T05:20:00Z", id="dst-fold-first"),
    pytest.param(datetime(2030, 11, 3, 1, 20, tzinfo=ZoneInfo("America/New_York"), fold=1), datetime(2030, 11, 3, 6, 20), "2030-11-03T06:20:00Z", id="dst-fold-second"),
    pytest.param(None, None, None, id="none"),
])
def test_sqlite_round_trip_and_response_serialization(factory, next_run, expected, serialized):
    scheduling._write_instance_next_run_at(1, next_run)
    assert_round_trip(factory, expected, serialized)


def test_equal_instant_does_not_write_or_change_updated_at(factory):
    scheduling._write_instance_next_run_at(1, LOCAL_NEXT)
    with factory() as db:
        updated_at = db.get(Instance, 1).updated_at
    updates = []

    def count_updates(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("UPDATE INSTANCES"):
            updates.append(statement)

    event.listen(factory.kw["bind"], "before_cursor_execute", count_updates)
    try:
        for next_run in (LOCAL_NEXT, LOCAL_NEXT.astimezone(UTC), LOCAL_NEXT.astimezone(UTC).replace(tzinfo=None)):
            scheduling._write_instance_next_run_at(1, next_run)
        assert updates == []
        with factory() as db:
            assert db.get(Instance, 1).updated_at == updated_at
    finally:
        event.remove(factory.kw["bind"], "before_cursor_execute", count_updates)


def test_none_clears_an_existing_cache(factory):
    scheduling._write_instance_next_run_at(1, LOCAL_NEXT)
    scheduling._write_instance_next_run_at(1, None)
    assert_round_trip(factory, None, None)


async def test_register_keeps_local_cron_and_persists_utc(factory, service):
    await service.start()
    with factory() as db:
        instance = db.get(Instance, 1)
        service.register(instance)
    job = service.scheduler.get_job("instance:1")
    assert isinstance(job.trigger, CronTrigger)
    assert str(job.trigger.timezone) == "Asia/Shanghai"
    assert job.next_run_time.hour == 8 and job.next_run_time.minute == 20
    expected = job.next_run_time.astimezone(UTC)
    assert_round_trip(factory, expected.replace(tzinfo=None), expected.isoformat().replace("+00:00", "Z"))


async def test_sync_uses_same_utc_writer_without_mutating_trigger(factory, service):
    await service.start()
    job = service.scheduler.get_job("instance:1")
    trigger = job.trigger
    service.scheduler.modify_job("instance:1", next_run_time=LOCAL_NEXT)
    assert service.sync_next_run_at(1) == LOCAL_NEXT
    assert job.trigger is trigger
    assert str(job.trigger.timezone) == "Asia/Shanghai"
    assert job.next_run_time == LOCAL_NEXT
    assert_round_trip(factory, datetime(2030, 9, 10, 0, 20), "2030-09-10T00:20:00Z")
    service.unregister(1)
    assert service.sync_next_run_at(1) is None
    assert_round_trip(factory, None, None)


async def test_start_repairs_derived_cache_and_clears_non_running_jobs(factory, service):
    # Legacy code persisted the trigger's wall-clock value, not its UTC instant.
    trigger = CronTrigger.from_crontab("20 8 * * *", timezone=SHANGHAI)
    legacy_local = trigger.get_next_fire_time(None, datetime.now(UTC)).replace(tzinfo=None)
    paused_until = datetime.now(UTC) + timedelta(days=30)
    with factory() as db:
        db.get(Instance, 1).next_run_at = legacy_local
        for instance_id, overrides in [
            (2, {"enabled": False}),
            (3, {"paused_until": paused_until}),
            (4, {"cron_expr": "invalid cron"}),
            (5, {"cron_expr": None}),
        ]:
            values = {"cron_expr": "20 8 * * *", "enabled": True, **overrides}
            db.add(Instance(
                id=instance_id, script_id=1, node_id=None, name=f"UTC fixture {instance_id}",
                next_run_at=legacy_local, **values,
            ))
        db.commit()
    await service.start()
    job = service.scheduler.get_job("instance:1")
    expected = job.next_run_time.astimezone(UTC)
    assert_round_trip(factory, expected.replace(tzinfo=None), expected.isoformat().replace("+00:00", "Z"))
    with factory() as db:
        assert db.get(Instance, 1).next_run_at != legacy_local
        for instance_id in (2, 3, 4, 5):
            assert db.get(Instance, instance_id).next_run_at is None
        assert db.get(Instance, 3).paused_until == paused_until.replace(tzinfo=None)
    assert service.scheduler.get_job("instance:2") is None
    assert service.scheduler.get_job("instance:3").next_run_time is None
    assert service.scheduler.get_job("resume:3") is not None
    assert service.scheduler.get_job("instance:4") is None
    assert service.scheduler.get_job("instance:5") is None

    # Startup deliberately clears paused caches. Resume must restore the
    # scheduler's newly computed UTC instant immediately, not after a cron run.
    service.resume(3)
    resumed_job = service.scheduler.get_job("instance:3")
    assert resumed_job.next_run_time is not None
    assert service.scheduler.get_job("resume:3") is None
    assert str(resumed_job.trigger.timezone) == "Asia/Shanghai"
    with factory() as db:
        assert db.get(Instance, 3).next_run_at == resumed_job.next_run_time.astimezone(UTC).replace(tzinfo=None)
        # The caller owns paused_until; resume only operates the job and cache.
        assert db.get(Instance, 3).paused_until == paused_until.replace(tzinfo=None)


async def test_timezone_reload_rebuilds_cache_from_new_trigger(factory, service):
    await service.start()
    with factory() as db:
        settings_service.set_value(db, key="timezone", value="America/New_York")
        db.commit()
    await service.apply_settings("timezone")
    job = service.scheduler.get_job("instance:1")
    assert str(job.trigger.timezone) == "America/New_York"
    assert job.next_run_time.hour == 8 and job.next_run_time.minute == 20
    expected = job.next_run_time.astimezone(UTC)
    assert_round_trip(factory, expected.replace(tzinfo=None), expected.isoformat().replace("+00:00", "Z"))

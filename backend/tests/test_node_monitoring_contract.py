"""Real monitor routes and isolated fault/lifecycle/concurrency regressions.

No application lifespan, scheduler, business scripts, real keys or provider IO is
started. Every database is a disposable SQLite file; notification pools are fakes.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.api.v1 import agent as agent_api
from app.api.v1 import nodes as nodes_api
from app.db.base import Base
from app.db.models.node import Node
from app.db.models.node_alert import NodeAlert, NodeAlertDelivery
from app.db.models.node_metric import NodeMetric
from app.db.models.notification import NotificationChannel, NotificationRule
from app.deps import get_current_user, get_db_session
from app.middleware.error_handler import register_exception_handlers
from app.notifications import dispatcher, templates
from app.schemas.node_metric import AgentMetricsPayload
from app.services import node_alert_service as alerts
from app.services import node_metric_service as metrics
from app.services import node_service

NOW = datetime(2030, 1, 1, 12, tzinfo=UTC)
TOKEN = node_service._generate_token()  # Isolated fixture, same format as a real issued token.


@pytest.fixture()
def world(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'monitor.sqlite3'}",
        connect_args={"check_same_thread": False, "timeout": 0.05},
    )

    @event.listens_for(engine, "connect")
    def pragmas(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")

    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with sessions() as db:
        db.add(Node(id=1, slug="local", is_local=True, enabled=True, created_at=NOW))
        db.add(Node(
            id=2, slug="test-node", is_local=False, enabled=True,
            last_seen_at=NOW, created_at=NOW, version="1.3.0",
            auth_token_hash=node_service._hash_token(TOKEN),
            metadata_json=json.dumps({"monitoring": {
                "metrics_supported": True, "schema_version": 1,
                "collection_scope": "host", "sample_interval_sec": 30,
            }}),
        ))
        db.commit()
    monkeypatch.setattr(metrics, "_utcnow", lambda: NOW)
    monkeypatch.setattr(node_service, "_utcnow", lambda: NOW)
    monkeypatch.setattr(alerts, "_now", lambda: NOW)

    def no_real_key():
        raise AssertionError("Tests must not load a key")

    monkeypatch.setattr("app.core.crypto.get_cipher", no_real_key)
    monkeypatch.setattr(dispatcher._apprise_mod, "get_pool", no_real_key)
    try:
        yield SimpleNamespace(engine=engine, sessions=sessions)
    finally:
        engine.dispose()


@pytest.fixture()
def api(world):
    app = FastAPI()
    app.include_router(nodes_api.router, prefix="/api/v1")
    app.include_router(agent_api.router, prefix="/api/v1")
    register_exception_handlers(app)

    def database():
        with world.sessions() as db:
            yield db

    app.dependency_overrides[get_db_session] = database
    app.dependency_overrides[get_current_user] = lambda: object()
    with TestClient(app, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, app=app)


def _heartbeat(api, **body):
    return api.client.post("/api/v1/agent/heartbeat", json=body, headers={"Authorization": f"Bearer {TOKEN}"})


def test_real_history_route_and_missing_node(api, world):
    with world.sessions() as db:
        db.add(NodeMetric(node_id=2, ts=NOW - timedelta(seconds=10), cpu_percent=12))
        db.commit()
    response = api.client.get("/api/v1/nodes/2/metrics?hours=1&buckets=12")
    assert response.status_code == 200, response.text
    assert 12 in response.json()["cpu_percent"]
    assert len(response.json()["ts"]) == 12
    assert api.client.get("/api/v1/nodes/999/metrics").status_code == 404
    assert api.client.get("/api/v1/nodes/2/metrics?hours=25").status_code == 422


def test_history_first_sample_uses_valid_pre_window_counter_baseline(world):
    start = NOW - timedelta(hours=1)
    with world.sessions() as db:
        db.add(NodeMetric(node_id=2, ts=start - timedelta(seconds=10), net_rx_bytes=1000))
        db.add(NodeMetric(node_id=2, ts=start + timedelta(seconds=20), net_rx_bytes=4000))
        db.commit()
        series = metrics.build_metric_series(db, 2, hours=1, buckets=12)
        assert series.net_rx_rate[0] == 100


def test_monitor_routes_remain_authenticated(api):
    api.app.dependency_overrides.pop(get_current_user)
    assert api.client.get("/api/v1/nodes/monitor").status_code == 401
    assert api.client.get("/api/v1/nodes/2/alerts").status_code == 401
    assert api.client.post("/api/v1/agent/heartbeat", json={}).status_code == 401


def test_heartbeat_survives_actual_metric_insert_failure(api, world):
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(hours=1)
        db.commit()

    def fail_metrics(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("INSERT INTO node_metrics"):
            raise sqlite3.OperationalError("synthetic telemetry failure")

    event.listen(world.engine, "before_cursor_execute", fail_metrics)
    try:
        response = _heartbeat(api, version="1.3.0", metrics={"cpu_percent": 15})
    finally:
        event.remove(world.engine, "before_cursor_execute", fail_metrics)
    assert response.status_code == 200, response.text
    with world.sessions() as db:
        assert metrics._aware(db.get(Node, 2).last_seen_at) == NOW
        assert db.scalar(select(func.count()).select_from(NodeMetric)) == 0
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["connection_state"] == "online"
    assert item["metric_status"] == "error"
    assert _heartbeat(api, metrics={"cpu_percent": 10}).status_code == 200
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["metric_status"] == "fresh"


@pytest.mark.parametrize("payload", [
    {"cpu_percent": "broken", "load1": "Infinity", "mem_used": 2**100},
    {"cpu_percent": None, "net_rx_bytes": -1, "tcp_count": []},
    [], "unsupported-shape", None,
])
def test_malformed_optional_telemetry_does_not_drop_heartbeat(api, payload):
    assert _heartbeat(api, metrics=payload).status_code == 200


def test_numeric_validation_rejects_nonfinite_and_unrepresentable():
    payload = AgentMetricsPayload(cpu_percent=float("nan"), load1=float("inf"), mem_used=2**100, process_count=2**40)
    assert payload.cpu_percent is None
    assert payload.load1 is None
    assert payload.mem_used is None
    assert payload.process_count is None


def test_stale_sample_is_not_current_rate_and_capability_survives_retention(api, world):
    assert _heartbeat(api, metrics={"cpu_percent": 80, "net_rx_bytes": 4000}).status_code == 200
    with world.sessions() as db:
        row = metrics.latest_metric_row(db, 2)
        row.ts = NOW - timedelta(hours=2)
        db.add(NodeMetric(node_id=2, ts=NOW - timedelta(hours=2, seconds=30), net_rx_bytes=1000))
        db.commit()
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["connection_state"] == "online"
    assert item["metric_status"] == "stale"
    assert item["sample_age_sec"] == 7200
    assert item["latest"]["cpu_percent"] == 80
    assert item["latest"]["net_rx_rate"] is None
    with world.sessions() as db:
        db.query(NodeMetric).delete()
        db.commit()
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["metrics_supported"] is True
    assert item["capabilities"]["metrics"] is True
    assert item["metric_status"] == "pending"


def test_unknown_unsupported_disabled_and_untrusted_metadata_are_distinct(api, world):
    with world.sessions() as db:
        node = db.get(Node, 2)
        node.metadata_json = json.dumps({"os": [], "hostname": {}, "platform": "linux"})
        node.last_seen_at = None
        db.commit()
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["connection_state"] == "pending"
    assert item["capabilities"]["metrics"] is None
    assert item["metric_status"] == "pending"
    assert _heartbeat(api, metadata={"_metrics_seen": True, "_metrics_error": "injected"}).status_code == 200
    with world.sessions() as db:
        node = db.get(Node, 2)
        metadata = node_service.node_metadata_dict(node)
        assert "_metrics_seen" not in metadata
        assert "_metrics_error" not in metadata
        node.metadata_json = json.dumps({"monitoring": {"metrics_supported": False, "collection_scope": "unsupported"}})
        node.enabled = False
        db.commit()
    item = next(i for i in api.client.get("/api/v1/nodes/monitor").json()["items"] if i["id"] == 2)
    assert item["connection_state"] == "disabled"
    assert item["metric_status"] == "unsupported"
    assert _heartbeat(api).status_code == 401


@pytest.mark.parametrize("scope", [[], {}, 17, None])
def test_malformed_scope_metadata_cannot_break_monitor_or_health(api, world, scope):
    response = _heartbeat(api, metadata={"monitoring": {
        "collection_scope": scope, "metrics_supported": True,
    }}, metrics={"cpu_percent": 10})
    assert response.status_code == 200, response.text
    monitor = api.client.get("/api/v1/nodes/monitor")
    assert monitor.status_code == 200, monitor.text
    item = next(item for item in monitor.json()["items"] if item["id"] == 2)
    assert item["collection_scope"] == "unknown"
    assert item["metric_status"] == "fresh"
    _tick(world, NOW)


def test_last_sample_receipt_survives_twenty_four_hour_retention(api, world, monkeypatch):
    assert _heartbeat(api, metrics={"cpu_percent": 10}).status_code == 200
    later = NOW + timedelta(days=2)
    monkeypatch.setattr(metrics, "_utcnow", lambda: later)
    with world.sessions() as db:
        assert metrics.purge_old_metrics(db) == 1
        db.get(Node, 2).last_seen_at = later
        db.commit()
        item = next(i for i in metrics.build_monitor_items(db) if i.id == 2)
        assert item.latest is None
        assert item.last_sample_at == NOW
        assert item.sample_age_sec == 172800
        assert item.metric_status == "stale"
        assert item.capabilities.metrics is True


def _tick(world, now):
    with world.sessions() as db:
        alerts.evaluate_nodes(db, now=now)
        alerts.ensure_deliveries(db, now=now)
        db.commit()


def _sample(world, now, value, *, node_id=2):
    with world.sessions() as db:
        db.get(Node, node_id).last_seen_at = now
        db.add(NodeMetric(node_id=node_id, ts=now, cpu_percent=value, mem_used=100, mem_total=1000, disk_used=100, disk_total=1000))
        db.commit()
    _tick(world, now)


def _rule(world, event_name, *, channel_id=1, interval=0):
    with world.sessions() as db:
        if db.get(NotificationChannel, channel_id) is None:
            db.add(NotificationChannel(id=channel_id, name=f"fake-{channel_id}", apprise_url_blob="test-only", enabled=True))
            db.flush()
        rule = NotificationRule(name=event_name, scope="global", event=event_name, channel_id=channel_id, enabled=True, min_interval_sec=interval)
        db.add(rule)
        db.commit()
        return rule.id


class FakeCipher:
    def decrypt(self, _blob):
        return "mock://not-sent"


class FakePool:
    def __init__(self, results=None, before_send=None):
        self.calls = []
        self.results = iter(results or [])
        self.before_send = before_send

    async def send(self, **kwargs):
        self.calls.append(kwargs)
        if self.before_send is not None:
            self.before_send()
        return next(self.results, True), 0, "synthetic provider detail"


def _dispatch(world, pool, now):
    return asyncio.run(dispatcher.dispatch_node_alerts(session_factory=world.sessions, cipher=FakeCipher(), pool=pool, now=now))


def test_offline_confirmation_retry_delivery_and_recovery_timeline(world, api):
    _rule(world, "node_offline")
    _rule(world, "node_recovered")
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.commit()
    _tick(world, NOW)
    assert api.client.get("/api/v1/nodes/2/alerts").json()["items"] == []
    _tick(world, NOW + timedelta(minutes=1))
    pool = FakePool([False, True, True])
    assert _dispatch(world, pool, NOW + timedelta(minutes=1)) == 0
    with world.sessions() as db:
        delivery = db.scalars(select(NodeAlertDelivery)).one()
        assert delivery.status == "failed" and delivery.attempts == 1
        assert delivery.last_error == "provider_failed"
    assert _dispatch(world, pool, NOW + timedelta(seconds=90)) == 0
    assert len(pool.calls) == 1
    assert _dispatch(world, pool, NOW + timedelta(minutes=2)) == 1
    assert _dispatch(world, pool, NOW + timedelta(seconds=121)) == 0
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW + timedelta(seconds=130)
        db.commit()
    _tick(world, NOW + timedelta(minutes=3))
    assert _dispatch(world, pool, NOW + timedelta(minutes=3)) == 1
    timeline = api.client.get("/api/v1/nodes/2/alerts").json()["items"]
    assert len(timeline) == 1
    assert timeline[0]["status"] == "resolved"
    assert timeline[0]["notification_status"] == "sent"
    assert "恢复" in pool.calls[-1]["title"]


def test_resource_sustain_hysteresis_and_recovery_are_sample_based(world):
    for seconds in range(0, 301, 60):
        _sample(world, NOW + timedelta(seconds=seconds), 95)
    with world.sessions() as db:
        incident = db.scalars(select(NodeAlert).where(NodeAlert.kind == "cpu")).one()
        assert incident.status == "active"
    _sample(world, NOW + timedelta(seconds=360), 88)  # below trigger, above recovery
    _sample(world, NOW + timedelta(seconds=420), 82)
    _sample(world, NOW + timedelta(seconds=480), 82)
    with world.sessions() as db:
        assert db.scalars(select(NodeAlert).where(NodeAlert.kind == "cpu")).one().status == "active"
    _sample(world, NOW + timedelta(seconds=540), 82)
    with world.sessions() as db:
        assert db.scalars(select(NodeAlert).where(NodeAlert.kind == "cpu")).one().status == "resolved"


def test_resource_missing_or_repeated_samples_cannot_fake_five_minutes(world):
    _sample(world, NOW, 95)
    _tick(world, NOW + timedelta(seconds=60))
    _tick(world, NOW + timedelta(seconds=300))
    with world.sessions() as db:
        assert not db.scalars(select(NodeAlert).where(NodeAlert.kind == "cpu", NodeAlert.status == "active")).all()
    _sample(world, NOW + timedelta(seconds=360), 95)
    _sample(world, NOW + timedelta(seconds=600), 95)
    with world.sessions() as db:
        assert not db.scalars(select(NodeAlert).where(NodeAlert.kind == "cpu", NodeAlert.status == "active")).all()


@pytest.mark.parametrize("kind", ["cpu", "memory", "disk"])
def test_a_normal_30_second_sample_between_patrols_breaks_sustained_alert(world, kind):
    for index in range(11):
        now = NOW + timedelta(seconds=index * 30)
        high = index != 5  # t=150s, between minute patrols, briefly normal
        with world.sessions() as db:
            db.get(Node, 2).last_seen_at = now
            db.add(NodeMetric(
                node_id=2, ts=now,
                cpu_percent=95 if high and kind == "cpu" else 10,
                mem_used=950 if high and kind == "memory" else 100, mem_total=1000,
                disk_used=950 if high and kind == "disk" else 100, disk_total=1000,
            ))
            db.commit()
        if index % 2 == 0:
            _tick(world, now)
    with world.sessions() as db:
        current = db.scalars(select(NodeAlert).where(NodeAlert.kind == kind)).one()
        assert current.status == "pending"
        assert metrics._aware(current.started_at) == NOW + timedelta(seconds=180)


def test_metric_collection_interruption_has_a_recovery_event(world):
    _sample(world, NOW, 10)
    for seconds in (180, 240, 300, 360):
        with world.sessions() as db:
            db.get(Node, 2).last_seen_at = NOW + timedelta(seconds=seconds)
            db.commit()
        _tick(world, NOW + timedelta(seconds=seconds))
    with world.sessions() as db:
        assert db.scalars(select(NodeAlert).where(NodeAlert.kind == "metrics_stale")).one().status == "active"
    _sample(world, NOW + timedelta(seconds=390), 10)
    with world.sessions() as db:
        assert db.scalars(select(NodeAlert).where(NodeAlert.kind == "metrics_stale")).one().status == "resolved"


def test_each_channel_receipt_retries_only_unsent_delivery_and_late_rules_work(world):
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.commit()
    _tick(world, NOW)
    _tick(world, NOW + timedelta(minutes=1))
    with world.sessions() as db:
        assert alerts.list_node_alerts(db, 2).items[0].notification_status == "unconfigured"
    _rule(world, "node_offline", channel_id=1)
    _rule(world, "node_offline", channel_id=2)
    _tick(world, NOW + timedelta(minutes=2))
    pool = FakePool([True, False, True])
    assert _dispatch(world, pool, NOW + timedelta(minutes=2)) == 1
    with world.sessions() as db:
        assert alerts.list_node_alerts(db, 2).items[0].notification_status == "partial"
    assert _dispatch(world, pool, NOW + timedelta(minutes=3)) == 1
    assert len(pool.calls) == 3
    with world.sessions() as db:
        assert alerts.list_node_alerts(db, 2).items[0].notification_status == "sent"


def test_recovery_cancels_obsolete_failed_notification_before_retry(world):
    _rule(world, "node_offline")
    _rule(world, "node_recovered")
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.commit()
    _tick(world, NOW)
    _tick(world, NOW + timedelta(minutes=1))
    pool = FakePool([False, True])
    _dispatch(world, pool, NOW + timedelta(minutes=1))
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW + timedelta(seconds=90)
        db.commit()
    _tick(world, NOW + timedelta(minutes=2))
    assert _dispatch(world, pool, NOW + timedelta(minutes=2)) == 1
    assert len(pool.calls) == 2
    assert "恢复" in pool.calls[-1]["title"]
    with world.sessions() as db:
        receipts = {d.event: d.status for d in db.scalars(select(NodeAlertDelivery))}
        assert receipts == {"node_offline": "cancelled", "node_recovered": "sent"}


def test_delivery_history_survives_rule_deletion(world):
    rule_id = _rule(world, "node_offline")
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.commit()
    _tick(world, NOW)
    _tick(world, NOW + timedelta(minutes=1))
    assert _dispatch(world, FakePool(), NOW + timedelta(minutes=1)) == 1
    with world.sessions() as db:
        db.delete(db.get(NotificationRule, rule_id))
        db.commit()
    with world.sessions() as db:
        assert db.scalars(select(NodeAlertDelivery)).one().rule_id is None
        assert alerts.list_node_alerts(db, 2).items[0].notification_status == "sent"


def test_new_recovery_rule_does_not_replay_old_resolved_incidents(world):
    _rule(world, "node_recovered")
    with world.sessions() as db:
        db.add(NodeAlert(
            node_id=2, kind="offline", status="resolved", severity="critical",
            started_at=NOW - timedelta(minutes=20), activated_at=NOW - timedelta(minutes=19),
            resolved_at=NOW - timedelta(minutes=10), last_observed_at=NOW - timedelta(minutes=10),
            observations=2, resolution_reason="recovered",
        ))
        db.flush()
        alerts.ensure_deliveries(db, now=NOW)
        db.commit()
        assert not db.scalars(select(NodeAlertDelivery)).all()


def test_health_startup_grace_does_not_evaluate_or_send(world, monkeypatch):
    from app.tasks import node_health

    monkeypatch.setattr(node_health, "SessionLocal", lambda: pytest.fail("DB opened during startup grace"))
    monkeypatch.setattr(node_health, "_STARTED_MONOTONIC", node_health.time.monotonic())
    asyncio.run(node_health.node_health_job())


def test_alert_retention_removes_resolved_history_but_not_active_incident(world):
    with world.sessions() as db:
        for status, kind in (("resolved", "cpu"), ("active", "memory")):
            db.add(NodeAlert(
                node_id=2, kind=kind, status=status, severity="warning",
                started_at=NOW - timedelta(days=40), activated_at=NOW - timedelta(days=40),
                resolved_at=NOW - timedelta(days=35) if status == "resolved" else None,
                last_observed_at=NOW, observations=2,
            ))
        db.commit()
        assert alerts.purge_old_alerts(db, now=NOW) == 1
        db.commit()
        assert db.scalars(select(NodeAlert)).one().status == "active"
def test_notifications_release_sqlite_lock_and_do_not_throttle_other_nodes(world):
    _rule(world, "node_offline", interval=3600)
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.add(Node(id=3, slug="second-node", enabled=True, is_local=False, last_seen_at=NOW - timedelta(minutes=10)))
        db.commit()
    _tick(world, NOW)
    _tick(world, NOW + timedelta(minutes=1))

    def concurrent_heartbeat():
        # A different physical SQLite connection must be able to commit during
        # every provider await, including the second node's notification.
        with world.sessions() as db:
            node_service.update_heartbeat(db, 1, metadata={"during_notification": True})
            db.commit()

    pool = FakePool(before_send=concurrent_heartbeat)
    assert _dispatch(world, pool, NOW + timedelta(minutes=1)) == 2
    assert len(pool.calls) == 2


def _resource_notifications(world, node_ids=(2,)):
    _rule(world, "node_resource", interval=3600)
    with world.sessions() as db:
        for node_id in node_ids:
            if db.get(Node, node_id) is None:
                db.add(Node(id=node_id, slug=f"node-{node_id}", enabled=True, is_local=False, last_seen_at=NOW))
                db.flush()
            for kind in ("cpu", "memory", "disk"):
                db.add(NodeAlert(
                    node_id=node_id, kind=kind, status="active", severity="warning",
                    started_at=NOW - timedelta(minutes=5), activated_at=NOW,
                    last_observed_at=NOW, source_at=NOW, observations=10,
                    value=95, threshold=90,
                ))
        db.flush()
        alerts.ensure_deliveries(db, now=NOW)
        db.commit()


class YieldingPool(FakePool):
    """A real scheduling yield exposes sibling deliveries racing a receipt."""
    def __init__(self, results=None):
        super().__init__(results)
        self.in_flight = 0
        self.peak_in_flight = 0

    async def send(self, **kwargs):
        self.in_flight += 1
        self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0.01)
            return await super().send(**kwargs)
        finally:
            self.in_flight -= 1


def test_same_node_rule_sibling_alerts_obey_throttle_and_remain_pending(world):
    _resource_notifications(world)
    pool = YieldingPool()
    assert _dispatch(world, pool, NOW) == 1
    assert len(pool.calls) == 1
    with world.sessions() as db:
        receipts = list(db.scalars(select(NodeAlertDelivery).order_by(NodeAlertDelivery.id)))
        assert [receipt.status for receipt in receipts] == ["sent", "pending", "pending"]
        assert [receipt.attempts for receipt in receipts] == [1, 0, 0]
        assert all(metrics._aware(receipt.next_attempt_at) == NOW + timedelta(hours=1) for receipt in receipts[1:])
    assert _dispatch(world, pool, NOW + timedelta(seconds=3599)) == 0
    assert _dispatch(world, pool, NOW + timedelta(hours=1)) == 1
    assert _dispatch(world, pool, NOW + timedelta(hours=2)) == 1
    assert len(pool.calls) == 3


def test_same_rule_preserves_cross_node_concurrency(world):
    _resource_notifications(world, node_ids=(2, 3))
    pool = YieldingPool()
    assert _dispatch(world, pool, NOW) == 2
    assert len(pool.calls) == 2
    assert pool.peak_in_flight == 2
    with world.sessions() as db:
        receipts = list(db.scalars(select(NodeAlertDelivery)))
        assert sum(receipt.status == "sent" for receipt in receipts) == 2
        assert sum(receipt.status == "pending" for receipt in receipts) == 4


def test_failed_sibling_delivery_is_not_marked_sent_by_throttle(world):
    _resource_notifications(world)
    pool = YieldingPool([False, True, True])
    assert _dispatch(world, pool, NOW) == 1
    with world.sessions() as db:
        receipts = list(db.scalars(select(NodeAlertDelivery).order_by(NodeAlertDelivery.id)))
        assert [receipt.status for receipt in receipts] == ["failed", "sent", "pending"]
    assert _dispatch(world, pool, NOW + timedelta(minutes=1)) == 0
    assert len(pool.calls) == 2
    assert _dispatch(world, pool, NOW + timedelta(hours=1)) == 1
    with world.sessions() as db:
        receipts = list(db.scalars(select(NodeAlertDelivery).order_by(NodeAlertDelivery.id)))
        assert [receipt.status for receipt in receipts] == ["sent", "sent", "pending"]
        assert receipts[0].attempts == 2


def test_disabled_nodes_do_not_leave_active_faults_or_send_pending_alerts(world):
    _rule(world, "node_offline")
    with world.sessions() as db:
        db.get(Node, 2).last_seen_at = NOW - timedelta(minutes=10)
        db.commit()
    _tick(world, NOW)
    _tick(world, NOW + timedelta(minutes=1))
    with world.sessions() as db:
        db.get(Node, 2).enabled = False
        db.commit()
    _tick(world, NOW + timedelta(minutes=2))
    pool = FakePool()
    assert _dispatch(world, pool, NOW + timedelta(minutes=2)) == 0
    with world.sessions() as db:
        assert not db.scalars(select(NodeAlert).where(NodeAlert.status == "active")).all()
        assert db.scalars(select(NodeAlertDelivery)).one().status == "cancelled"


@pytest.mark.parametrize("event_name", sorted(alerts.NODE_EVENTS))
def test_all_node_event_default_templates_render_without_emoji(event_name):
    title, body = templates.render_node_notification(None, templates.build_sample_context(event_name))
    assert title and body
    assert not any(ord(char) >= 0x1F000 for char in title + body)

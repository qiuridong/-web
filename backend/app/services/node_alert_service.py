"""Node-only health transitions, timeline and delivery receipts.

No network calls and no commits live here. The existing minute scheduler evaluates
small, durable incidents in one short transaction. Notification IO runs afterwards.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.models.node import Node
from app.db.models.node_alert import NodeAlert, NodeAlertDelivery
from app.db.models.node_metric import NodeMetric
from app.db.models.notification import NotificationChannel, NotificationRule
from app.schemas.node_metric import NodeAlertResponse, NodeAlertSummary
from app.services.node_telemetry import (
    METRIC_STALE_AFTER_SEC,
    clamp_percent,
    compute_monitor_state,
    ensure_utc_aware,
    latest_metric_row,
)

OFFLINE_THRESHOLD_SEC = 300
OFFLINE_CONFIRMATIONS = 2
RESOURCE_THRESHOLD = 90.0
RESOURCE_RECOVERY_THRESHOLD = 85.0
RESOURCE_SUSTAIN_SEC = 300
RESOURCE_RECOVERY_SEC = 120
ALERT_RETENTION_DAYS = 30
DELIVERY_RETENTION_HOURS = 24

TITLES = {
    "offline": "节点离线",
    "metrics_stale": "资源采集持续中断",
    "cpu": "CPU 持续高占用",
    "memory": "内存持续高占用",
    "disk": "根分区空间持续紧张",
}
EVENTS = {
    "offline": ("node_offline", "node_recovered"),
    "metrics_stale": ("node_metrics", "node_metrics_ok"),
    "cpu": ("node_resource", "node_normal"),
    "memory": ("node_resource", "node_normal"),
    "disk": ("node_resource", "node_normal"),
}
NODE_EVENTS = frozenset(event for events in EVENTS.values() for event in events)


def _now() -> datetime:
    return datetime.now(UTC)


def _new(
    db: Session, node_id: int, kind: str, now: datetime, source: datetime,
    value: float | None, threshold: float,
) -> NodeAlert:
    alert = NodeAlert(
        node_id=node_id, kind=kind, status="pending",
        severity="critical" if kind == "offline" else "warning",
        started_at=now, last_observed_at=now, source_at=source,
        observations=1, value=value, threshold=threshold,
    )
    db.add(alert)
    return alert


def _resolve(db: Session, alert: NodeAlert, now: datetime, *, reason: str = "recovered") -> None:
    if alert.status == "pending":
        db.delete(alert)
        return
    alert.status = "resolved"
    alert.resolved_at = now
    alert.resolution_reason = reason
    alert.recovery_since = None
    # Do not send an obsolete failure after it has already recovered.
    for delivery in db.scalars(select(NodeAlertDelivery).where(
        NodeAlertDelivery.alert_id == alert.id,
        NodeAlertDelivery.status.in_(("pending", "failed")),
    )):
        delivery.status = "cancelled"


def _activate(alert: NodeAlert, now: datetime) -> None:
    alert.status = "active"
    alert.activated_at = now


def _offline(db: Session, node: Node, current: NodeAlert | None, now: datetime) -> None:
    last_seen = ensure_utc_aware(node.last_seen_at)
    if node.is_local or last_seen is None:
        if current is not None:
            _resolve(db, current, now)
        return
    silent = max(0.0, (now - last_seen).total_seconds())
    # A successful heartbeat resets confirmation even if the scheduler did not
    # happen to evaluate the short recovered interval between two outages.
    if current is not None and ensure_utc_aware(current.source_at) != last_seen:
        _resolve(db, current, last_seen)
        current = None
    if silent <= OFFLINE_THRESHOLD_SEC:
        if current is not None:
            _resolve(db, current, now)
        return
    if current is None:
        _new(db, node.id, "offline", now, last_seen, silent, OFFLINE_THRESHOLD_SEC)
        return
    if (ensure_utc_aware(current.last_observed_at) or now) < now:
        current.observations += 1
    current.last_observed_at = now
    current.value = silent
    if current.status == "pending" and current.observations >= OFFLINE_CONFIRMATIONS:
        _activate(current, now)


def _metric_value(row: NodeMetric, kind: str) -> float | None:
    if kind == "cpu":
        return row.cpu_percent
    if kind == "memory":
        return clamp_percent(row.mem_used, row.mem_total)
    return clamp_percent(row.disk_used, row.disk_total)


def _continuous_since(rows: list[NodeMetric], kind: str, *, recovering: bool) -> datetime | None:
    """Read every stored 30s sample, not just the minute patrol's last point."""
    since = None
    following = None
    for row in reversed(rows):
        sample_at = ensure_utc_aware(row.ts)
        value = _metric_value(row, kind)
        matches = value is not None and (
            value <= RESOURCE_RECOVERY_THRESHOLD if recovering else value >= RESOURCE_THRESHOLD
        )
        if not matches or sample_at is None:
            break
        if following is not None and (following - sample_at).total_seconds() > METRIC_STALE_AFTER_SEC:
            break
        since, following = sample_at, sample_at
    return since


def _sample_signal(
    db: Session, node: Node, current: NodeAlert | None, kind: str,
    value: float | None, sample_at: datetime | None, now: datetime,
    *, high_since: datetime | None, low_since: datetime | None,
) -> None:
    """Five-minute sustained high readings, two-minute recovery and hysteresis.

    Null readings, counter gaps and intervening 30s readings break continuity.
    Missing data never falsely resolves an existing incident to zero.
    """
    if value is None or sample_at is None:
        if current is not None and current.status == "pending":
            db.delete(current)
        return
    if current is None:
        if high_since is None:
            return
        current = _new(db, node.id, kind, now, sample_at, value, RESOURCE_THRESHOLD)
        current.started_at = high_since
    else:
        previous_sample = ensure_utc_aware(current.source_at)
        if previous_sample is not None and sample_at <= previous_sample:
            return
        current.source_at = sample_at
        current.last_observed_at = now
        current.value = value
        current.observations += 1
    if current.status == "pending":
        if high_since is None:
            db.delete(current)
        else:
            current.started_at = high_since
            if (sample_at - high_since).total_seconds() >= RESOURCE_SUSTAIN_SEC:
                _activate(current, now)
    elif low_since is not None:
        current.recovery_since = max(low_since, ensure_utc_aware(current.activated_at) or low_since)
        if (sample_at - (ensure_utc_aware(current.recovery_since) or sample_at)).total_seconds() >= RESOURCE_RECOVERY_SEC:
            _resolve(db, current, now)
    else:
        current.recovery_since = None


def _metrics_stale(
    db: Session, node: Node, current: NodeAlert | None, state: dict[str, Any], now: datetime,
) -> None:
    supported = state["capabilities"].metrics
    if supported is not True or state["connection_state"] != "online":
        # Offline has its own incident. Do not report collection as restored.
        if current is not None and current.status == "pending":
            db.delete(current)
        return
    source = state["last_sample_at"] or ensure_utc_aware(node.created_at) or now
    age = (now - source).total_seconds()
    if age <= METRIC_STALE_AFTER_SEC and state["last_sample_at"] is not None:
        if current is not None:
            _resolve(db, current, now)
        return
    if current is None:
        _new(db, node.id, "metrics_stale", now, source, age, METRIC_STALE_AFTER_SEC)
        return
    if ensure_utc_aware(current.source_at) != source:
        _resolve(db, current, now)
        _new(db, node.id, "metrics_stale", now, source, age, METRIC_STALE_AFTER_SEC)
        return
    current.value = age
    current.last_observed_at = now
    if current.status == "pending" and (now - (ensure_utc_aware(current.started_at) or now)).total_seconds() >= 180:
        _activate(current, now)


def evaluate_nodes(db: Session, *, now: datetime | None = None) -> None:
    now = now or _now()
    nodes = list(db.scalars(select(Node).order_by(Node.id)))
    open_alerts = list(db.scalars(select(NodeAlert).where(NodeAlert.status.in_(("pending", "active")))))
    by_node = {(alert.node_id, alert.kind): alert for alert in open_alerts}
    for node in nodes:
        if not node.enabled:
            for alert in open_alerts:
                if alert.node_id == node.id:
                    _resolve(db, alert, now, reason="disabled")
            continue
        _offline(db, node, by_node.get((node.id, "offline")), now)
        latest = latest_metric_row(db, node.id)
        state = compute_monitor_state(node, latest, now=now)
        _metrics_stale(db, node, by_node.get((node.id, "metrics_stale")), state, now)
        recent_samples = list(db.scalars(select(NodeMetric).where(
            NodeMetric.node_id == node.id,
            NodeMetric.ts >= now - timedelta(seconds=RESOURCE_SUSTAIN_SEC + METRIC_STALE_AFTER_SEC),
            NodeMetric.ts <= now,
        ).order_by(NodeMetric.ts, NodeMetric.id)))
        values = {
            "cpu": latest.cpu_percent if latest is not None else None,
            "memory": clamp_percent(latest.mem_used, latest.mem_total) if latest is not None else None,
            "disk": clamp_percent(latest.disk_used, latest.disk_total) if latest is not None else None,
        }
        for kind, value in values.items():
            fresh = (
                state["last_sample_at"] is not None
                and (state["sample_age_sec"] or 0) <= METRIC_STALE_AFTER_SEC
                and state["capabilities"].metrics is not False
                and state["connection_state"] == "online"
            )
            _sample_signal(
                db, node, by_node.get((node.id, kind)), kind,
                value if fresh else None, state["last_sample_at"] if fresh else None, now,
                high_since=_continuous_since(recent_samples, kind, recovering=False) if fresh else None,
                low_since=_continuous_since(recent_samples, kind, recovering=True) if fresh else None,
            )
    db.flush()


def event_for(alert: NodeAlert) -> str:
    return EVENTS[alert.kind][1 if alert.status == "resolved" else 0]


def ensure_deliveries(db: Session, *, now: datetime | None = None) -> None:
    """Materialize only notification intents for current, confirmed incidents."""
    now = now or _now()
    cutoff = now - timedelta(hours=DELIVERY_RETENTION_HOURS)
    rules = list(db.scalars(select(NotificationRule).join(NotificationChannel).where(
        NotificationRule.enabled.is_(True), NotificationRule.scope == "global",
        NotificationRule.event.in_(NODE_EVENTS), NotificationChannel.enabled.is_(True),
    )))
    alerts = list(db.scalars(select(NodeAlert).join(Node).where(
        Node.enabled.is_(True), NodeAlert.status.in_(("active", "resolved")),
    )))
    existing = {(d.alert_id, d.rule_id, d.event): d for d in db.scalars(select(NodeAlertDelivery))}
    for alert in alerts:
        if alert.resolution_reason == "disabled":
            continue
        # New rules can cover an ongoing incident, not replay yesterday's recovery.
        # Recovery intents already materialized below may retry for 24 hours.
        if alert.status == "resolved" and (ensure_utc_aware(alert.resolved_at) or now) < now - timedelta(minutes=2):
            continue
        event = event_for(alert)
        for rule in rules:
            key = (alert.id, rule.id, event)
            if rule.event == event and key not in existing:
                delivery = NodeAlertDelivery(
                    alert_id=alert.id, rule_id=rule.id, event=event,
                    status="pending", attempts=0, next_attempt_at=now,
                )
                db.add(delivery)
                existing[key] = delivery
            elif rule.event == event and existing[key].status == "cancelled":
                existing[key].status = "pending"
                existing[key].next_attempt_at = now
                existing[key].attempts = 0
    # A resolved incident's failure phase is never sent later; expired recovery
    # attempts also stop rather than delivering a misleading day-old event.
    db.flush()
    for delivery in db.scalars(select(NodeAlertDelivery).where(NodeAlertDelivery.status.in_(("pending", "failed")))):
        alert = db.get(NodeAlert, delivery.alert_id)
        if alert is None or delivery.event != event_for(alert) or (
            alert.resolved_at is not None and (ensure_utc_aware(alert.resolved_at) or now) < cutoff
        ):
            delivery.status = "cancelled"


def delivery_status(deliveries: list[NodeAlertDelivery]) -> str:
    meaningful = deliveries
    if not meaningful:
        return "unconfigured"
    sent = sum(d.status == "sent" for d in meaningful)
    if sent == len(meaningful):
        return "sent"
    if sent:
        return "partial"
    return "failed" if any(d.status in {"failed", "cancelled"} for d in meaningful) else "pending"


def summary(alert: NodeAlert, deliveries: list[NodeAlertDelivery], now: datetime) -> NodeAlertSummary:
    start = ensure_utc_aware(alert.started_at) or now
    end = ensure_utc_aware(alert.resolved_at)
    return NodeAlertSummary(
        id=alert.id, node_id=alert.node_id, kind=alert.kind,
        title=TITLES[alert.kind], severity=alert.severity, status=alert.status,
        started_at=start, resolved_at=end,
        duration_sec=max(0.0, ((end or now) - start).total_seconds()),
        value=alert.value, threshold=alert.threshold,
        notification_status=delivery_status([d for d in deliveries if d.event == event_for(alert)]),
    )


def active_alerts_by_node(
    db: Session, *, now: datetime | None = None
) -> dict[int, list[NodeAlertSummary]]:
    alerts = list(db.scalars(select(NodeAlert).join(Node).where(
        NodeAlert.status == "active", Node.enabled.is_(True),
    ).order_by(NodeAlert.id)))
    deliveries = list(db.scalars(select(NodeAlertDelivery).where(NodeAlertDelivery.alert_id.in_([a.id for a in alerts])))) if alerts else []
    out: dict[int, list[NodeAlertSummary]] = {}
    eval_now = now or _now()
    for alert in alerts:
        out.setdefault(alert.node_id, []).append(summary(alert, [d for d in deliveries if d.alert_id == alert.id], eval_now))
    return out


def list_node_alerts(db: Session, node_id: int, *, limit: int = 20) -> NodeAlertResponse:
    query = select(NodeAlert).where(NodeAlert.node_id == node_id, NodeAlert.status.in_(("active", "resolved")))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    alerts = list(db.scalars(query.order_by(NodeAlert.id.desc()).limit(max(1, min(limit, 100)))))
    deliveries = list(db.scalars(select(NodeAlertDelivery).where(NodeAlertDelivery.alert_id.in_([a.id for a in alerts])))) if alerts else []
    now = _now()
    return NodeAlertResponse(
        items=[summary(a, [d for d in deliveries if d.alert_id == a.id], now) for a in alerts],
        total=total, server_time=now,
    )


def purge_old_alerts(db: Session, *, now: datetime | None = None) -> int:
    cutoff = (now or _now()) - timedelta(days=ALERT_RETENTION_DAYS)
    result = db.execute(delete(NodeAlert).where(NodeAlert.status == "resolved", NodeAlert.resolved_at < cutoff))
    return int(result.rowcount or 0)

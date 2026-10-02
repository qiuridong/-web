"""Minute node health patrol: short DB transitions, then bounded notification IO.

The existing single-worker scheduler remains the only evaluator. Startup grace and
offline confirmation are preserved. Monitor incidents live separately from agent
metadata and business runs; no notification network await holds a SQLite writer.
"""
from __future__ import annotations

import time

from loguru import logger

from app.db.session import SessionLocal
from app.notifications import dispatcher as _dispatcher
from app.services.node_alert_service import (
    OFFLINE_CONFIRMATIONS,
    OFFLINE_THRESHOLD_SEC,
    ensure_deliveries,
    evaluate_nodes,
)

STARTUP_GRACE_SEC = 300
_STARTED_MONOTONIC = time.monotonic()
__all__ = ("OFFLINE_CONFIRMATIONS", "OFFLINE_THRESHOLD_SEC", "STARTUP_GRACE_SEC", "node_health_job")


async def node_health_job() -> None:
    if time.monotonic() - _STARTED_MONOTONIC < STARTUP_GRACE_SEC:
        return
    try:
        with SessionLocal() as db:
            evaluate_nodes(db)
            ensure_deliveries(db)
            db.commit()
    except Exception as exc:
        logger.warning("node_health 状态评估失败: {}", type(exc).__name__)
        return
    try:
        await _dispatcher.dispatch_node_alerts(session_factory=SessionLocal)
    except Exception as exc:
        # Durable receipts are retried by the next patrol after bounded backoff.
        logger.warning("node_health 通知阶段失败: {}", type(exc).__name__)

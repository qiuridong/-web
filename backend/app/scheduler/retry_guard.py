"""A newer root execution supersedes an older retry chain for the same instance.

Check both before creating a retry run and immediately before an Agent claims
a queued retry. Manual/scheduled/API/relay executions each own their retry
chain; a newer root is the latest execution intent, even while pending.
Never interrupt an already running job or rewrite an existing terminal result.
"""

from __future__ import annotations

from datetime import UTC, datetime
import math

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.run import Run


def retry_obsolete_reason(db: Session, instance_id: int, parent_run_id: int | None) -> str | None:
    if parent_run_id is None:
        return "retry_parent_missing"
    parent = db.get(Run, parent_run_id)
    if parent is None or parent.instance_id != instance_id:
        return "retry_parent_invalid"
    if parent.status not in {"failure", "error", "timeout"}:
        return "retry_parent_not_failed"
    root = parent
    visited = set()
    while root.trigger_type == "retry":
        if root.id in visited or len(visited) >= 100 or not root.parent_run_id:
            return "retry_chain_invalid"
        visited.add(root.id)
        root = db.get(Run, root.parent_run_id)
        if root is None or root.instance_id != instance_id:
            return "retry_chain_invalid"
    newer_root = db.scalar(
        select(Run.id).where(
            Run.instance_id == instance_id,
            Run.id > root.id,
            Run.trigger_type != "retry",
        ).order_by(Run.id.desc()).limit(1)
    )
    if newer_root is not None:
        return f"superseded_by_run:{newer_root}"
    newer_success = db.scalar(
        select(Run.id).where(
            Run.instance_id == instance_id,
            Run.id > parent.id,
            Run.status == "success",
        ).order_by(Run.id.desc()).limit(1)
    )
    if newer_success is not None:
        return f"already_succeeded_by_run:{newer_success}"
    return None


def cancel_obsolete_retry(run: Run, reason: str) -> None:
    """Only cancel a queued row; leave instance latest result/counters untouched."""
    if run.status != "pending" or run.trigger_type != "retry":
        raise ValueError("only a pending retry may be superseded")
    run.status = "cancelled"
    run.finished_at = datetime.now(UTC)
    run.duration_ms = 0
    run.result_message = f"旧重试已被后续任务替代, 未执行: {reason}"


def recoverable_retries(db: Session) -> list[dict[str, int]]:
    """Only restore recorded intentions, never infer a retry from old failures.

    A child run proves dispatch already happened (including cancelled/running),
    so a crash must not cause it to be executed a second time.
    """
    plans = []
    now = datetime.now(UTC)
    for parent in db.scalars(select(Run).where(Run.retry_at.is_not(None))).all():
        reason = retry_obsolete_reason(db, parent.instance_id, parent.id)
        child = db.scalar(select(Run.id).where(Run.parent_run_id == parent.id).limit(1))
        if reason or child is not None or not parent.retry_attempt:
            parent.retry_at = None
            parent.retry_attempt = None
            continue
        due = parent.retry_at
        if due.tzinfo is None:
            due = due.replace(tzinfo=UTC)
        plans.append({
            "instance_id": parent.instance_id, "parent_run_id": parent.id,
            "next_attempt": parent.retry_attempt,
            "delay_sec": max(1, math.ceil((due - now).total_seconds())),
        })
    db.commit()
    return plans

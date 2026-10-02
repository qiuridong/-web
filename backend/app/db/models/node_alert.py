"""Small durable monitor incidents and per-rule delivery receipts.

These records are separate from agent-writable metadata and business runs. The
minute health job owns transitions; network delivery never holds their DB lock.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NodeAlert(Base):
    __tablename__ = "node_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="warning")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_reason: Mapped[str | None] = mapped_column(String(32))
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observations: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    value: Mapped[float | None] = mapped_column(Float)
    threshold: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (
        Index("ix_node_alerts_node_status", "node_id", "status"),
        Index("ix_node_alerts_resolved_at", "resolved_at"),
    )


class NodeAlertDelivery(Base):
    __tablename__ = "node_alert_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("node_alerts.id", ondelete="CASCADE"), nullable=False)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("notification_rules.id", ondelete="SET NULL"))
    event: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Only stable error codes; never persist provider errors containing URLs/tokens.
    last_error: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        UniqueConstraint("alert_id", "rule_id", "event", name="uq_node_alert_delivery"),
        Index("ix_node_alert_deliveries_due", "status", "next_attempt_at"),
    )

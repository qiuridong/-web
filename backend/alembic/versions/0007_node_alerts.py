"""Durable node monitor incidents and notification delivery receipts.

Revision ID: 0007_node_alerts
Revises: 0006_retry_intent
"""
import sqlalchemy as sa

from alembic import op

revision = "0007_node_alerts"
down_revision = "0006_retry_intent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "node_alerts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("resolution_reason", sa.String(32)),
        sa.Column("last_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_at", sa.DateTime(timezone=True)),
        sa.Column("recovery_since", sa.DateTime(timezone=True)),
        sa.Column("observations", sa.Integer(), nullable=False),
        sa.Column("value", sa.Float()),
        sa.Column("threshold", sa.Float()),
    )
    op.create_index("ix_node_alerts_node_status", "node_alerts", ["node_id", "status"])
    op.create_index("ix_node_alerts_resolved_at", "node_alerts", ["resolved_at"])
    op.create_table(
        "node_alert_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("alert_id", sa.Integer(), sa.ForeignKey("node_alerts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.Integer(), sa.ForeignKey("notification_rules.id", ondelete="SET NULL")),
        sa.Column("event", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(64)),
        sa.UniqueConstraint("alert_id", "rule_id", "event", name="uq_node_alert_delivery"),
    )
    op.create_index("ix_node_alert_deliveries_due", "node_alert_deliveries", ["status", "next_attempt_at"])


def downgrade() -> None:
    op.drop_table("node_alert_deliveries")
    op.drop_table("node_alerts")

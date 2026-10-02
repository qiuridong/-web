"""Persist cancellation intent and idempotent Agent result receipts."""
import sqlalchemy as sa
from alembic import op

revision = "0008_run_receipts"
down_revision = "0007_node_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("nodes", sa.Column("auth_token_legacy_hash", sa.String(128)))
    op.execute("UPDATE nodes SET auth_token_legacy_hash = auth_token_hash WHERE auth_token_hash LIKE '$2%'")
    op.create_index("ix_nodes_auth_token_hash", "nodes", ["auth_token_hash"])
    op.add_column("runs", sa.Column("cancel_requested_at", sa.DateTime(timezone=True)))
    op.add_column("runs", sa.Column("result_received_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE runs SET result_received_at = COALESCE(finished_at, started_at) "
               "WHERE status IN ('success', 'failure', 'error', 'timeout', 'cancelled')")


def downgrade() -> None:
    missing = op.get_bind().execute(sa.text(
        "SELECT id FROM nodes WHERE auth_token_hash LIKE 'sha256:%' AND auth_token_legacy_hash IS NULL LIMIT 1"
    )).first()
    if missing:
        raise RuntimeError("Cannot downgrade: a node has no legacy credential verifier; preserve the database and rotate its token first")
    op.execute("UPDATE nodes SET auth_token_hash = auth_token_legacy_hash WHERE auth_token_hash LIKE 'sha256:%'")
    op.drop_index("ix_nodes_auth_token_hash", table_name="nodes")
    with op.batch_alter_table("nodes") as batch:
        batch.drop_column("auth_token_legacy_hash")
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("result_received_at")
        batch.drop_column("cancel_requested_at")

"""Persist explicit retry intentions without replaying historical failures."""
from alembic import op
import sqlalchemy as sa

revision = "0006_retry_intent"
down_revision = "0005_node_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("runs", sa.Column("retry_attempt", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("retry_attempt")
        batch.drop_column("retry_at")

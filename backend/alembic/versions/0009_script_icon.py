"""Cache each script's own SVG icon so the UI can render branded icon tiles."""
import sqlalchemy as sa
from alembic import op

revision = "0009_script_icon"
down_revision = "0008_run_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 旧行保持 NULL,下一次扫描(启动扫描或手动扫描)自动补齐。
    op.add_column("scripts", sa.Column("icon_svg", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scripts") as batch:
        batch.drop_column("icon_svg")

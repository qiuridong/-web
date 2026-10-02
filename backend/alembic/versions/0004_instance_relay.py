"""instances 表加接力(故障转移)4 字段

Revision ID: 0004_instance_relay
Revises: 0003_pending_actions
Create Date: 2026-08-08

设计稿:`进度/变更/2026-08-08-实例节点接力故障转移.md`

背景
----
同一脚本在 A/B 两台 VPS 各建一个**完全独立**的实例(各自的 cookie/账密 ——
JM 这类站点 cookie 与出口 IP 强绑定,不能共用)。平时只启用 A;A 所在节点掉线
时让 B 临时"代班"接着签到,A 恢复后 B 自动回到禁用态。

变更
----
``instances`` 表加 4 列:

1. ``relay_enabled BOOLEAN NOT NULL DEFAULT 0``
   - 本实例作为**主**:所在节点不可用时允许接力到备用实例
2. ``relay_target_instance_id INTEGER NULL``
   - 用户显式指定的备用实例(同脚本、不同节点);FK → instances.id SET NULL
3. ``relay_active_since DATETIME NULL``
   - 非 NULL = 本实例作为**备用**正在代班(起始时刻)
   - 调度判定改为 ``enabled OR relay_active_since IS NOT NULL``
4. ``relay_source_instance_id INTEGER NULL``
   - 代班替谁(反向指针,用于节点恢复后的回收判定 + UI 展示)

**不改 ``enabled``** —— 它是用户意图,代班走独立一轴,保持实例隔离语义。

存量数据
--------
全部默认 relay 关闭(``relay_enabled=0``、三个指针/时间 NULL),行为与升级前
完全一致 —— 接力是纯 opt-in。

downgrade
---------
- 删上述 4 列(SQLite 用 batch_alter_table)
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0004_instance_relay"
down_revision: str | None = "0003_pending_actions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """加 4 列 relay 字段(自引用 FK 在 SQLite batch 模式下不建约束,仅存 id)。"""
    with op.batch_alter_table("instances") as batch_op:
        batch_op.add_column(
            sa.Column(
                "relay_enabled",
                sa.Boolean(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column(
                "relay_target_instance_id",
                sa.Integer(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "relay_active_since",
                sa.DateTime(timezone=True),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "relay_source_instance_id",
                sa.Integer(),
                nullable=True,
            )
        )


def downgrade() -> None:
    """删 4 列(SQLite 用 batch)。"""
    with op.batch_alter_table("instances") as batch_op:
        batch_op.drop_column("relay_source_instance_id")
        batch_op.drop_column("relay_active_since")
        batch_op.drop_column("relay_target_instance_id")
        batch_op.drop_column("relay_enabled")

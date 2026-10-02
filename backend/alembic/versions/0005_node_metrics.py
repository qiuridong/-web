"""add node_metrics table (节点资源指标时序,支撑 /monitor 页)

Revision ID: 0005_node_metrics
Revises: 0004_instance_relay
Create Date: 2026-08-25

背景:新增 `/monitor` 节点监控页(Komari 风格资源大盘)。
模型说明见 ``app/db/models/node_metric.py``,采集口径见
``app/services/host_metrics.py``。

变更:
1. 新建 ``node_metrics`` 表 —— 每节点每 30s 一行采样
2. 复合索引 ``ix_node_metrics_node_ts (node_id, ts)`` —— 唯一查询形态是
   "按节点取时间窗",单列索引无意义

要点:
- 字节字段一律 **BigInteger**:40GB 磁盘 = 4.3e10 已超 int32,网卡累计字节更大。
  SQLite 的 INTEGER 本身 64 位,但类型声明必须正确,否则换 Postgres 会溢出。
- 除 ``node_id`` / ``ts`` 外**全部 nullable**:非 Linux 读不到 /proc、
  旧版 agent(<1.2.0)不上报 metrics、CPU 首帧无基线 —— 都是正常情况,
  不能因为缺字段就拒收整行。
- FK ``ondelete=CASCADE``:删节点连带删指标(SQLite 需 PRAGMA foreign_keys=ON,
  本项目已在 db/session.py 开启;清理任务另有孤儿行兜底)。

downgrade:直接删表(纯监控数据,无业务依赖,不需要保留)。
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0005_node_metrics"
down_revision: str | None = "0004_instance_relay"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_metrics",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("node_id", sa.Integer(), nullable=False),
        sa.Column(
            "ts",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        # CPU / 负载
        sa.Column("cpu_percent", sa.Float(), nullable=True),
        sa.Column("load1", sa.Float(), nullable=True),
        sa.Column("load5", sa.Float(), nullable=True),
        sa.Column("load15", sa.Float(), nullable=True),
        # 内存 / swap(byte)
        sa.Column("mem_used", sa.BigInteger(), nullable=True),
        sa.Column("mem_total", sa.BigInteger(), nullable=True),
        sa.Column("swap_used", sa.BigInteger(), nullable=True),
        sa.Column("swap_total", sa.BigInteger(), nullable=True),
        # 磁盘(byte)
        sa.Column("disk_used", sa.BigInteger(), nullable=True),
        sa.Column("disk_total", sa.BigInteger(), nullable=True),
        # 网络累计字节(速率查询侧做差)
        sa.Column("net_rx_bytes", sa.BigInteger(), nullable=True),
        sa.Column("net_tx_bytes", sa.BigInteger(), nullable=True),
        # 其它
        sa.Column("uptime_sec", sa.Float(), nullable=True),
        sa.Column("process_count", sa.Integer(), nullable=True),
        sa.Column("tcp_count", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["nodes.id"],
            name="fk_node_metrics_node_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_node_metrics_node_ts",
        "node_metrics",
        ["node_id", "ts"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_node_metrics_node_ts", table_name="node_metrics")
    op.drop_table("node_metrics")

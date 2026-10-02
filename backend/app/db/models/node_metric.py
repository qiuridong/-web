"""节点资源指标时序表 — ``node_metrics``。

2026-08-25 新增,支撑 `/monitor` 节点监控页(Komari 风格资源大盘)。

数据来源
--------
- **远程节点**:agent 每 30s 一次心跳(``POST /agent/heartbeat``)携带
  ``metrics``,由 ``node_service.record_metrics()`` 落一行。
- **本地节点**(``is_local=1``,主面板容器自己):没有 agent,由
  ``app/tasks/node_metrics_sampler.py`` 每 30s 读自己的 ``/proc`` 落一行。

两端采集口径共享同一份逻辑说明,见 ``app/services/host_metrics.py``。

设计要点
--------
- **累计值存原样,速率查询时算。** ``net_rx_bytes`` / ``net_tx_bytes`` 是网卡
  自启动以来的累计字节数,直接存;上下行速率由相邻两点做差得出(见
  ``node_service.build_metric_series``)。这样重启导致计数器归零时,查询侧能
  识别"负增长"并跳过该点,而不会把归零当成一次几百 GB 的负向尖峰。
- **允许字段为 NULL。** 非 Linux 平台读不到 ``/proc``、老版本 agent(< 1.2.0)
  完全不上报 metrics、CPU 首次采样没有基线 —— 这些都是正常情况,不能因此
  拒收整行。前端对 NULL 显示"不可用"。
- **保留期 24 小时**(``METRIC_RETENTION_HOURS``),由
  ``app/tasks/cleanup_node_metrics.py`` 每小时清理。30s 一个点 × 24h ≈ 2880
  行/节点,量级很小,故不做降采样存储 —— 只在**查询时**按桶聚合。
- 复合索引 ``(node_id, ts)`` 是唯一的查询形态(按节点取时间窗),
  单列索引没有意义。

关系
----
``node_id`` → ``nodes.id``,``ondelete="CASCADE"``:节点删掉指标一起走。
注意 SQLite 需要 ``PRAGMA foreign_keys=ON`` 才真正级联(本项目在
``db/session.py`` 里已开),清理任务也会兜底删孤儿行。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class NodeMetric(Base):
    """节点资源指标的一次采样。"""

    __tablename__ = "node_metrics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    node_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("nodes.id", ondelete="CASCADE"),
        nullable=False,
    )
    # 采样时刻(服务端落库时间,不信 agent 的本地钟 —— VPS 时钟漂移常见)
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # ---- CPU / 负载 ----
    cpu_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    load1: Mapped[float | None] = mapped_column(Float, nullable=True)
    load5: Mapped[float | None] = mapped_column(Float, nullable=True)
    load15: Mapped[float | None] = mapped_column(Float, nullable=True)

    # ---- 内存 / swap(byte)----
    mem_used: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mem_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    swap_used: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    swap_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # ---- 磁盘(byte,只统计 /)----
    disk_used: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    disk_total: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # ---- 网络累计字节(byte,速率查询侧做差)----
    # 必须 BigInteger:40GB 磁盘 = 4.3e10 已超 int32(2.1e9),网卡累计字节更是轻松上 TB。
    # SQLite 的 INTEGER 本身是 64 位所以 Integer 也能存,但语义错误、换 Postgres 会溢出。
    net_rx_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    net_tx_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # ---- 其它 ----
    uptime_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    process_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tcp_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        # 唯一的查询形态:按节点取时间窗 → 复合索引
        Index("ix_node_metrics_node_ts", "node_id", "ts"),
    )

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return (
            f"<NodeMetric node_id={self.node_id} ts={self.ts} "
            f"cpu={self.cpu_percent}>"
        )

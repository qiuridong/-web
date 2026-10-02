"""节点资源指标 schemas — Pydantic v2。

支撑 `/monitor` 节点监控页(2026-08-25)。模型见
``app/db/models/node_metric.py``,采集口径见 ``app/services/host_metrics.py``。

模型清单
--------
- ``AgentMetricsPayload``  agent 心跳携带的一次采样(agent >= 1.2.0)
- ``NodeMetricLatest``     某节点"当前值"(含查询侧算出的上下行速率)
- ``NodeMonitorItem``      /monitor 列表单项 = 节点身份 + online + 当前值
- ``NodeMonitorResponse``  /monitor 列表响应
- ``NodeMetricSeries``     历史曲线(按桶聚合后的等长数组)

兼容性约定
----------
``AgentMetricsPayload`` 用 ``extra="ignore"`` 而**不是** ``forbid``:
agent 是独立分发的单文件,现网可能比后端新。若用 forbid,新 agent 多上报一个
字段就会让整个心跳 422 → ``last_seen_at`` 不再更新 → 面板误报节点离线。
忽略未知字段可以让 agent 先行升级而不打挂后端。

(反方向已经有坑:``AgentHeartbeatRequest`` 本身是 forbid,所以**新 agent 上报
metrics 之前必须先升级后端**,否则同样 422。部署顺序:后端 → agent。)
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ============================================================
# agent 上报
# ============================================================
class AgentMetricsPayload(BaseModel):
    """agent 一次资源采样。**全部字段可选** —— 缺项是正常情况:

    - 非 Linux(开发机)读不到 ``/proc``
    - CPU 占用率首帧没有差值基线
    - 容器里 swap / loadavg 可能不可读
    """

    model_config = ConfigDict(extra="ignore")

    cpu_percent: float | None = None
    load1: float | None = None
    load5: float | None = None
    load15: float | None = None

    mem_used: int | None = None
    mem_total: int | None = None
    swap_used: int | None = None
    swap_total: int | None = None

    disk_used: int | None = None
    disk_total: int | None = None

    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None

    uptime_sec: float | None = None
    process_count: int | None = None
    tcp_count: int | None = None

    @field_validator("cpu_percent", "load1", "load5", "load15", "uptime_sec", mode="before")
    @classmethod
    def _finite_float(cls, v: Any) -> float | None:
        """A broken optional sample must not invalidate a healthy heartbeat."""
        if v is None or isinstance(v, bool):
            return None
        try:
            value = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return value if math.isfinite(value) and value >= 0 else None

    @field_validator("cpu_percent")
    @classmethod
    def _clamp_cpu(cls, v: float | None) -> float | None:
        """夹到 0~100。agent 侧已经夹过一次,这里防被篡改/异常值污染图表。"""
        if v is None:
            return None
        return max(0.0, min(100.0, v))

    @field_validator(
        "mem_used",
        "mem_total",
        "swap_used",
        "swap_total",
        "disk_used",
        "disk_total",
        "net_rx_bytes",
        "net_tx_bytes",
        "process_count",
        "tcp_count",
        mode="before",
    )
    @classmethod
    def _reject_negative(cls, v: Any) -> int | None:
        """Keep integer samples inside SQLite's signed 64-bit range."""
        if v is None or isinstance(v, bool):
            return None
        try:
            value = int(v)
            if isinstance(v, float) and v != value:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        return value if 0 <= value <= 2**63 - 1 else None

    @field_validator("process_count", "tcp_count")
    @classmethod
    def _count_range(cls, v: int | None) -> int | None:
        return v if v is None or v <= 2**31 - 1 else None


class NodeMetricCapabilities(BaseModel):
    metrics: bool | None = None
    schema_version: int | None = None
    sample_interval_sec: int = 30


class NodeAlertSummary(BaseModel):
    id: int
    node_id: int
    kind: Literal["offline", "metrics_stale", "cpu", "memory", "disk"]
    title: str
    severity: Literal["warning", "critical"]
    status: Literal["active", "resolved"]
    started_at: datetime
    resolved_at: datetime | None = None
    duration_sec: float
    value: float | None = None
    threshold: float | None = None
    notification_status: Literal["pending", "sent", "partial", "failed", "unconfigured"]


class NodeAlertResponse(BaseModel):
    items: list[NodeAlertSummary]
    total: int
    server_time: datetime


# ============================================================
# /monitor 响应
# ============================================================
class NodeMetricLatest(BaseModel):
    """某节点最近一次采样 + 查询侧派生量。"""

    model_config = ConfigDict(extra="forbid")

    ts: datetime

    cpu_percent: float | None = None
    load1: float | None = None
    load5: float | None = None
    load15: float | None = None

    mem_used: int | None = None
    mem_total: int | None = None
    swap_used: int | None = None
    swap_total: int | None = None
    disk_used: int | None = None
    disk_total: int | None = None

    # 累计值(用于"本次统计周期总流量")
    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None
    # 派生:相邻两点做差得到的瞬时速率(byte/s);只有一个点时为 None
    net_rx_rate: float | None = None
    net_tx_rate: float | None = None

    uptime_sec: float | None = None
    process_count: int | None = None
    tcp_count: int | None = None


class NodeMonitorItem(BaseModel):
    """/monitor 列表单项。"""

    model_config = ConfigDict(extra="forbid")

    id: int
    slug: str
    name: str | None = None
    is_local: bool
    enabled: bool
    online: bool
    last_seen_at: datetime | None = None
    version: str | None = None
    # 从 nodes.metadata_json 摘出来的展示字段
    os: str | None = None
    hostname: str | None = None
    # 最近一次采样;从未采到过则为 None(如旧版 agent 未升级)
    latest: NodeMetricLatest | None = None

    # 该节点是否支持指标上报。False = agent 版本过低或平台不支持,
    # 前端据此显示"需升级 agent"而不是"0%"(后者会被误读成机器空闲)
    metrics_supported: bool = False
    connection_state: Literal["online", "offline", "disabled", "pending"] = "pending"
    metric_status: Literal["fresh", "stale", "pending", "unsupported", "error"] = "pending"
    last_sample_at: datetime | None = None
    sample_age_sec: float | None = None
    metric_reason: str | None = None
    capabilities: NodeMetricCapabilities = Field(default_factory=NodeMetricCapabilities)
    collection_scope: Literal["host", "container", "mixed", "unsupported", "unknown"] = "unknown"
    collection_scope_detail: str = "采集范围尚未上报"
    active_alerts: list[NodeAlertSummary] = Field(default_factory=list)


class NodeMonitorResponse(BaseModel):
    """``GET /nodes/monitor`` 响应。"""

    model_config = ConfigDict(extra="forbid")

    items: list[NodeMonitorItem]
    total: int
    server_time: datetime
    retention_hours: int = 24
    sample_interval_sec: int = 30
    stale_after_sec: int = 120


class NodeMetricSeries(BaseModel):
    """``GET /nodes/{id}/metrics`` 响应 —— 等长数组,方便前端直接喂图表。

    所有数组长度一致且与 ``ts`` 对齐;缺失点为 null(前端断线而非补零 ——
    补零会画出一条假的"跌到 0"曲线,看起来像宕机)。
    """

    model_config = ConfigDict(extra="forbid")

    node_id: int
    hours: int
    # 桶的起始时刻(ISO),等距
    ts: list[datetime] = Field(default_factory=list)

    cpu_percent: list[float | None] = Field(default_factory=list)
    mem_percent: list[float | None] = Field(default_factory=list)
    disk_percent: list[float | None] = Field(default_factory=list)
    load1: list[float | None] = Field(default_factory=list)
    # byte/s
    net_rx_rate: list[float | None] = Field(default_factory=list)
    net_tx_rate: list[float | None] = Field(default_factory=list)

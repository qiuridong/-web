"""节点资源指标读写服务 — 支撑 `/monitor` 页(2026-08-25)。

公开函数
--------
- ``record_metrics(db, node_id, payload)``  心跳/本地采样落一行
- ``build_monitor_items(db)``               /monitor 列表:节点 + online + 当前值
- ``build_metric_series(db, node_id, hours, buckets)``  历史曲线(按桶聚合)
- ``purge_old_metrics(db, hours)``          保留期清理(给定时任务用)

为什么速率在读侧算,而不是写侧存
--------------------------------
``net_rx_bytes`` / ``net_tx_bytes`` 存的是网卡累计值。写侧算速率需要"上一次
采样"做差,但心跳可能丢、agent 可能重启(计数器归零)、节点可能离线几小时后
回来 —— 这些情况下写侧算出来的速率是垃圾,而且**存进去就没法修**。

读侧算的好处:相邻两点做差时能顺手识别异常并降级为 null:
- 差值为负 → 计数器归零(agent 重启 / 网卡重置)→ 该点速率不可用
- 时间间隔过大(> ``MAX_RATE_GAP_SEC``)→ 中间有空洞,平均速率没有意义
两种情况都返回 None,让前端断线,而不是画出一根假尖峰或假的"跌到 0"。

聚合策略
--------
24h × 30s = 2880 行/节点,直接全量取出在 Python 里聚合。**刻意不写 SQL
窗口函数**:计数器归零判定和空洞判定用 SQL 表达既晦涩又难测,而这个数据量
(几千行、个位数节点)在 Python 里跑毫秒级。等节点数上百再考虑下推。
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models.node import Node
from app.db.models.node_metric import NodeMetric
from app.schemas.node_metric import (
    AgentMetricsPayload,
    NodeMetricLatest,
    NodeMetricSeries,
    NodeMonitorItem,
)
from app.services.node_alert_service import active_alerts_by_node
from app.services.node_service import is_node_online
from app.services.node_telemetry import (
    METRIC_STALE_AFTER_SEC,
    clamp_percent,
    compute_monitor_state,
    ensure_utc_aware,
    latest_metric_row,
    parse_node_metadata,
)

# 相邻两点间隔超过这个值就不算速率(默认心跳 30s,给 4 倍容忍)
MAX_RATE_GAP_SEC = 120.0
# 指标保留期
METRIC_RETENTION_HOURS = 24
# 历史曲线默认桶数(24h / 288 = 5 分钟一个桶)
DEFAULT_BUCKETS = 288
# 未指定桶数时桶宽不低于 1 分钟:1h 套用 288 桶会得到 12.5s 的桶,比 30s 采样还窄,
# 每个样本都被空桶隔开,断线策略下整条曲线画不出来。
MIN_DEFAULT_BUCKET_SEC = 60


def default_buckets(hours: int) -> int:
    """桶宽不低于 1 分钟、最多 288 桶:1h→60,6h 与 24h→288。"""
    return max(12, min(DEFAULT_BUCKETS, hours * 3600 // MIN_DEFAULT_BUCKET_SEC))

# Accepted sample fields; freshness is separate from heartbeat connection state.
_METRIC_FIELDS = (
    "cpu_percent",
    "load1",
    "load5",
    "load15",
    "mem_used",
    "mem_total",
    "swap_used",
    "swap_total",
    "disk_used",
    "disk_total",
    "net_rx_bytes",
    "net_tx_bytes",
    "uptime_sec",
    "process_count",
    "tcp_count",
)


def _utcnow() -> datetime:
    return datetime.now(UTC)

_aware = ensure_utc_aware

# ============================================================
# 写
# ============================================================
def record_metrics(
    db: Session,
    node_id: int,
    payload: AgentMetricsPayload | dict[str, Any],
) -> NodeMetric | None:
    """落一行采样。全字段皆空则**不写**(避免旧 agent 制造无意义空行)。

    :returns: 写入的行;整行无有效数据时返回 None
    """
    # Local collectors and remote agents share the same finite/range validation.
    data = AgentMetricsPayload.model_validate(payload).model_dump()
    # 只保留本表认识的字段,忽略 agent 多发的
    row_kwargs = {k: data.get(k) for k in _METRIC_FIELDS}
    if all(v is None for v in row_kwargs.values()):
        return None

    row = NodeMetric(node_id=node_id, ts=_utcnow(), **row_kwargs)
    db.add(row)
    db.flush()
    return row


def purge_old_metrics(db: Session, hours: int = METRIC_RETENTION_HOURS) -> int:
    """删除保留期外的指标行。:returns: 删除条数"""
    cutoff = _utcnow() - timedelta(hours=hours)
    result = db.execute(delete(NodeMetric).where(NodeMetric.ts < cutoff))
    return int(result.rowcount or 0)


# ============================================================
# 读 — 速率派生
# ============================================================
def _rate(
    cur_bytes: int | None,
    prev_bytes: int | None,
    cur_ts: datetime | None,
    prev_ts: datetime | None,
) -> float | None:
    """累计字节做差算 byte/s。异常一律返回 None(见模块头说明)。"""
    if cur_bytes is None or prev_bytes is None:
        return None
    cur_ts, prev_ts = ensure_utc_aware(cur_ts), ensure_utc_aware(prev_ts)
    if cur_ts is None or prev_ts is None:
        return None
    elapsed = (cur_ts - prev_ts).total_seconds()
    if elapsed <= 0 or elapsed > MAX_RATE_GAP_SEC:
        # 间隔为 0/负(重复采样)或存在空洞 → 平均速率无意义
        return None
    delta = cur_bytes - prev_bytes
    if delta < 0:
        # 计数器归零:agent 重启或网卡重置
        return None
    return round(delta / elapsed, 2)


_percent = clamp_percent

# ============================================================
# 读 — /monitor 列表
# ============================================================
def build_monitor_items(db: Session) -> list[NodeMonitorItem]:
    """所有节点 + online + 最近一次采样(含派生速率)。

    实现说明:对每个节点单独取最近 2 行(算速率需要前一个点)。这是 N+1,
    但节点数是个位数量级(本项目现网 2 个),且每次 LIMIT 2 走
    ``ix_node_metrics_node_ts`` 索引 —— 比为了省查询去写窗口函数划算得多。
    """
    nodes = list(db.scalars(select(Node).order_by(Node.id)).all())
    now = _utcnow()
    active_alerts = active_alerts_by_node(db, now=now)
    items: list[NodeMonitorItem] = []

    for node in nodes:
        recent = list(
            db.scalars(
                select(NodeMetric)
                .where(NodeMetric.node_id == node.id)
                .order_by(NodeMetric.ts.desc(), NodeMetric.id.desc())
                .limit(2)
            ).all()
        )
        latest_row = recent[0] if recent else None
        prev_row = recent[1] if len(recent) > 1 else None

        latest: NodeMetricLatest | None = None
        if latest_row is not None:
            latest = NodeMetricLatest(
                ts=ensure_utc_aware(latest_row.ts) or _utcnow(),
                cpu_percent=latest_row.cpu_percent,
                load1=latest_row.load1,
                load5=latest_row.load5,
                load15=latest_row.load15,
                mem_used=latest_row.mem_used,
                mem_total=latest_row.mem_total,
                swap_used=latest_row.swap_used,
                swap_total=latest_row.swap_total,
                disk_used=latest_row.disk_used,
                disk_total=latest_row.disk_total,
                net_rx_bytes=latest_row.net_rx_bytes,
                net_tx_bytes=latest_row.net_tx_bytes,
                net_rx_rate=_rate(
                    latest_row.net_rx_bytes,
                    prev_row.net_rx_bytes if prev_row else None,
                    latest_row.ts,
                    prev_row.ts if prev_row else None,
                ),
                net_tx_rate=_rate(
                    latest_row.net_tx_bytes,
                    prev_row.net_tx_bytes if prev_row else None,
                    latest_row.ts,
                    prev_row.ts if prev_row else None,
                ),
                uptime_sec=latest_row.uptime_sec,
                process_count=latest_row.process_count,
                tcp_count=latest_row.tcp_count,
            )

        meta = parse_node_metadata(node)
        telemetry = monitor_state(node, latest_row, now=now)
        if latest is not None and (
            telemetry["metric_status"] in {"stale", "pending", "unsupported"}
            or (telemetry["sample_age_sec"] or 0) > METRIC_STALE_AFTER_SEC
        ):
            # A last observation is useful; a stale rate is not a current rate.
            latest.net_rx_rate = None
            latest.net_tx_rate = None
        items.append(
            NodeMonitorItem(
                id=node.id,
                slug=node.slug,
                name=node.name,
                is_local=node.is_local,
                enabled=node.enabled,
                online=is_node_online(node),
                last_seen_at=ensure_utc_aware(node.last_seen_at),
                version=node.version,
                os=meta.get("os") if isinstance(meta.get("os"), str) else None,
                hostname=meta.get("hostname") if isinstance(meta.get("hostname"), str) else None,
                latest=latest,
                metrics_supported=telemetry["capabilities"].metrics is True,
                active_alerts=active_alerts.get(node.id, []),
                **telemetry,
            )
        )
    return items


def monitor_state(
    node: Node, latest: NodeMetric | None, *, now: datetime | None = None
) -> dict[str, Any]:
    """连接状态、采集能力与样本新鲜度独立评估（支持测试替换 _utcnow）。"""
    return compute_monitor_state(node, latest, now=now or _utcnow())

# ============================================================
# 读 — 历史曲线
# ============================================================
def _mean(vals: Iterable[float | None]) -> float | None:
    nums = [v for v in vals if v is not None]
    if not nums:
        return None
    return round(sum(nums) / len(nums), 2)


def build_metric_series(
    db: Session,
    node_id: int,
    *,
    hours: int = METRIC_RETENTION_HOURS,
    buckets: int | None = None,
) -> NodeMetricSeries:
    """把原始采样按等距时间桶聚合成等长数组。

    - 桶内均值(cpu / mem% / disk% / load1 / 速率)
    - **空桶为 null,不补零** —— 补零会画出一条假的"跌到 0"曲线,
      看起来像宕机;null 让前端断线,如实表达"这段没数据"
    - 未指定桶数时按范围取默认值(见 ``default_buckets``)
    """
    hours = max(1, min(hours, METRIC_RETENTION_HOURS))
    buckets = max(12, min(default_buckets(hours) if buckets is None else buckets, 1440))

    now = _utcnow()
    start = now - timedelta(hours=hours)
    bucket_sec = (hours * 3600) / buckets

    rows = list(
        db.scalars(
            select(NodeMetric)
            .where(NodeMetric.node_id == node_id, NodeMetric.ts >= start, NodeMetric.ts <= now)
            .order_by(NodeMetric.ts.asc(), NodeMetric.id.asc())
        ).all()
    )

    # 先在原始序列上算逐点速率(需要相邻点,聚合之后就算不出来了)
    rx_rates: list[float | None] = [None] * len(rows)
    tx_rates: list[float | None] = [None] * len(rows)
    # A valid predecessor just before the window is still the correct baseline
    # for its first sample; excluding it creates an artificial missing rate.
    if rows:
        previous = db.scalars(select(NodeMetric).where(
            NodeMetric.node_id == node_id, NodeMetric.ts < start,
        ).order_by(NodeMetric.ts.desc(), NodeMetric.id.desc()).limit(1)).first()
        if previous is not None:
            rx_rates[0] = _rate(rows[0].net_rx_bytes, previous.net_rx_bytes, rows[0].ts, previous.ts)
            tx_rates[0] = _rate(rows[0].net_tx_bytes, previous.net_tx_bytes, rows[0].ts, previous.ts)
    for i in range(1, len(rows)):
        cur, prev = rows[i], rows[i - 1]
        rx_rates[i] = _rate(cur.net_rx_bytes, prev.net_rx_bytes, cur.ts, prev.ts)
        tx_rates[i] = _rate(cur.net_tx_bytes, prev.net_tx_bytes, cur.ts, prev.ts)

    # 分桶
    grouped: list[list[int]] = [[] for _ in range(buckets)]
    for idx, row in enumerate(rows):
        ts = ensure_utc_aware(row.ts)
        if ts is None:
            continue
        offset = (ts - start).total_seconds()
        b = int(offset // bucket_sec)
        if 0 <= b < buckets:
            grouped[b].append(idx)

    series = NodeMetricSeries(node_id=node_id, hours=hours)
    for b in range(buckets):
        series.ts.append(start + timedelta(seconds=bucket_sec * b))
        members = grouped[b]
        if not members:
            series.cpu_percent.append(None)
            series.mem_percent.append(None)
            series.disk_percent.append(None)
            series.load1.append(None)
            series.net_rx_rate.append(None)
            series.net_tx_rate.append(None)
            continue

        series.cpu_percent.append(_mean(rows[i].cpu_percent for i in members))
        series.mem_percent.append(
            _mean(clamp_percent(rows[i].mem_used, rows[i].mem_total) for i in members)
        )
        series.disk_percent.append(
            _mean(clamp_percent(rows[i].disk_used, rows[i].disk_total) for i in members)
        )
        series.load1.append(_mean(rows[i].load1 for i in members))
        series.net_rx_rate.append(_mean(rx_rates[i] for i in members))
        series.net_tx_rate.append(_mean(tx_rates[i] for i in members))

    return series



__all__: Sequence[str] = (
    "DEFAULT_BUCKETS",
    "METRIC_RETENTION_HOURS",
    "build_metric_series",
    "build_monitor_items",
    "default_buckets",
    "latest_metric_row",
    "purge_old_metrics",
    "record_metrics",
)

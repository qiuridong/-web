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

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models.node import Node
from app.db.models.node_metric import NodeMetric
from app.schemas.node_metric import (
    AgentMetricsPayload,
    NodeMetricLatest,
    NodeMetricCapabilities,
    NodeMetricSeries,
    NodeMonitorItem,
)
from app.services.node_service import is_node_online

# 相邻两点间隔超过这个值就不算速率(默认心跳 30s,给 4 倍容忍)
MAX_RATE_GAP_SEC = 120.0
METRIC_STALE_AFTER_SEC = 120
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
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite 取回的 DateTime 可能丢 tzinfo,统一补成 UTC 再比较。"""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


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
    cur_ts, prev_ts = _aware(cur_ts), _aware(prev_ts)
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


def _percent(used: int | None, total: int | None) -> float | None:
    if used is None or total is None or total <= 0:
        return None
    return round(max(0.0, min(100.0, used / total * 100.0)), 2)


# ============================================================
# 读 — /monitor 列表
# ============================================================
def build_monitor_items(db: Session) -> list[NodeMonitorItem]:
    """所有节点 + online + 最近一次采样(含派生速率)。

    实现说明:对每个节点单独取最近 2 行(算速率需要前一个点)。这是 N+1,
    但节点数是个位数量级(本项目现网 2 个),且每次 LIMIT 2 走
    ``ix_node_metrics_node_ts`` 索引 —— 比为了省查询去写窗口函数划算得多。
    """
    from app.services.node_alert_service import active_alerts_by_node

    nodes = list(db.scalars(select(Node).order_by(Node.id)).all())
    active_alerts = active_alerts_by_node(db)
    now = _utcnow()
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
                ts=_aware(latest_row.ts) or _utcnow(),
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

        meta = _node_metadata(node)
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
                last_seen_at=_aware(node.last_seen_at),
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
    """Connection, capability and freshness are deliberately independent axes."""
    now = now or _utcnow()
    meta = _node_metadata(node)
    info = meta.get("monitoring")
    info = info if isinstance(info, dict) else {}
    if node.is_local:
        from app.services.host_metrics import collection_info

        info = collection_info()
    supported = info.get("metrics_supported")
    supported = supported if isinstance(supported, bool) else None
    if supported is None and (latest is not None or meta.get("_metrics_seen") is True):
        supported = True
    platform = meta.get("platform")
    if supported is None and isinstance(platform, str) and platform != "linux":
        supported = False
    schema_version = info.get("schema_version")
    interval = info.get("sample_interval_sec", 30)
    capabilities = NodeMetricCapabilities(
        metrics=supported,
        schema_version=schema_version if type(schema_version) is int and schema_version > 0 else None,
        sample_interval_sec=interval if type(interval) is int and 5 <= interval <= 3600 else 30,
    )
    if not node.enabled:
        connection = "disabled"
    elif node.is_local:
        connection = "online"
    elif node.last_seen_at is None:
        connection = "pending"
    else:
        connection = "online" if (now - _aware(node.last_seen_at)).total_seconds() < 150 else "offline"
    sample_at = _aware(latest.ts) if latest is not None else None
    if sample_at is None and isinstance(meta.get("_metrics_sample_at"), str):
        try:
            sample_at = _aware(datetime.fromisoformat(meta["_metrics_sample_at"]))
        except ValueError:
            pass
    age = max(0.0, (now - sample_at).total_seconds()) if sample_at is not None else None
    error = meta.get("_metrics_error")
    collector_error = info.get("collection_error")
    if supported is False:
        status, reason = "unsupported", "此运行平台未提供 Linux 资源采集能力"
    elif error or collector_error:
        status, reason = "error", "最近一次指标采集或保存失败；心跳独立保持"
    elif sample_at is None:
        status, reason = "pending", "等待首次有效采样；尚不能确定采集能力" if supported is None else "等待首次有效采样"
    elif age is not None and age > METRIC_STALE_AFTER_SEC:
        status, reason = "stale", "采样已超过新鲜度窗口，以下仅为最后一次观测值"
        if latest is None:
            reason = "原始样本记录已清理且最近采样已陈旧，等待新的有效采样"
    elif latest is None:
        status, reason = "pending", "最近样本记录已清理，等待新的有效采样"
    else:
        status, reason = "fresh", None
    scope = info.get("collection_scope", "unknown")
    if not isinstance(scope, str) or scope not in {"host", "container", "mixed", "unsupported", "unknown"}:
        scope = "unknown"
    detail = info.get("collection_scope_detail")
    if not isinstance(detail, str) or not detail:
        detail = "采集范围尚未上报；升级 Agent 后可获得明确口径"
    return {
        "connection_state": connection,
        "metric_status": status,
        "last_sample_at": sample_at,
        "sample_age_sec": round(age, 1) if age is not None else None,
        "metric_reason": reason,
        "capabilities": capabilities,
        "collection_scope": scope,
        "collection_scope_detail": detail[:512],
    }


def _node_metadata(node: Node) -> dict[str, Any]:
    import json  # noqa: PLC0415 - 仅此处需要

    if not node.metadata_json:
        return {}
    try:
        parsed = json.loads(node.metadata_json)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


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
        ts = _aware(row.ts)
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
            _mean(_percent(rows[i].mem_used, rows[i].mem_total) for i in members)
        )
        series.disk_percent.append(
            _mean(_percent(rows[i].disk_used, rows[i].disk_total) for i in members)
        )
        series.load1.append(_mean(rows[i].load1 for i in members))
        series.net_rx_rate.append(_mean(rx_rates[i] for i in members))
        series.net_tx_rate.append(_mean(tx_rates[i] for i in members))

    return series


def latest_metric_row(db: Session, node_id: int) -> NodeMetric | None:
    """某节点最近一行采样(给测试/内部用)。"""
    return db.scalars(
        select(NodeMetric)
        .where(NodeMetric.node_id == node_id)
        .order_by(NodeMetric.ts.desc(), NodeMetric.id.desc())
        .limit(1)
    ).first()


__all__: Sequence[str] = (
    "record_metrics",
    "purge_old_metrics",
    "build_monitor_items",
    "build_metric_series",
    "default_buckets",
    "latest_metric_row",
    "METRIC_RETENTION_HOURS",
    "DEFAULT_BUCKETS",
)

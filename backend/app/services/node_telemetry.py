"""节点监控基础遥测与新鲜度计算公开原语。

职责边界
--------
本模块仅依赖 ORM 模型、Schema 与主机采集信息，供 ``node_metric_service``、
``node_alert_service`` 及 ``notifications.dispatcher`` 单向共享公开函数，
消除服务间循环依赖与跨模块导入私有下划线符号的耦合。
"""
from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.node import Node
from app.db.models.node_metric import NodeMetric
from app.schemas.node_metric import NodeMetricCapabilities

#: 指标新鲜度窗口(秒)：默认 30s 心跳周期的 4 倍容忍窗口
METRIC_STALE_AFTER_SEC = 120


def ensure_utc_aware(dt: datetime | None) -> datetime | None:
    """SQLite 取回的 DateTime 可能丢失 tzinfo，统一补齐为 UTC 再做时间差计算。"""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def clamp_percent(used: int | None, total: int | None) -> float | None:
    """计算百分比并裁剪到 [0, 100]，保留两位小数。"""
    if used is None or total is None or total <= 0:
        return None
    return round(max(0.0, min(100.0, used / total * 100.0)), 2)


def parse_node_metadata(node: Node) -> dict[str, Any]:
    """安全反序列化节点 ``metadata_json``，异常或非字典类型一律返回空字典。"""
    if not node.metadata_json:
        return {}
    try:
        parsed = json.loads(node.metadata_json)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def latest_metric_row(db: Session, node_id: int) -> NodeMetric | None:
    """查询指定节点的最近一条资源指标采样行。"""
    return db.scalars(
        select(NodeMetric)
        .where(NodeMetric.node_id == node_id)
        .order_by(NodeMetric.ts.desc(), NodeMetric.id.desc())
        .limit(1)
    ).first()


def compute_monitor_state(
    node: Node, latest: NodeMetric | None, *, now: datetime
) -> dict[str, Any]:
    """计算节点的连接状态、采集能力与样本新鲜度三个正交维度。"""
    meta = parse_node_metadata(node)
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
        seen = ensure_utc_aware(node.last_seen_at)
        connection = (
            "online"
            if seen is not None and (now - seen).total_seconds() < 150
            else "offline"
        )
    sample_at = ensure_utc_aware(latest.ts) if latest is not None else None
    if sample_at is None and isinstance(meta.get("_metrics_sample_at"), str):
        with contextlib.suppress(ValueError):
            sample_at = ensure_utc_aware(datetime.fromisoformat(meta["_metrics_sample_at"]))
    age = max(0.0, (now - sample_at).total_seconds()) if sample_at is not None else None
    error = meta.get("_metrics_error")
    collector_error = info.get("collection_error")
    if supported is False:
        status, reason = "unsupported", "此运行平台未提供 Linux 资源采集能力"
    elif error or collector_error:
        status, reason = "error", "最近一次指标采集或保存失败；心跳独立保持"
    elif sample_at is None:
        status, reason = (
            "pending",
            "等待首次有效采样；尚不能确定采集能力" if supported is None else "等待首次有效采样",
        )
    elif age is not None and age > METRIC_STALE_AFTER_SEC:
        status, reason = "stale", "采样已超过新鲜度窗口，以下仅为最后一次观测值"
        if latest is None:
            reason = "原始样本记录已清理且最近采样已陈旧，等待新的有效采样"
    elif latest is None:
        status, reason = "pending", "最近样本记录已清理，等待新的有效采样"
    else:
        status, reason = "fresh", None
    scope = info.get("collection_scope", "unknown")
    if not isinstance(scope, str) or scope not in {
        "host",
        "container",
        "mixed",
        "unsupported",
        "unknown",
    }:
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

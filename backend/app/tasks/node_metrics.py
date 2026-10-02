"""本地节点指标采样 + 指标保留期清理(2026-08-25,支撑 /monitor 页)。

两个任务
--------
- ``node_metrics_sample_job()`` —— 每 30s 采集**主面板容器自己**的资源指标,
  写入 ``node_metrics``。远程节点由 agent 心跳上报,本地节点(``is_local=1``)
  没有 agent,只能面板自己采,否则 /monitor 上本地节点永远空白。
- ``node_metrics_cleanup_job()`` —— 每小时删保留期(24h)外的行。

为什么采样间隔要和心跳一致(30s)
--------------------------------
本地节点和远程节点画在同一张图上。如果本地 10s 一采、远程 30s 一采,
同一个 5 分钟桶里本地有 30 个样本、远程有 10 个,曲线平滑度肉眼可见地不同,
会让人以为远程节点"数据有缺失"。统一 30s 让两者口径完全一致。

CPU 首帧没有基线
----------------
``host_metrics.collect()`` 的 CPU 占用率靠两次 ``/proc/stat`` 差值,
**第一次调用必然返回 None**。所以进程启动后的第一个采样点 cpu 为空,
第二个点(30s 后)才有值 —— 这是预期行为,不是 bug。

容器内的口径(2026-08-26 上线实测校正)
--------------------------------------
面板跑在 Docker 里,``/proc`` 的**namespace 化程度按项而异** —— 不是笼统的
"都是宿主机的"。同机同时跑着 agent 节点 ``lax-as3-pocket``,两边数字一比就很清楚:

===============  ==================  ==============  ====================
项                容器(local)        宿主(agent)     是否 namespace 化
===============  ==================  ==============  ====================
cpu_percent      5.36%               5.34%           否 → 宿主机整机
mem_used/total   32.8%               32.8%           否 → 宿主机整机
uptime_sec       8.0d                8.0d            否 → 宿主机
process_count    **3**               **150**         **是**(PID ns)
tcp_count        **9**               **44**          **是**(net ns)
net_rx/tx_bytes  容器 eth0           宿主物理网卡     **是**(net ns)
disk_used/total  28.1%               28.1%           容器 rootfs,同一块盘
===============  ==================  ==============  ====================

所以 **local 节点的「进程数 / 连接数 / 网络流量」只反映面板容器自己**,
不是这台机器的全貌;CPU / 内存 / uptime / 磁盘才是整机口径。

同机既有 agent 节点时,**看整机请以 agent 节点那张卡为准**。若要让 local
也报整机进程与网络,得把宿主 ``/proc`` 以 ``/host/proc`` 只读挂进容器
(node_exporter 的常规做法)并改本模块去读它 —— 那要动
``docker-compose.install.yml`` 并重建 caddy/backend,故未做。
"""
from __future__ import annotations

from loguru import logger
from sqlalchemy import select

from app.db.models.node import Node
from app.db.session import SessionLocal
from app.services import host_metrics, node_metric_service, node_service


def sample_local_node_with_session(db) -> bool:
    """采一次本地节点指标并落库。:returns: 是否写入了行(全空则不写)"""
    local = db.scalars(select(Node).where(Node.is_local.is_(True))).first()
    if local is None:
        logger.debug("node_metrics_sample: 没有 is_local 节点,跳过")
        return False

    try:
        metrics = host_metrics.collect()
        with db.begin_nested():
            row = node_metric_service.record_metrics(db, local.id, metrics.as_dict())
        node_service.update_metric_receipt(
            local, observed=row is not None,
            sample_at=row.ts if row is not None else None,
            error=metrics.collection_error or (
                None if row is not None or not host_metrics.collection_info()["metrics_supported"] else "empty_sample"
            ),
        )
    except Exception as exc:  # noqa: BLE001
        node_service.update_metric_receipt(local, observed=False, error="collection_error")
        logger.warning("本地指标采集失败: {}", type(exc).__name__)
        return False
    return row is not None


def node_metrics_sample_job() -> None:
    """周期任务入口:采集本地节点指标。"""
    try:
        with SessionLocal() as db:
            sample_local_node_with_session(db)
            # Failure receipts also need to be visible to the monitor page.
            db.commit()
    except Exception as exc:  # noqa: BLE001
        # 采样失败绝不能让调度器抛出去 —— 它和签到执行共用一个 scheduler
        logger.warning("node_metrics_sample 失败(忽略): {}", exc)


def node_metrics_cleanup_job() -> None:
    """周期任务入口:清理保留期外的指标行。"""
    try:
        with SessionLocal() as db:
            deleted = node_metric_service.purge_old_metrics(db)
            from app.services.node_alert_service import purge_old_alerts

            purge_old_alerts(db)
            db.commit()
            if deleted:
                logger.info(
                    "node_metrics 清理完成:删除 {} 行(保留 {}h)",
                    deleted,
                    node_metric_service.METRIC_RETENTION_HOURS,
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("node_metrics_cleanup 失败(忽略): {}", exc)

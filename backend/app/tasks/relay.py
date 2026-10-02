"""实例接力巡检 — 主节点掉线时让备用实例代班,恢复后回收(2026-08-08)。

每 1 分钟跑一次,做两件事:

1. **激活**:扫所有 ``relay_enabled=True`` 且指定了备用实例的实例(主实例),
   若主实例所在节点不可用(掉线 / 被禁用)且备用实例所在节点可用 →
   把备用实例置为**代班态**并注册它自己的 cron job。
2. **回收**:扫所有代班中的实例,若它替的那个主实例的节点已恢复
   (或主实例被删 / 关掉了 relay 开关)→ 清除代班态,备用实例回到自身
   ``enabled`` 状态(通常是禁用)。

与派单时接力的分工
------------------
- **派单时接力**(:func:`app.scheduler.executor._try_relay`)负责"今天这次别漏签":
  主实例 cron 到点那一刻发现节点没了,当场把这次执行交给备用实例。
- **本任务**负责"掉线期间一直有人签":把备用实例的 cron job 挂起来,之后每天由它
  自己按 cron 跑;并在主节点恢复后收回。

启动宽限
--------
面板重启时所有 agent 心跳会短暂中断,``last_seen_at`` 瞬间显得陈旧。若此时立刻
评估,会把备用实例误唤醒。沿用 ``tasks/node_health.py`` 的做法:进程启动
``STARTUP_GRACE_SEC`` 内完全跳过评估。

去抖
----
节点可用性判定用 ``relay_service.RELAY_OFFLINE_THRESHOLD_SEC``(300s ≈ 漏 10 个
心跳),与掉线通知同一时间尺度。单纯的代班激活**不会执行任何脚本**(执行由 cron
驱动),加上执行侧的去重窗口,即便节点短暂抖动也不会造成双跑。
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from loguru import logger
from sqlalchemy import select

from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.session import SessionLocal
from app.services import relay_service

if TYPE_CHECKING:
    from app.scheduler.engine import SchedulerService


#: 面板进程启动后这段时间内完全跳过评估 —— 防面板自身重启造成误唤醒备用实例
STARTUP_GRACE_SEC = 300

#: 进程(模块导入)起点 —— relay 模块在 scheduler 启动时才被 import,≈ 进程启动时刻
_STARTED_MONOTONIC = time.monotonic()


async def relay_job() -> None:
    """每分钟被 APScheduler 调用(async — 激活时要 await 发通知)。

    自己取 scheduler 单例(与 ``engine._scheduled_job_runner`` 同款),
    这样 APScheduler 能识别它是 coroutine function 并正确 await。
    """
    try:
        uptime = time.monotonic() - _STARTED_MONOTONIC
        if uptime < STARTUP_GRACE_SEC:
            logger.debug(
                "relay: 启动宽限期内({:.0f}s < {}s),跳过本轮",
                uptime,
                STARTUP_GRACE_SEC,
            )
            return

        scheduler = _get_scheduler()
        await _evaluate_activations(scheduler)
        _evaluate_reclaims(scheduler)
    except Exception as exc:  # noqa: BLE001
        logger.warning("relay_job 失败: {}", exc)


def _get_scheduler() -> "SchedulerService | None":
    try:
        from app.deps import get_scheduler_service  # noqa: PLC0415

        return get_scheduler_service()
    except Exception as exc:  # noqa: BLE001
        logger.debug("relay: 取 scheduler 单例失败: {}", exc)
        return None


# ============================================================
# 激活
# ============================================================
async def _evaluate_activations(scheduler: "SchedulerService | None") -> None:
    """主节点不可用 → 激活备用实例代班。"""
    activated: list[tuple[int, int, str]] = []  # (primary_id, standby_id, node_slug)

    with SessionLocal() as db:
        primaries = list(
            db.scalars(
                select(Instance).where(
                    Instance.relay_enabled.is_(True),
                    Instance.relay_target_instance_id.is_not(None),
                    Instance.enabled.is_(True),
                )
            ).all()
        )
        for primary in primaries:
            # 主实例在 local 节点 → 面板自己在跑,谈不上掉线
            if primary.node_id is None or primary.node_id == 1:
                continue
            node = db.get(Node, primary.node_id)
            if relay_service.is_node_available(node):
                continue

            standby = relay_service.resolve_relay_target(db, primary)
            if standby is None:
                continue

            if relay_service.activate_relay(db, standby=standby, primary=primary):
                activated.append(
                    (primary.id, standby.id, node.slug if node else "?")
                )
        if activated:
            db.commit()

    # commit 之后再挂 cron job + 发通知(保证读到的是已落库的 relay 状态)
    for primary_id, standby_id, node_slug in activated:
        _sync_scheduler(scheduler, standby_id)
        await _notify(primary_id=primary_id, standby_id=standby_id, node_slug=node_slug)


# ============================================================
# 回收
# ============================================================
def _evaluate_reclaims(scheduler: "SchedulerService | None") -> None:
    """主节点恢复(或接力配置已撤销)→ 回收代班态。"""
    reclaimed: list[int] = []

    with SessionLocal() as db:
        for standby in relay_service.list_active_relays(db):
            source_id = standby.relay_source_instance_id
            primary = db.get(Instance, source_id) if source_id else None

            should_reclaim = False
            reason = ""
            if primary is None:
                should_reclaim = True
                reason = "主实例已不存在"
            elif not primary.relay_enabled:
                should_reclaim = True
                reason = "主实例已关闭接力开关"
            elif not primary.enabled:
                # 主实例被禁用 = 用户不再需要这个签到了 → 备用也没必要代班
                should_reclaim = True
                reason = "主实例已被禁用"
            elif primary.relay_target_instance_id != standby.id:
                should_reclaim = True
                reason = "主实例已改用别的备用实例"
            else:
                node = (
                    db.get(Node, primary.node_id)
                    if primary.node_id and primary.node_id != 1
                    else None
                )
                if primary.node_id is None or primary.node_id == 1:
                    should_reclaim = True
                    reason = "主实例已迁到本地节点"
                elif relay_service.is_node_available(node):
                    should_reclaim = True
                    reason = f"主实例节点 {node.slug if node else '?'} 已恢复"

            if should_reclaim and relay_service.deactivate_relay(db, standby):
                logger.info(
                    "relay: 回收代班 instance.{}({!r}) — {}",
                    standby.id,
                    standby.name,
                    reason,
                )
                reclaimed.append(standby.id)
        if reclaimed:
            db.commit()

    for standby_id in reclaimed:
        _sync_scheduler(scheduler, standby_id)


# ============================================================
# 辅助
# ============================================================
def _sync_scheduler(
    scheduler: "SchedulerService | None", instance_id: int
) -> None:
    """代班状态变化后同步 scheduler(挂上 / 摘除备用实例的 cron job)。"""
    if scheduler is None:
        return
    try:
        with SessionLocal() as db:
            inst = db.get(Instance, instance_id)
            if inst is not None:
                scheduler.register(inst)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "relay: scheduler.register 失败 instance={} err={}", instance_id, exc
        )


async def _notify(*, primary_id: int, standby_id: int, node_slug: str) -> None:
    """复用 executor 的接力通知入口(内部已做全异常兜底)。"""
    try:
        from app.scheduler.executor import (  # noqa: PLC0415
            _dispatch_relay_notification,
        )

        await _dispatch_relay_notification(
            primary_id=primary_id, standby_id=standby_id, node_slug=node_slug
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("relay: 通知失败(已忽略): {}", exc)

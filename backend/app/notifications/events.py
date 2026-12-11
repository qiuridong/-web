"""通知事件安全派发门面（独立事务 + 全异常兜底）。

职责边界
--------
统一封装「打开独立 DB Session → 查询实体 → 调用 ``dispatcher`` → 提交回执」的完整流程，
供 ``app.scheduler.executor``、``app.api.v1.agent`` 与 ``app.tasks.relay`` 公开调用，
消除路由层与定时任务层跨模块调用 ``executor._dispatch_*`` 私有函数的耦合。
"""
from __future__ import annotations

from collections.abc import Callable

from loguru import logger
from sqlalchemy.orm import Session

from app.core.crypto import get_cipher
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.session import SessionLocal
from app.notifications.apprise_client import get_pool
from app.notifications.dispatcher import dispatch_relay_event, dispatch_run_event


async def safe_dispatch_run_notification(
    run_id: int,
    event: str,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
) -> None:
    """在独立数据库会话中安全派发运行终态通知，任何异常仅记日志不打断调用方主流程。"""
    try:
        with session_factory() as db:
            run = db.get(Run, run_id)
            if run is None:
                logger.debug("safe_dispatch_run_notification: run {} 不存在，跳过", run_id)
                return
            sent = await dispatch_run_event(
                db,
                run,
                event,
                cipher=get_cipher(),
                pool=get_pool(),
            )
            db.commit()
            logger.debug(
                "dispatch_run_event run_id={} event={} sent={}",
                run_id,
                event,
                sent,
            )
    except Exception as exc:
        logger.warning(
            "dispatch_run_event 失败(已忽略，不影响 run) run_id={} event={} err={}",
            run_id,
            event,
            exc,
        )


async def safe_dispatch_relay_notification(
    *,
    primary_id: int,
    standby_id: int,
    node_slug: str,
    session_factory: Callable[[], Session] = SessionLocal,
) -> None:
    """在独立数据库会话中安全派发实例接力激活通知，任何异常仅记日志不打断调用方主流程。"""
    try:
        with session_factory() as db:
            primary = db.get(Instance, primary_id)
            standby = db.get(Instance, standby_id)
            if primary is None or standby is None:
                return
            sent = await dispatch_relay_event(
                db,
                primary=primary,
                standby=standby,
                node_slug=node_slug,
                cipher=get_cipher(),
                pool=get_pool(),
            )
            db.commit()
            logger.debug(
                "dispatch_relay_event primary={} standby={} sent={}",
                primary_id,
                standby_id,
                sent,
            )
    except Exception as exc:
        logger.warning(
            "dispatch_relay_event 失败(已忽略) primary={} standby={} err={}",
            primary_id,
            standby_id,
            exc,
        )

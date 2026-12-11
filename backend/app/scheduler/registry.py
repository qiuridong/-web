"""调度器进程级单例注册表。

职责边界
--------
本模块位于 ``app.scheduler`` 底层，仅依赖 ``app.core.exceptions``，不导入
``app.main``、``app.deps`` 或 ``app.api``。
- ``app.main.lifespan`` 在启动/关闭时调用 :func:`set_app_scheduler` 注册/清空实例；
- ``app.deps``、``app.scheduler.engine`` 及 ``app.tasks.*`` 单向从本模块读取调度器，
  从而彻底消除 ``main ↔ deps ↔ scheduler ↔ tasks`` 循环依赖。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.exceptions import SchedulerNotReady

if TYPE_CHECKING:
    from app.scheduler.engine import SchedulerService

_app_scheduler: SchedulerService | None = None


def set_app_scheduler(scheduler: SchedulerService | None) -> None:
    """由应用生命周期钩子注册或清空当前进程内的 SchedulerService 实例。"""
    global _app_scheduler
    _app_scheduler = scheduler


def get_app_scheduler() -> SchedulerService:
    """获取已初始化的 SchedulerService；未就绪时抛出 ``RuntimeError``（兼容启动前调用约定）。"""
    if _app_scheduler is None:
        raise RuntimeError("Scheduler 尚未初始化")
    return _app_scheduler


def get_ready_scheduler() -> SchedulerService:
    """获取处于运行态的 SchedulerService；未启动时抛出 HTTP 503 ``SchedulerNotReady``。"""
    if _app_scheduler is None or not getattr(_app_scheduler, "started", False):
        raise SchedulerNotReady("Scheduler 尚未初始化")
    return _app_scheduler

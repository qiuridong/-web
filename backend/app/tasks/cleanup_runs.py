"""按 ``settings.retention_days`` 定时清理旧执行记录及磁盘过期日志与临时产物。

策略
----
- 周期触发（默认每日巡检，当 ``runs_autoclean_enabled=True`` 时自动执行；默认开启）
- 数据库层：删除 ``started_at < now() - retention_days`` 的历史记录，**严格保护活动 run**（pending/running），
  并自动修复受影响 ``instances.last_run_id`` 指向该实例最新一条存活记录
- 磁盘层（``cleanup_disk_logs_and_artifacts``）：
  1. ``settings.logs_dir`` 下超过 ``retention_days`` 的轮转归档日志（``*.log.*``、``*.zip``、``*.gz``），
     严格保护活跃 ``app.log`` 与 ``error.log``
  2. ``settings.scripts_dir`` 各脚本目录下的 ``_dry_run_data/`` 临时目录，以及 ``.backups/`` 中超期
     或同一源文件超出最近 10 份的历史编辑备份
  3. ``settings.app_data_dir / "scripts"`` 下超过 ``min(retention_days, 14)`` 天的 ``cf_error_*``
     失败诊断截图与 ``_test/`` 试运行临时目录
"""
from __future__ import annotations

import fnmatch
import re
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.session import SessionLocal
from app.services import run_service, settings_service

#: 受保护的活跃主日志文件名（永不被自动清理删除）
_PROTECTED_LOG_NAMES: frozenset[str] = frozenset({"app.log", "error.log"})

#: 轮转归档日志文件匹配模式
_ROTATED_LOG_PATTERNS: tuple[str, ...] = ("*.log.*", "*.zip", "*.gz")

#: 在线编辑备份文件名正则：<filename>.<YYYY-MM-DDTHHMMSSZ>.bak
_BACKUP_NAME_RE = re.compile(r"^(.+)\.\d{4}-\d{2}-\d{2}T\d{6}Z\.bak$")

#: 每个源文件在 .backups/ 中最多保留的最近备份份数
MAX_BACKUPS_PER_FILE: int = 10


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _dir_latest_mtime(directory: Path) -> float:
    """获取目录自身及其内部所有条目的最新修改时间戳。"""
    try:
        latest = directory.stat().st_mtime
    except OSError:
        return 0.0
    for child in directory.rglob("*"):
        try:
            latest = max(latest, child.stat().st_mtime)
        except OSError:
            continue
    return latest


def cleanup_disk_logs_and_artifacts(
    retention_days: int = 30,
    *,
    logs_dir: Path | None = None,
    scripts_dir: Path | None = None,
    app_data_dir: Path | None = None,
) -> dict[str, int]:
    """清理磁盘过期轮转日志、在线编辑旧备份、试运行目录与失败截图。

    :param retention_days: 保留天数（默认 30 天，截图与试运行目录上限 14 天）
    :returns: 各类型清理计数字典
    """
    settings = get_settings()
    resolved_logs_dir = Path(logs_dir if logs_dir is not None else settings.logs_dir)
    resolved_scripts_dir = Path(scripts_dir if scripts_dir is not None else settings.scripts_dir)
    resolved_data_dir = Path(app_data_dir if app_data_dir is not None else settings.app_data_dir)

    days = max(1, int(retention_days))
    now_ts = time.time()
    cutoff_ts = now_ts - days * 86400
    short_cutoff_ts = now_ts - min(days, 14) * 86400

    stats = {
        "logs_deleted": 0,
        "dry_run_dirs_deleted": 0,
        "backups_deleted": 0,
        "screenshots_deleted": 0,
        "test_dirs_deleted": 0,
    }

    # 1) 清理 logs_dir 下超过 retention_days 的历史日志归档（严格保护 app.log 与 error.log）
    if resolved_logs_dir.is_dir():
        for entry in list(resolved_logs_dir.iterdir()):
            if entry.name in _PROTECTED_LOG_NAMES or not entry.is_file():
                continue
            if not any(fnmatch.fnmatch(entry.name, pat) for pat in _ROTATED_LOG_PATTERNS):
                continue
            try:
                if entry.stat().st_mtime < cutoff_ts:
                    entry.unlink(missing_ok=True)
                    stats["logs_deleted"] += 1
            except OSError as exc:
                logger.warning("清理归档日志失败 path={} err={}", entry, exc)

    # 2) 清理 scripts_dir 各脚本下的 _dry_run_data/ 与 .backups/（超期或单文件超出最近 10 份）
    if resolved_scripts_dir.is_dir():
        for script_dir in list(resolved_scripts_dir.iterdir()):
            if not script_dir.is_dir():
                continue

            dry_run_dir = script_dir / "_dry_run_data"
            if dry_run_dir.is_dir():
                try:
                    shutil.rmtree(dry_run_dir)
                    stats["dry_run_dirs_deleted"] += 1
                except OSError as exc:
                    logger.warning("清理 _dry_run_data 失败 path={} err={}", dry_run_dir, exc)

            backups_dir = script_dir / ".backups"
            if backups_dir.is_dir():
                grouped: dict[str, list[tuple[float, Path]]] = {}
                for bak in list(backups_dir.iterdir()):
                    if not bak.is_file():
                        continue
                    try:
                        mtime = bak.stat().st_mtime
                    except OSError:
                        continue
                    if mtime < cutoff_ts:
                        try:
                            bak.unlink(missing_ok=True)
                            stats["backups_deleted"] += 1
                        except OSError as exc:
                            logger.warning("清理超期备份失败 path={} err={}", bak, exc)
                        continue
                    match = _BACKUP_NAME_RE.match(bak.name)
                    source_key = match.group(1) if match else bak.name.split(".", 1)[0]
                    grouped.setdefault(source_key, []).append((mtime, bak))

                for items in grouped.values():
                    items.sort(key=lambda pair: (pair[0], pair[1].name), reverse=True)
                    for _, stale_bak in items[MAX_BACKUPS_PER_FILE:]:
                        try:
                            stale_bak.unlink(missing_ok=True)
                            stats["backups_deleted"] += 1
                        except OSError as exc:
                            logger.warning("清理超额备份失败 path={} err={}", stale_bak, exc)

    # 3) 清理 app_data_dir / "scripts" 下超 min(retention_days, 14) 天的 cf_error_* 截图与 _test/ 目录
    scripts_runtime_root = resolved_data_dir / "scripts"
    if scripts_runtime_root.is_dir():
        for test_dir in list(scripts_runtime_root.rglob("_test")):
            if not test_dir.is_dir():
                continue
            if _dir_latest_mtime(test_dir) < short_cutoff_ts:
                try:
                    shutil.rmtree(test_dir)
                    stats["test_dirs_deleted"] += 1
                except OSError as exc:
                    logger.warning("清理 _test 临时目录失败 path={} err={}", test_dir, exc)

        for screenshot in list(scripts_runtime_root.rglob("cf_error_*")):
            if not screenshot.is_file():
                continue
            try:
                if screenshot.stat().st_mtime < short_cutoff_ts:
                    screenshot.unlink(missing_ok=True)
                    stats["screenshots_deleted"] += 1
            except OSError as exc:
                logger.warning("清理失败截图异常 path={} err={}", screenshot, exc)

    if any(stats.values()):
        logger.info("磁盘日志与临时产物清理完成 retention_days={} stats={}", days, stats)
    return stats


def run_cleanup_with_session(
    db: Session,
    *,
    retention_days: int | None = None,
) -> tuple[int, int]:
    """执行一次数据库与磁盘联合清理，返回 ``(deleted_count, last_run_id_resets)``。"""
    if retention_days is None:
        retention_days = int(settings_service.get(db, "retention_days", 30) or 30)
    retention_days = max(1, int(retention_days))

    cutoff = _utcnow() - timedelta(days=retention_days)

    # 1) 收集将被删除的 run ID 集合，用于修复 instances.last_run_id 引用
    affected_run_ids = list(
        db.scalars(
            select(Run.id).where(
                Run.started_at < cutoff,
                Run.status.not_in(run_service.RUN_STATUS_ACTIVE),
            )
        ).all()
    )

    deleted = 0
    resets = 0
    if affected_run_ids:
        # 2) 找出 instances 中 last_run_id 指向这些即将删除行的实例
        instances_with_stale_last_run = list(
            db.scalars(
                select(Instance).where(Instance.last_run_id.in_(affected_run_ids))
            ).all()
        )

        # 3) 删除过期执行记录
        deleted = run_service.cleanup_runs(db, before=cutoff)

        # 4) 将受影响实例的 last_run_id 重置为最新存活记录
        for inst in instances_with_stale_last_run:
            latest_id = db.scalars(
                select(Run.id)
                .where(Run.instance_id == inst.id)
                .order_by(Run.started_at.desc())
                .limit(1)
            ).first()
            if latest_id is None:
                inst.last_run_id = None
                inst.last_run_status = None
                inst.last_run_at = None
            else:
                inst.last_run_id = int(latest_id)
                latest_run = db.get(Run, int(latest_id))
                if latest_run is not None:
                    inst.last_run_status = latest_run.status
                    inst.last_run_at = latest_run.started_at
            resets += 1

        if resets:
            db.flush()

        db.commit()
    else:
        logger.info("cleanup_runs: 无过期数据库记录 cutoff={}", cutoff.isoformat())

    # 5) 同步清理磁盘过期归档日志、备份、试运行目录与失败截图
    cleanup_disk_logs_and_artifacts(retention_days)

    logger.info(
        "cleanup_runs 完成 cutoff={} deleted={} last_run_resets={}",
        cutoff.isoformat(),
        deleted,
        resets,
    )
    return deleted, resets


def run_cleanup_runs_task() -> None:
    """周期任务入口（无参，自动管理数据库会话与异常边界）。"""
    db = SessionLocal()
    try:
        if not bool(settings_service.get(db, "runs_autoclean_enabled", True)):
            return
        run_cleanup_with_session(db)
    except Exception as exc:
        logger.exception("cleanup_runs 任务异常 err={}", exc)
    finally:
        db.close()


# 兼容旧引用别名
cleanup_runs_task = run_cleanup_runs_task

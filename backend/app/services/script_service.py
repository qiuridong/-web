"""脚本 service — 扫描 manifest、CRUD、列表分页。

实现见 `进度/设计/后端架构.md` § 2.2 + § 1.2 + § 3。

公开函数
--------
- ``list_scripts(db, *, enabled, q, page, page_size) -> tuple[list[Script], int]``
- ``get_script_by_slug(db, slug) -> Script``                单个;不存在抛 ScriptNotFound
- ``get_script_detail(db, slug) -> dict``                   详情(含 fields_schema / readme / icon_url / requirements_present)
- ``upsert_script(db, *, manifest, manifest_path, manifest_hash) -> tuple[Script, bool, bool]``
                                                            返回 (script, was_new, was_changed)
- ``mark_removed(db, *, present_slugs) -> list[str]``       磁盘已不存在的脚本 → 标记 enabled=False
- ``enable_script(db, slug) -> Script``
- ``disable_script(db, slug) -> Script``
- ``delete_script(db, slug) -> None``
- ``scan_all(db, scripts_dir) -> dict``                     调 scanner.scan_scripts_dir,返回 jsonable dict

设计要点
--------
- 全部用 SQLAlchemy 2 风格 (``select(...)`` + ``session.scalars()``)
- 错误统一抛 ``app.core.exceptions.*``,不抛 HTTPException
- service 层负责 ``db.flush()``;``db.commit()`` 留给路由层(便于事务边界控制)
- ``upsert_script`` 与 ``mark_removed`` 是 scanner 的协作伙伴,scanner 不直接写 DB
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from loguru import logger
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import ScriptNotFound
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.models.script import Script
from app.plugins.icon import load_script_icon
from app.plugins.scanner import scan_scripts_dir
from app.schemas.common import as_utc
from app.services import settings_service

if TYPE_CHECKING:
    from app.plugins.manifest import Manifest


# ============================================================
# 列表 / 详情 / 单查
# ============================================================
def list_scripts(
    db: Session,
    *,
    enabled: bool | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Script], int]:
    """分页列表 + 可选过滤。

    :param enabled: ``True``/``False`` 过滤启用状态;``None`` 表示全部
    :param q: 模糊匹配 ``slug`` 或 ``name``(LIKE %q%,大小写不敏感)
    :param page: 1-based 页码
    :param page_size: 每页条数
    :returns: ``(items, total)``
    """
    stmt = select(Script)
    count_stmt = select(func.count()).select_from(Script)

    if enabled is not None:
        stmt = stmt.where(Script.enabled == enabled)
        count_stmt = count_stmt.where(Script.enabled == enabled)

    if q:
        like = f"%{q}%"
        cond = or_(Script.slug.ilike(like), Script.name.ilike(like))
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = int(db.execute(count_stmt).scalar_one())

    offset = max(0, (page - 1) * page_size)
    stmt = stmt.order_by(Script.slug.asc()).offset(offset).limit(page_size)
    items = list(db.scalars(stmt).all())

    return items, total


def list_scripts_with_counts(
    db: Session,
    *,
    enabled: bool | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[tuple[Script, dict[str, Any]]], int]:
    """audit High #7:列表 + instance_count 一次 SQL 拉出(消除 N+1)。

    替代旧版"先 list_scripts,再对每条调 _count_instances_for"路径
    (后者在 page_size=20 时多发 20 次 COUNT SQL)。

    本函数用 ``outerjoin + group_by`` 一次查询拉出 ``(Script, instance_count)``
    元组列表;count 走 SQL ``COUNT(Instance.id)``,空时为 0。

    :returns: ``([(Script, instance_count), ...], total)``
    """
    # 同样的 where 子句,先单独算 total 避免 group by 影响 count
    where_clauses: list[Any] = []
    if enabled is not None:
        where_clauses.append(Script.enabled == enabled)
    if q:
        like = f"%{q}%"
        where_clauses.append(or_(Script.slug.ilike(like), Script.name.ilike(like)))

    count_stmt = select(func.count()).select_from(Script)
    if where_clauses:
        for c in where_clauses:
            count_stmt = count_stmt.where(c)
    total = int(db.execute(count_stmt).scalar_one())

    # 最近一次执行状态:取该脚本所有实例里 last_run_at 最新那条的 last_run_status
    # (相关子查询,SQLite 支持;无任何运行则 NULL → 前端显示"尚未执行")
    last_status_subq = (
        select(Instance.last_run_status)
        .where(
            Instance.script_id == Script.id,
            Instance.last_run_at.is_not(None),
        )
        .order_by(Instance.last_run_at.desc())
        .limit(1)
        .correlate(Script)
        .scalar_subquery()
    )

    # outerjoin Instance + group by Script.id 一次拉出脚本级聚合(消除 N+1):
    # instance_count / 启用数 / 最近执行(MAX last_run_at)/ 最近下次(MIN next_run_at)
    # / 累计执行·成功数(SUM)。执行统计冗余在 instance 层、调度器每次 run 后回写。
    stmt = (
        select(
            Script,
            func.count(Instance.id).label("instance_count"),
            func.coalesce(
                func.sum(case((Instance.enabled.is_(True), 1), else_=0)), 0
            ).label("instance_enabled_count"),
            func.max(Instance.last_run_at).label("last_run_at"),
            func.min(Instance.next_run_at).label("next_run_at"),
            func.coalesce(func.sum(Instance.total_runs), 0).label("total_runs"),
            func.coalesce(func.sum(Instance.total_successes), 0).label("total_successes"),
            last_status_subq.label("last_run_status"),
        )
        .outerjoin(Instance, Instance.script_id == Script.id)
        .group_by(Script.id)
    )
    if where_clauses:
        for c in where_clauses:
            stmt = stmt.where(c)

    offset = max(0, (page - 1) * page_size)
    stmt = stmt.order_by(Script.slug.asc()).offset(offset).limit(page_size)

    rows = db.execute(stmt).all()
    items = [
        (
            row[0],
            {
                "instance_count": int(row[1] or 0),
                "instance_enabled_count": int(row[2] or 0),
                "last_run_at": row[3],
                "next_run_at": row[4],
                "total_runs": int(row[5] or 0),
                "total_successes": int(row[6] or 0),
                "last_run_status": row[7],
            },
        )
        for row in rows
    ]
    return items, total


#: 失败柱包含的终态;cancelled 计入成功率分母但不画成失败(与仪表盘口径一致)
_FAILURE_STATUSES = frozenset({"failure", "error", "timeout"})
_UNFINISHED_STATUSES = frozenset({"pending", "running"})
ACTIVITY_DAYS = 14


def script_run_stats(
    db: Session,
    slugs: list[str],
    *,
    now: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """按设置时区统计每个脚本近 14 天每日成功/失败次数与近 7 天成功率。

    - ``daily_14d``:长度恒为 14,末位是今天;没有执行的日子为 0
    - ``success_rate_7d``:近 7 个自然日终态里的成功占比;没有终态时为 ``None``
      (前端显示「暂无数据」,不把没跑过当成 0%)
    """
    if not slugs:
        return {}
    user_tz = ZoneInfo(settings_service.get(db, "timezone"))
    today = (now or _utcnow()).astimezone(user_tz).date()
    first_day = today - timedelta(days=ACTIVITY_DAYS - 1)
    week_start = today - timedelta(days=6)
    since = datetime(first_day.year, first_day.month, first_day.day, tzinfo=user_tz).astimezone(UTC)
    days = [first_day + timedelta(days=i) for i in range(ACTIVITY_DAYS)]
    buckets: dict[str, dict[date, list[int]]] = {slug: {d: [0, 0] for d in days} for slug in slugs}
    week: dict[str, list[int]] = {slug: [0, 0] for slug in slugs}  # [success, terminal]

    rows = db.execute(
        select(Run.script_slug, Run.started_at, Run.status).where(
            Run.script_slug.in_(slugs), Run.started_at >= since
        )
    ).all()
    for slug, started_at, status in rows:
        if started_at is None or slug not in buckets:
            continue
        day = as_utc(started_at).astimezone(user_tz).date()
        bucket = buckets[slug].get(day)
        if bucket is None:
            continue
        if status == "success":
            bucket[0] += 1
        elif status in _FAILURE_STATUSES:
            bucket[1] += 1
        if day >= week_start and status not in _UNFINISHED_STATUSES:
            week[slug][1] += 1
            if status == "success":
                week[slug][0] += 1

    return {
        slug: {
            "daily_14d": [
                {"date": d.isoformat(), "success": counts[0], "failure": counts[1]}
                for d, counts in buckets[slug].items()
            ],
            "success_rate_7d": round(week[slug][0] / week[slug][1], 4) if week[slug][1] else None,
        }
        for slug in slugs
    }


def get_script_by_slug(db: Session, slug: str) -> Script:
    """按 slug 取单个;不存在抛 :class:`ScriptNotFound`。"""
    script = db.scalars(select(Script).where(Script.slug == slug)).one_or_none()
    if script is None:
        raise ScriptNotFound(
            message=f"脚本不存在: {slug!r}",
            details={"slug": slug},
        )
    return script


def _count_instances_for(db: Session, script_id: int) -> int:
    """统计指定 script 的实例数(供详情/列表 instance_count 字段)。"""
    return int(
        db.execute(
            select(func.count())
            .select_from(Instance)
            .where(Instance.script_id == script_id)
        ).scalar_one()
    )


def get_script_detail(db: Session, slug: str) -> dict[str, Any]:
    """详情(在 Script 基础上加 fields_schema / requirements_present / readme_md / icon_url)。

    返回 dict(便于直接 ``ScriptDetail.model_validate(...)``)。

    - ``fields_schema``:从 ``fields_schema_json`` 反序列化的列表
    - ``requirements_present``:同目录是否存在 ``requirements.txt``
    - ``readme_md``:同目录 ``README.md`` 原文(若存在);否则 ``None``
    - ``icon_url``:暂不暴露静态目录,统一返回 ``None``
    - ``icon_svg`` / ``daily_14d`` / ``success_rate_7d``:同列表,供详情页头部
    """
    script = get_script_by_slug(db, slug)

    # 解析 fields_schema_json
    try:
        fields_schema = json.loads(script.fields_schema_json or "[]")
    except json.JSONDecodeError as exc:
        logger.warning(
            "fields_schema_json 解析失败 slug={} err={}", slug, exc
        )
        fields_schema = []

    # 同目录附属文件
    manifest_path = Path(script.manifest_path)
    script_dir = manifest_path.parent

    requirements_present = (script_dir / "requirements.txt").is_file()

    readme_path = script_dir / "README.md"
    readme_md: str | None = None
    if readme_path.is_file():
        try:
            readme_md = readme_path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("README.md 读取失败 path={} err={}", readme_path, exc)

    # icon_url:不暴露静态目录;图标以校验后的 SVG 原文(icon_svg)返回
    icon_url: str | None = None
    run_stats = script_run_stats(db, [script.slug])[script.slug]

    instance_count = _count_instances_for(db, script.id)

    # 脚本级执行聚合(从实例冗余字段汇总)— 让详情页也显示真实"上次/下次执行"
    agg = db.execute(
        select(
            func.coalesce(
                func.sum(case((Instance.enabled.is_(True), 1), else_=0)), 0
            ),
            func.max(Instance.last_run_at),
            func.min(Instance.next_run_at),
            func.coalesce(func.sum(Instance.total_runs), 0),
            func.coalesce(func.sum(Instance.total_successes), 0),
        ).where(Instance.script_id == script.id)
    ).one()
    last_run_status = db.execute(
        select(Instance.last_run_status)
        .where(
            Instance.script_id == script.id,
            Instance.last_run_at.is_not(None),
        )
        .order_by(Instance.last_run_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    # 把 ORM 字段拉出来(避免 ScriptDetail.model_validate 时再访问 lazy 属性)
    return {
        "id": script.id,
        "slug": script.slug,
        "name": script.name,
        "description": script.description,
        "version": script.version,
        "author": script.author,
        "homepage": script.homepage,
        "default_cron": script.default_cron,
        "default_timeout_sec": script.default_timeout_sec,
        "enabled": script.enabled,
        "requires_secret": script.requires_secret,
        "instance_count": instance_count,
        "instance_enabled_count": int(agg[0] or 0),
        "last_run_at": agg[1],
        "next_run_at": agg[2],
        "last_run_status": last_run_status,
        "total_runs": int(agg[3] or 0),
        "total_successes": int(agg[4] or 0),
        "manifest_path": script.manifest_path,
        "manifest_hash": script.manifest_hash,
        "last_scanned_at": script.last_scanned_at,
        "created_at": script.created_at,
        "updated_at": script.updated_at,
        "fields_schema": fields_schema,
        "requirements_present": requirements_present,
        "readme_md": readme_md,
        "icon_url": icon_url,
        "icon_svg": script.icon_svg,
        **run_stats,
    }


# ============================================================
# Scan / Upsert / Mark removed
# ============================================================
def _utcnow() -> datetime:
    return datetime.now(UTC)


def _serialize_fields(manifest: Manifest) -> str:
    """把 manifest.fields 序列化为 JSON 字符串(用于 ``fields_schema_json``)。

    优先 ``model_dump(mode="json", by_alias=True)`` —— 让 ``schema_`` 输出为 ``schema``。
    """
    items = [
        f.model_dump(mode="json", by_alias=True, exclude_none=True)
        for f in manifest.fields
    ]
    return json.dumps(items, ensure_ascii=False)


def upsert_script(
    db: Session,
    *,
    manifest: Manifest,
    manifest_path: str,
    manifest_hash: str,
) -> tuple[Script, bool, bool]:
    """按 slug upsert。

    返回三元组 ``(script, was_new, was_changed)``:

    - 不存在 → INSERT,返回 ``(new, True, True)``
    - 存在 + hash 相同 → 仅更新 ``last_scanned_at``,返回 ``(existing, False, False)``
    - 存在 + hash 不同 → UPDATE 全部字段,返回 ``(updated, False, True)``

    scanner 据此判断 ``added`` / ``updated``。

    图标不参与 manifest hash:每次扫描都重新读取,图标文件单独更新也能生效。
    """
    now = _utcnow()
    icon_svg = load_script_icon(Path(manifest_path).parent, manifest.icon)
    existing = db.scalars(
        select(Script).where(Script.slug == manifest.slug)
    ).one_or_none()

    if existing is None:
        # —— INSERT ——
        new = Script(
            slug=manifest.slug,
            name=manifest.name,
            description=manifest.description,
            version=manifest.version,
            author=manifest.author,
            homepage=manifest.homepage,
            default_cron=manifest.default_cron,
            default_timeout_sec=manifest.default_timeout_sec,
            fields_schema_json=_serialize_fields(manifest),
            requires_secret=manifest.requires_secret,
            enabled=True,
            manifest_path=manifest_path,
            manifest_hash=manifest_hash,
            icon_svg=icon_svg,
            last_scanned_at=now,
        )
        db.add(new)
        db.flush()
        logger.info("新增脚本 slug={} version={}", new.slug, new.version)
        return new, True, True

    # —— 已存在 ——
    if existing.manifest_hash == manifest_hash:
        # 内容未变,只更新 last_scanned_at 与图标(轻量)
        existing.last_scanned_at = now
        if existing.icon_svg != icon_svg:
            existing.icon_svg = icon_svg
        db.flush()
        return existing, False, False

    # —— hash 不同 → UPDATE 全字段 ——
    existing.name = manifest.name
    existing.description = manifest.description
    existing.version = manifest.version
    existing.author = manifest.author
    existing.homepage = manifest.homepage
    existing.default_cron = manifest.default_cron
    existing.default_timeout_sec = manifest.default_timeout_sec
    existing.fields_schema_json = _serialize_fields(manifest)
    existing.requires_secret = manifest.requires_secret
    existing.manifest_path = manifest_path
    existing.manifest_hash = manifest_hash
    existing.icon_svg = icon_svg
    existing.last_scanned_at = now
    db.flush()
    logger.info("更新脚本 slug={} version={}", existing.slug, existing.version)
    return existing, False, True


def mark_removed(db: Session, *, present_slugs: set[str]) -> list[str]:
    """磁盘已不存在的 slug → ``enabled=False`` 并返回这些 slug。

    设计稿 § 2.2 约定:扫描发现 DB 中存在但磁盘不存在的脚本 → ``removed`` 数组,
    **不级联删除** instance / run(留待用户手动 DELETE)。这里只把 enabled 翻成 False。
    """
    all_slugs = list(db.scalars(select(Script.slug)).all())
    removed: list[str] = []
    for slug in all_slugs:
        if slug in present_slugs:
            continue
        existing = db.scalars(select(Script).where(Script.slug == slug)).one_or_none()
        if existing is None:
            continue
        if existing.enabled:
            existing.enabled = False
            db.flush()
            logger.info("磁盘缺失,禁用脚本 slug={}", slug)
        removed.append(slug)
    return removed


def scan_all(db: Session, scripts_dir: Path) -> dict[str, Any]:
    """触发全量扫描;返回 jsonable dict(便于直接 ``ScanResultResponse.model_validate``)。

    注意:本函数自身**不 commit**;路由层应在调用后 ``db.commit()``。
    """
    scripts_dir = Path(scripts_dir)
    logger.info("scan 开始 dir={}", scripts_dir)
    result = scan_scripts_dir(
        scripts_dir,
        db,
        upsert_fn=upsert_script,
        mark_removed_fn=mark_removed,
    )
    # ScanResult 已经是 TypedDict(纯 dict),直接返回
    return dict(result)


# ============================================================
# Enable / Disable / Delete
# ============================================================
def enable_script(
    db: Session,
    slug: str,
    scheduler: Any | None = None,
) -> Script:
    """启用 script(``enabled=True``)。

    注意:启用 script 不自动启用其下被禁用的 instance(``instance.enabled``)。
    但对已启用(``instance.enabled=True``)的子实例,需要把它们重新注册回 scheduler,
    因为禁用 script 时是从 scheduler 摘的(audit High #11 修复)。
    """
    script = get_script_by_slug(db, slug)
    if not script.enabled:
        script.enabled = True
        db.flush()
        logger.info("启用脚本 slug={}", slug)

    # 把 script 旗下所有 enabled instance 重新注册到 scheduler
    if scheduler is not None and hasattr(scheduler, "register"):
        for inst in db.scalars(
            select(Instance).where(
                Instance.script_id == script.id,
                Instance.enabled.is_(True),
            )
        ).all():
            try:
                scheduler.register(inst)
            except Exception as exc:
                logger.warning(
                    "enable_script: scheduler.register 失败 instance={} err={}",
                    inst.id,
                    exc,
                )
    return script


def disable_script(
    db: Session,
    slug: str,
    scheduler: Any | None = None,
) -> Script:
    """禁用 script(``enabled=False``)。

    设计稿 § 2.2:禁用 script 会**暂停其所有实例的调度但不删**。
    audit High #11:之前只翻 ``scripts.enabled``,scheduler 任由 cron 触发后才在
    executor 自检跳过 — 产生无效日志/占 scheduler 槽位。现在同时调
    ``scheduler.unregister`` 把所有 instance job 摘掉。
    """
    script = get_script_by_slug(db, slug)
    if script.enabled:
        script.enabled = False
        db.flush()
        logger.info("禁用脚本 slug={}", slug)

    # 真停 scheduler:遍历该 script 下所有 instance,unregister
    if scheduler is not None and hasattr(scheduler, "unregister"):
        for inst in db.scalars(
            select(Instance).where(Instance.script_id == script.id)
        ).all():
            try:
                scheduler.unregister(inst.id)
            except Exception as exc:
                logger.warning(
                    "disable_script: scheduler.unregister 失败 instance={} err={}",
                    inst.id,
                    exc,
                )
    return script


def delete_script(db: Session, slug: str) -> None:
    """从 DB 删除脚本登记(级联删 instance / run);**不删磁盘文件**。

    由于 ``Script.instances`` 关系定义了 ``cascade="all, delete-orphan"``
    且 FK 是 ``ON DELETE CASCADE``,直接 ``db.delete()`` 即可级联。
    """
    script = get_script_by_slug(db, slug)
    db.delete(script)
    db.flush()
    logger.info("删除脚本登记 slug={}(磁盘文件保留)", slug)


def sync_script_instances_next_run(
    db: Session,
    slug: str,
    scheduler: Any | None = None,
) -> None:
    """在事务提交后，遍历指定脚本旗下的所有实例回写调度器 ``next_run_at``。"""
    if scheduler is None or not hasattr(scheduler, "sync_next_run_at"):
        return
    script_id = db.scalars(select(Script.id).where(Script.slug == slug)).one_or_none()
    if script_id is None:
        return
    for inst_id in db.scalars(
        select(Instance.id).where(Instance.script_id == script_id)
    ).all():
        try:
            scheduler.sync_next_run_at(inst_id)
        except Exception as exc:
            logger.debug("sync_script_instances_next_run 失败 instance={} err={}", inst_id, exc)


def remove_script_files_if_present(scripts_dir: Path, slug: str) -> None:
    """删除磁盘上的脚本目录（若已不存在则静默记录日志）。"""
    from app.services import script_upload_service

    try:
        script_upload_service.delete_script_files(scripts_dir.resolve(), slug)
    except ScriptNotFound:
        logger.info("delete_files=true 但磁盘目录已不存在 slug={}", slug)

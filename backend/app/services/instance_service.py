"""实例 service — CRUD + 配置加解密 + 与调度器同步。

实现见 `进度/设计/后端架构.md` § 2.3 + § 4.3 + § 5.2。

公开函数
--------
- :func:`list_instances` 分页列表 + 可选筛选
- :func:`create_instance` 校验 + 加密 + 注册 scheduler
- :func:`get_instance` / :func:`get_instance_detail`(后者带脱敏)
- :func:`update_instance` PATCH;secret 字段未提交保留原值;cron 变化时 reschedule
- :func:`delete_instance` 摘 job + 级联删 runs
- :func:`enable_instance` / :func:`disable_instance`
- :func:`pause_instance` / :func:`resume_instance`
- :func:`trigger_instance` 立即触发,返回 ``run_id``
- :func:`test_instance` 试运行,不写 runs 不发通知

设计要点
--------
- 加密走 :func:`app.core.crypto.get_cipher`,永远不让明文 secret 入日志/DB
- service 层负责 ``db.flush()``,事务提交交给路由层
- 异常用 ``app.core.exceptions.*``
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.crypto import FernetCipher, get_cipher
from app.core.exceptions import (
    ConcurrentRunConflict,
    ConflictError,
    CronExprInvalidError,
    InstanceNotFound,
    ScriptNotFound,
    ValidationError,
)
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.models.script import Script
from app.plugins.fields import mask_secrets, merge_secrets, validate_config
from app.plugins.manifest import ManifestField
from app.scheduler.executor import run_instance_test
from app.services import relay_service

if TYPE_CHECKING:
    from app.scheduler.engine import SchedulerService


# ============================================================
# 辅助
# ============================================================
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _validate_cron_expr(expr: str | None) -> None:
    """audit High #10:cron 写库前先校验合法性。

    用 APScheduler 的 ``CronTrigger.from_crontab`` 做语义解析,失败立即抛
    ``CronExprInvalidError`` 422,不让非法 cron 进库 → scheduler 不再炸。

    :raises CronExprInvalidError: cron 字符串语义非法
    """
    if expr is None:
        return
    expr = expr.strip()
    if not expr:
        return
    try:
        from apscheduler.triggers.cron import CronTrigger  # noqa: PLC0415

        CronTrigger.from_crontab(expr)
    except (ValueError, KeyError) as exc:
        raise CronExprInvalidError(
            f"cron 表达式非法: {exc}",
            details={"cron_expr": expr, "reason": str(exc)},
        ) from exc


def _load_fields(script: Script) -> list[ManifestField]:
    """从 ``script.fields_schema_json`` 反序列化为 ManifestField 列表。"""
    import json as _json

    raw = _json.loads(script.fields_schema_json or "[]")
    if not isinstance(raw, list):
        return []
    return [ManifestField.model_validate(item) for item in raw]


def _get_instance_or_404(db: Session, instance_id: int) -> Instance:
    inst = db.scalars(
        select(Instance).where(Instance.id == instance_id)
    ).one_or_none()
    if inst is None:
        raise InstanceNotFound(
            f"未找到 ID 为 {instance_id} 的实例",
            details={"instance_id": instance_id},
        )
    return inst


def _get_script_by_slug_or_404(db: Session, slug: str) -> Script:
    script = db.scalars(select(Script).where(Script.slug == slug)).one_or_none()
    if script is None:
        raise ScriptNotFound(
            f"脚本不存在: {slug!r}",
            details={"slug": slug},
        )
    return script


def _relay_fields(
    instance: Instance, db: Session | None = None
) -> dict[str, Any]:
    """接力相关的响应字段(含派生的 ``relay_active`` 与对端实例名)。

    ``db`` 为 None 时不解析对端实例名(只给 id),避免强依赖 session。
    实例数量少(单页 ≤ 20)且 ``db.get`` 走 identity map,这里的额外查询可忽略。
    """
    target_name: str | None = None
    source_name: str | None = None
    if db is not None:
        if instance.relay_target_instance_id is not None:
            target = db.get(Instance, instance.relay_target_instance_id)
            target_name = target.name if target is not None else None
        if instance.relay_source_instance_id is not None:
            source = db.get(Instance, instance.relay_source_instance_id)
            source_name = source.name if source is not None else None
    return {
        "relay_enabled": bool(instance.relay_enabled),
        "relay_target_instance_id": instance.relay_target_instance_id,
        "relay_target_name": target_name,
        "relay_active": instance.relay_active,
        "relay_active_since": instance.relay_active_since,
        "relay_source_instance_id": instance.relay_source_instance_id,
        "relay_source_name": source_name,
    }


def _serialize_instance_for_detail(
    instance: Instance,
    script: Script,
    cipher: FernetCipher,
    db: Session | None = None,
) -> dict[str, Any]:
    """组装详情 dict — 解密 config + 脱敏 secret + 携带 script brief。

    返回字段对齐 :class:`app.schemas.instance.InstanceDetail`。
    """
    # 解密
    if instance.config_blob:
        try:
            raw_config = cipher.decrypt_dict(instance.config_blob)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "instance.{} config 解密失败: {}",
                instance.id,
                exc,
            )
            raw_config = {}
    else:
        raw_config = {}

    # 脱敏
    fields = _load_fields(script)
    masked, secret_set = mask_secrets(raw_config, fields)

    return {
        "id": instance.id,
        "name": instance.name,
        "description": instance.description,
        "script": {"slug": script.slug, "name": script.name},
        "node_id": instance.node_id,  # MVP-1:让 frontend 编辑实例时知道当前节点
        "cron_expr": instance.cron_expr,
        "timeout_sec": instance.timeout_sec,
        "enabled": instance.enabled,
        "paused_until": instance.paused_until,
        "max_retries": instance.max_retries,
        "retry_interval_sec": instance.retry_interval_sec,
        "last_run_id": instance.last_run_id,
        "last_run_status": instance.last_run_status,
        "last_run_at": instance.last_run_at,
        "next_run_at": instance.next_run_at,
        "total_runs": instance.total_runs,
        "total_successes": instance.total_successes,
        "created_at": instance.created_at,
        "updated_at": instance.updated_at,
        "config": masked,
        "_secret_set": secret_set,
        **_relay_fields(instance, db),
    }


def _serialize_instance_for_list(
    instance: Instance, script: Script, db: Session | None = None
) -> dict[str, Any]:
    """组装列表 dict — 不含 config,无解密成本。"""
    return {
        "id": instance.id,
        "name": instance.name,
        "description": instance.description,
        "script": {"slug": script.slug, "name": script.name},
        "node_id": instance.node_id,  # MVP-1:列表也带 node_id 方便前端展示节点列
        "cron_expr": instance.cron_expr,
        "timeout_sec": instance.timeout_sec,
        "enabled": instance.enabled,
        "paused_until": instance.paused_until,
        "last_run_id": instance.last_run_id,
        "last_run_status": instance.last_run_status,
        "last_run_at": instance.last_run_at,
        "next_run_at": instance.next_run_at,
        "total_runs": instance.total_runs,
        "total_successes": instance.total_successes,
        **_relay_fields(instance, db),
    }


# ============================================================
# 列表
# ============================================================
def list_instances(
    db: Session,
    *,
    node_id: int | None = None,
    script_slug: str | None = None,
    enabled: bool | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """分页列表 + 可选过滤。

    :param script_slug: 仅返回此 slug 的实例
    :param enabled: 启用状态过滤
    :param status: 按 ``last_run_status`` 过滤
    :returns: (序列化后的 dict 列表, total)
    """
    stmt = select(Instance, Script).join(Script, Instance.script_id == Script.id)
    count_stmt = (
        select(func.count())
        .select_from(Instance)
        .join(Script, Instance.script_id == Script.id)
    )

    if script_slug is not None:
        stmt = stmt.where(Script.slug == script_slug)
        count_stmt = count_stmt.where(Script.slug == script_slug)
    if node_id is not None:
        from app.core.exceptions import NotFoundError
        from app.db.models.node import Node

        if db.get(Node, node_id) is None:
            raise NotFoundError("节点不存在")
        node_filter = (or_(Instance.node_id == 1, Instance.node_id.is_(None))
                       if node_id == 1 else Instance.node_id == node_id)
        stmt = stmt.where(node_filter)
        count_stmt = count_stmt.where(node_filter)
    if enabled is not None:
        stmt = stmt.where(Instance.enabled == enabled)
        count_stmt = count_stmt.where(Instance.enabled == enabled)
    if status:
        stmt = stmt.where(Instance.last_run_status == status)
        count_stmt = count_stmt.where(Instance.last_run_status == status)

    total = int(db.execute(count_stmt).scalar_one())
    offset = max(0, (page - 1) * page_size)
    stmt = stmt.order_by(Instance.id.desc()).offset(offset).limit(page_size)

    items: list[dict[str, Any]] = []
    for inst, script in db.execute(stmt).all():
        items.append(_serialize_instance_for_list(inst, script, db))

    recent = recent_runs_by_instance(db, [item["id"] for item in items])
    for item in items:
        item["recent_runs"] = recent.get(item["id"], [])
    return items, total


#: 列表状态条展示的最近执行次数
RECENT_RUNS_LIMIT = 12


def recent_runs_by_instance(
    db: Session, instance_ids: list[int], *, limit: int = RECENT_RUNS_LIMIT
) -> dict[int, list[dict[str, Any]]]:
    """一次窗口查询取出每个实例最近 ``limit`` 次执行(按 id 倒序,pending 也计入)。"""
    if not instance_ids:
        return {}
    ranked = (
        select(
            Run.id,
            Run.instance_id,
            Run.status,
            Run.started_at,
            func.row_number()
            .over(partition_by=Run.instance_id, order_by=Run.id.desc())
            .label("rank"),
        )
        .where(Run.instance_id.in_(instance_ids))
        .subquery()
    )
    rows = db.execute(
        select(ranked.c.id, ranked.c.instance_id, ranked.c.status, ranked.c.started_at)
        .where(ranked.c.rank <= limit)
        .order_by(ranked.c.instance_id, ranked.c.id.desc())
    ).all()
    result: dict[int, list[dict[str, Any]]] = {}
    for run_id, instance_id, status, started_at in rows:
        result.setdefault(instance_id, []).append(
            {"id": run_id, "status": status, "started_at": started_at}
        )
    return result


# ============================================================
# 创建
# ============================================================
def create_instance(
    db: Session,
    *,
    payload: Any,
    cipher: FernetCipher,
    scheduler: "SchedulerService | None" = None,
) -> dict[str, Any]:
    """创建实例 — 校验 config → 加密 → 落库 → 注册到 scheduler。

    :param payload: ``schemas.instance.InstanceCreate`` 实例
    :returns: 详情 dict(可直接 ``InstanceDetail.model_validate``)
    """
    # 1. 找脚本
    script = _get_script_by_slug_or_404(db, payload.script_slug)

    # audit High #10:cron 写库前校验(create / update 都做)
    if payload.cron_expr is not None:
        _validate_cron_expr(payload.cron_expr)

    # 2. 校验 config
    fields = _load_fields(script)
    try:
        cleaned_config = validate_config(payload.config or {}, fields)
    except Exception:
        raise  # ConfigSchemaError → error_handler

    # 3. 名称重名校验(同 script 下 name 唯一)
    dup = db.scalars(
        select(Instance).where(
            Instance.script_id == script.id, Instance.name == payload.name
        )
    ).one_or_none()
    if dup is not None:
        raise ConflictError(
            f"该脚本下已存在同名实例: {payload.name!r}",
            details={"script_slug": script.slug, "name": payload.name},
        )

    # 4. 加密
    config_blob = cipher.encrypt_dict(cleaned_config) if cleaned_config else ""

    # 5. 落库
    # MVP-1:校验 node_id 存在 + enabled(若指定)
    requested_node_id = getattr(payload, "node_id", None) or 1
    if requested_node_id != 1:
        from app.db.models.node import Node  # noqa: PLC0415

        node = db.get(Node, requested_node_id)
        if node is None:
            raise ValidationError(
                f"node_id={requested_node_id} 不存在",
                details={"node_id": requested_node_id},
            )
        if not node.enabled:
            raise ValidationError(
                f"node {node.slug!r} 已禁用,不能绑定新实例",
                details={"node_id": requested_node_id, "node_slug": node.slug},
            )

    # 接力(2026-08-08):校验备用实例合法性(同脚本 / 不同节点 / 无链)
    relay_enabled = bool(getattr(payload, "relay_enabled", False))
    relay_target_id = getattr(payload, "relay_target_instance_id", None)
    if relay_target_id is not None:
        relay_service.validate_relay_target(
            db,
            instance_id=None,
            script_id=script.id,
            node_id=requested_node_id,
            target_instance_id=relay_target_id,
        )
    elif relay_enabled:
        raise ValidationError(
            "开启接力必须同时指定备用实例",
            details={"relay_enabled": True, "relay_target_instance_id": None},
        )

    instance = Instance(
        script_id=script.id,
        name=payload.name,
        description=payload.description,
        cron_expr=payload.cron_expr,
        timeout_sec=payload.timeout_sec,
        enabled=True,  # 创建即启用,后续可通过 enable/disable 切换
        max_retries=payload.max_retries,
        retry_interval_sec=payload.retry_interval_sec,
        config_blob=config_blob,
        config_version=1,
        node_id=requested_node_id,
        relay_enabled=relay_enabled,
        relay_target_instance_id=relay_target_id,
    )
    db.add(instance)
    db.flush()
    db.refresh(instance)

    logger.info(
        "创建 instance id={} script={} name={!r}",
        instance.id,
        script.slug,
        instance.name,
    )

    # 6. 注册到调度器(若 enabled 且有 cron)
    if scheduler is not None:
        try:
            scheduler.register(instance)
        except Exception as exc:  # noqa: BLE001
            logger.error("scheduler.register 失败: {}", exc)

    return _serialize_instance_for_detail(instance, script, cipher, db)


# ============================================================
# 详情
# ============================================================
def get_instance(db: Session, instance_id: int) -> Instance:
    """取实例 ORM 对象;不存在抛 :class:`InstanceNotFound`。"""
    return _get_instance_or_404(db, instance_id)


def get_instance_detail(
    db: Session, instance_id: int, cipher: FernetCipher
) -> dict[str, Any]:
    """详情(含解密 + 脱敏的 config)。"""
    instance = _get_instance_or_404(db, instance_id)
    script = db.get(Script, instance.script_id)
    if script is None:
        raise InstanceNotFound(
            f"实例 {instance_id} 关联脚本不存在",
            details={"instance_id": instance_id},
        )
    return _serialize_instance_for_detail(instance, script, cipher, db)


# ============================================================
# 更新
# ============================================================
def update_instance(
    db: Session,
    instance_id: int,
    payload: Any,
    cipher: FernetCipher,
    scheduler: "SchedulerService | None" = None,
) -> dict[str, Any]:
    """PATCH — 部分字段更新。

    关键(设计稿 § 5.2):
    - secret 字段在 ``payload.config`` 中未提交 / None / 空串 → 保留原值
    - 其余 config 字段以新值覆盖
    - cron / enabled 变化时调用 ``scheduler.reschedule``
    """
    instance = _get_instance_or_404(db, instance_id)
    script = db.get(Script, instance.script_id)
    if script is None:
        raise InstanceNotFound(
            f"实例 {instance_id} 关联脚本不存在",
            details={"instance_id": instance_id},
        )

    fields = _load_fields(script)

    cron_changed = False
    enabled_changed = False
    #: 提交上来的字段集合 —— 用于区分"没提交"与"提交了 null"(清空语义)
    submitted = getattr(payload, "model_fields_set", set())

    # ===== 节点变更(2026-08-08 修:此前 schema 收了 node_id 但 service 从不应用,
    # 前端编辑实例每次保存都在静默丢弃节点变更)=====
    if payload.node_id is not None and payload.node_id != instance.node_id:
        from app.db.models.node import Node  # noqa: PLC0415

        new_node = db.get(Node, payload.node_id)
        if new_node is None:
            raise ValidationError(
                f"node_id={payload.node_id} 不存在",
                details={"node_id": payload.node_id},
            )
        if not new_node.enabled:
            raise ValidationError(
                f"node {new_node.slug!r} 已禁用,不能绑定实例",
                details={"node_id": payload.node_id, "node_slug": new_node.slug},
            )
        instance.node_id = payload.node_id

    if payload.name is not None:
        instance.name = payload.name
    if payload.description is not None:
        instance.description = payload.description
    if payload.cron_expr is not None:
        # 允许空字符串清空(走 default_cron)
        new_cron = payload.cron_expr.strip() or None
        # audit High #10:写库前 cron 合法性预校验,而不是 reschedule 时才崩
        if new_cron is not None:
            _validate_cron_expr(new_cron)
        if new_cron != instance.cron_expr:
            cron_changed = True
        instance.cron_expr = new_cron
    if payload.timeout_sec is not None:
        instance.timeout_sec = payload.timeout_sec
    if payload.max_retries is not None:
        instance.max_retries = payload.max_retries
    if payload.retry_interval_sec is not None:
        instance.retry_interval_sec = payload.retry_interval_sec
    if payload.enabled is not None:
        if payload.enabled != instance.enabled:
            enabled_changed = True
        instance.enabled = payload.enabled

    # ===== 接力配置(2026-08-08)=====
    # relay_target_instance_id 显式传 null 表示清空,所以要看 model_fields_set
    relay_changed = False
    if "relay_target_instance_id" in submitted:
        new_target = payload.relay_target_instance_id
        if new_target is not None:
            relay_service.validate_relay_target(
                db,
                instance_id=instance.id,
                script_id=instance.script_id,
                node_id=instance.node_id,
                target_instance_id=new_target,
            )
        if new_target != instance.relay_target_instance_id:
            relay_changed = True
        instance.relay_target_instance_id = new_target
    if payload.relay_enabled is not None:
        if payload.relay_enabled != instance.relay_enabled:
            relay_changed = True
        instance.relay_enabled = payload.relay_enabled

    # 开了接力但没有备用实例 → 无意义,直接拒绝(免得用户以为已经生效)
    if instance.relay_enabled and instance.relay_target_instance_id is None:
        raise ValidationError(
            "开启接力必须同时指定备用实例",
            details={"instance_id": instance.id},
        )

    # 若备用实例改了节点导致与主实例同节点,上面的 validate 已拦;这里再兜一次
    # "主实例改节点改到与备用实例同节点"的情况
    if instance.relay_target_instance_id is not None:
        _assert_relay_nodes_differ(db, instance)

    # config 合并
    if payload.config is not None:
        # 解旧
        if instance.config_blob:
            try:
                old_config = cipher.decrypt_dict(instance.config_blob)
            except Exception as exc:  # noqa: BLE001
                logger.error("config 解密失败 instance={}: {}", instance.id, exc)
                old_config = {}
        else:
            old_config = {}

        # secret 字段未提交 → 保留旧值
        merged = merge_secrets(old_config, payload.config, fields)

        # 校验(merged 是完整的)
        cleaned = validate_config(merged, fields)
        instance.config_blob = (
            cipher.encrypt_dict(cleaned) if cleaned else ""
        )

    db.flush()
    db.refresh(instance)

    # 接力配置改了 → 立即回收还在替本实例代班的旧备用实例
    # (不等巡检那一分钟,免得用户关了开关后备用实例还在跑)
    reclaimed_ids: list[int] = []
    if relay_changed:
        for standby in relay_service.list_active_relays(db):
            if standby.relay_source_instance_id != instance.id:
                continue
            if (
                instance.relay_enabled
                and instance.relay_target_instance_id == standby.id
            ):
                continue  # 仍是当前备用实例,保持代班
            if relay_service.deactivate_relay(db, standby):
                reclaimed_ids.append(standby.id)
        if reclaimed_ids:
            db.flush()

    # 调度器同步
    if scheduler is not None and (cron_changed or enabled_changed):
        try:
            scheduler.reschedule(instance)
        except Exception as exc:  # noqa: BLE001
            logger.error("scheduler.reschedule 失败: {}", exc)
    # 被回收的备用实例要摘掉临时挂上的 cron job
    for standby_id in reclaimed_ids:
        standby = db.get(Instance, standby_id)
        if standby is not None and scheduler is not None:
            try:
                scheduler.register(standby)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "回收代班后 scheduler.register 失败 instance={}: {}",
                    standby_id,
                    exc,
                )

    return _serialize_instance_for_detail(instance, script, cipher, db)


def _assert_relay_nodes_differ(db: Session, instance: Instance) -> None:
    """主实例与备用实例必须在不同节点 —— 兜"主实例改节点"的路径。

    ``validate_relay_target`` 只在设置备用实例时校验;用户之后把主实例改到备用
    实例所在的节点,同样会让接力失效(同节点掉线时两个一起挂)。
    """
    target = db.get(Instance, instance.relay_target_instance_id)
    if target is None:
        return
    if (target.node_id or 1) == (instance.node_id or 1):
        raise ValidationError(
            f"备用实例「{target.name}」与本实例在同一节点,接力无意义 —— "
            "请改用其它节点上的实例作为备用",
            details={
                "instance_id": instance.id,
                "node_id": instance.node_id,
                "relay_target_instance_id": target.id,
            },
        )


# ============================================================
# 删除
# ============================================================
def delete_instance(
    db: Session,
    instance_id: int,
    scheduler: "SchedulerService | None" = None,
) -> None:
    """删除实例 + 级联删 runs + 从调度器摘除。"""
    instance = _get_instance_or_404(db, instance_id)

    # 先解 last_run_id 防 FK 自指环导致级联失败
    instance.last_run_id = None
    db.flush()

    # ===== 接力引用清理(2026-08-08)=====
    # 模型声明了 FK ON DELETE SET NULL,但 migration 0004 在 SQLite batch 模式下
    # 只加了裸 INTEGER 列(没建约束)→ 升级过来的生产库不会自动 SET NULL。
    # 这里显式清理,保证"全新建库"与"升级库"行为一致。
    orphaned_standbys: list[int] = []
    referencing = list(
        db.scalars(
            select(Instance).where(
                (Instance.relay_target_instance_id == instance_id)
                | (Instance.relay_source_instance_id == instance_id)
            )
        ).all()
    )
    for other in referencing:
        if other.id == instance_id:
            continue
        if other.relay_target_instance_id == instance_id:
            # 备用实例被删 → 主实例的接力配置失效,一并关掉开关
            other.relay_target_instance_id = None
            other.relay_enabled = False
            logger.info(
                "删除实例 {} 连带清空 instance.{} 的接力配置(备用实例已删)",
                instance_id,
                other.id,
            )
        if other.relay_source_instance_id == instance_id:
            # 主实例被删 → 替它代班的备用实例结束代班
            if relay_service.deactivate_relay(db, other):
                orphaned_standbys.append(other.id)
    if referencing:
        db.flush()

    if scheduler is not None:
        for standby_id in orphaned_standbys:
            standby = db.get(Instance, standby_id)
            if standby is not None:
                try:
                    scheduler.register(standby)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "删除主实例后回收代班 register 失败 instance={}: {}",
                        standby_id,
                        exc,
                    )

    if scheduler is not None:
        try:
            scheduler.unregister(instance_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler.unregister 失败: {}", exc)

    db.delete(instance)
    db.flush()
    logger.info("删除 instance id={}", instance_id)


# ============================================================
# 启用 / 禁用
# ============================================================
def enable_instance(
    db: Session,
    instance_id: int,
    scheduler: "SchedulerService | None" = None,
    cipher: FernetCipher | None = None,
) -> dict[str, Any]:
    instance = _get_instance_or_404(db, instance_id)
    if not instance.enabled:
        instance.enabled = True
        db.flush()
        logger.info("启用 instance id={}", instance_id)
    if scheduler is not None:
        try:
            scheduler.register(instance)
        except Exception as exc:  # noqa: BLE001
            logger.error("scheduler.register 失败: {}", exc)
    script = db.get(Script, instance.script_id)
    cipher = cipher or get_cipher()
    return _serialize_instance_for_detail(instance, script, cipher, db)


def disable_instance(
    db: Session,
    instance_id: int,
    scheduler: "SchedulerService | None" = None,
    cipher: FernetCipher | None = None,
) -> dict[str, Any]:
    instance = _get_instance_or_404(db, instance_id)
    if instance.enabled:
        instance.enabled = False
        db.flush()
        logger.info("禁用 instance id={}", instance_id)
    # 用户手动禁用 = 明确要求"停" → 若它正在代班,一并结束代班,
    # 否则 relay_active 会让它继续被调度,禁用形同无效
    if instance.relay_active:
        relay_service.deactivate_relay(db, instance)
        logger.info("禁用 instance id={} 同时结束其代班状态", instance_id)
    if scheduler is not None:
        try:
            scheduler.unregister(instance_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler.unregister 失败: {}", exc)
    script = db.get(Script, instance.script_id)
    cipher = cipher or get_cipher()
    return _serialize_instance_for_detail(instance, script, cipher, db)


# ============================================================
# 暂停 / 恢复
# ============================================================
def pause_instance(
    db: Session,
    instance_id: int,
    until: datetime,
    scheduler: "SchedulerService | None" = None,
    cipher: FernetCipher | None = None,
) -> dict[str, Any]:
    instance = _get_instance_or_404(db, instance_id)

    now = _utcnow()
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    if until <= now:
        raise ValidationError(
            "pause until 必须是未来时间",
            details={"until": until.isoformat()},
        )
    instance.paused_until = until
    db.flush()
    logger.info("暂停 instance id={} until={}", instance_id, until)

    if scheduler is not None:
        try:
            scheduler.pause(instance_id, until)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler.pause 失败: {}", exc)

    script = db.get(Script, instance.script_id)
    cipher = cipher or get_cipher()
    return _serialize_instance_for_detail(instance, script, cipher, db)


def resume_instance(
    db: Session,
    instance_id: int,
    scheduler: "SchedulerService | None" = None,
    cipher: FernetCipher | None = None,
) -> dict[str, Any]:
    instance = _get_instance_or_404(db, instance_id)
    instance.paused_until = None
    db.flush()
    logger.info("恢复 instance id={}", instance_id)

    if scheduler is not None:
        try:
            scheduler.resume(instance_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scheduler.resume 失败: {}", exc)

    script = db.get(Script, instance.script_id)
    cipher = cipher or get_cipher()
    return _serialize_instance_for_detail(instance, script, cipher, db)


# ============================================================
# 立即触发 + 试运行
# ============================================================
def trigger_instance(
    db: Session,
    instance_id: int,
    *,
    scheduler: "SchedulerService",
    trigger_user_id: int | None = None,
    trigger_type: str = "manual",
) -> int:
    """立即触发一次执行,返回新建的 ``run_id``。

    流程:
    1. 校验实例存在 + 未禁用
    2. 在 DB 内先创建 pending run(让前端立刻拿到 run_id)
    3. 提交事务
    4. **本地节点**(node_id is None / 1):用 ``scheduler.trigger_now(...)`` 异步启 sandbox
    5. **远程节点**(MVP-1):标 host=node:<slug> + 提交,等 agent poll 拉走
    6. **远程节点不可用 + 配了接力**(2026-08-08):走 ``trigger_now`` 进 executor,
       由 ``_try_relay`` 当场转给备用实例 —— 否则 run 会永远 pending 等一台不会
       回来的机器(用户点「立即运行」看不到任何反馈)
    """
    instance = _get_instance_or_404(db, instance_id)
    script = db.get(Script, instance.script_id)
    if script is None:
        raise InstanceNotFound(
            f"实例 {instance_id} 关联脚本不存在",
            details={"instance_id": instance_id},
        )

    # MVP-1 早分流:检查 node_id 决定走本地 / 远程
    is_remote = instance.node_id is not None and instance.node_id != 1
    remote_node_slug: str | None = None
    #: 节点不可用但配了可用的备用实例 → 交给 executor 走接力,而不是留 pending 干等
    relay_instead = False
    if is_remote:
        from app.db.models.node import Node  # noqa: PLC0415

        node = db.get(Node, instance.node_id)
        if node is None or node.is_local:
            is_remote = False
        else:
            remote_node_slug = node.slug
            if not relay_service.is_node_available(node):
                relay_instead = (
                    relay_service.resolve_relay_target(db, instance) is not None
                )
            if not node.enabled and not relay_instead:
                # 节点被禁用且无接力可走 → 保持历史行为,直接拒绝
                raise ValidationError(
                    f"实例 {instance_id} 所在节点 {node.slug!r} 已禁用",
                    details={"instance_id": instance_id, "node_slug": node.slug},
                )

    now = _utcnow()
    run = Run(
        instance_id=instance_id,
        script_slug=script.slug,
        trigger_type=trigger_type,
        trigger_user_id=trigger_user_id,
        status="pending",
        started_at=now,
    )
    if is_remote and remote_node_slug:
        # 标记 host = node:<slug>,agent poll 时按这个匹配
        run.host = f"node:{remote_node_slug}"[:64]
    db.add(run)
    db.flush()
    db.refresh(run)
    run_id = run.id

    # 提交事务,确保子任务能查到 run
    db.commit()

    # 远程节点:不调 trigger_now,DB 已经标 pending + host,等 agent poll 拉走
    # 例外:节点不可用且配了备用实例 → 落到下面走 executor,由 _try_relay 接力
    if is_remote and not relay_instead:
        logger.info(
            "已派发(远程)instance.{} trigger={} run_id={} node={}",
            instance_id,
            trigger_type,
            run_id,
            remote_node_slug,
        )
        return run_id

    if relay_instead:
        logger.info(
            "instance.{} 所在节点 {} 不可用,交 executor 走接力 trigger={} run_id={}",
            instance_id,
            remote_node_slug,
            trigger_type,
            run_id,
        )

    # 本地节点(或待接力的远程实例):异步启动执行(fire-and-forget)
    try:
        scheduler.trigger_now(
            instance_id,
            trigger_type=trigger_type,
            trigger_user_id=trigger_user_id,
            pre_created_run_id=run_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("scheduler.trigger_now 失败: {}", exc)
        raise

    logger.info(
        "已触发(本地)instance.{} trigger={} run_id={}",
        instance_id,
        trigger_type,
        run_id,
    )
    return run_id


async def test_instance(
    db: Session,
    instance_id: int,
    cipher: FernetCipher,
) -> dict[str, Any]:
    """试运行 — 不写 runs,不发通知。

    设计稿 § 2.3:**不可与 run 并发跑同一 instance**。这里用乐观策略 —
    若发现 instance 有 running / pending run,抛 ConcurrentRunConflict。
    """
    _ = cipher  # 当前签名保留但未直接用(decrypt 在 executor 内做)
    instance = _get_instance_or_404(db, instance_id)
    # 并发检查
    in_progress = db.scalars(
        select(Run).where(
            Run.instance_id == instance.id,
            Run.status.in_(["pending", "running"]),
        )
    ).first()
    if in_progress is not None:
        raise ConcurrentRunConflict(
            "该实例已有任务正在执行,无法同时 test",
            details={
                "instance_id": instance_id,
                "blocking_run_id": in_progress.id,
            },
        )

    # 跳出 session 跑 — executor 内自己开 session
    try:
        result = await run_instance_test(instance_id)
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(
            f"试运行失败: {type(exc).__name__}: {exc}",
            details={"instance_id": instance_id},
        )

    return {
        "success": result["status"] == "success",
        "status": result["status"],
        "exit_code": result["exit_code"],
        "duration_ms": result["duration_ms"],
        "result_message": result["result_message"],
        "result_data": result["result_data"],
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "stdout_truncated": result["stdout_truncated"],
        "stderr_truncated": result["stderr_truncated"],
    }

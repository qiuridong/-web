"""通知事件分发 — 给定 run + event,匹配规则,渲染模板,调 apprise。

实现见 `进度/设计/后端架构.md` § 1.6 末段 + § 2.5。

公开
----
- ``async dispatch_run_event(db, run, event, *, cipher=None, pool=None)`` —
  外部调用入口(executor 在 run 完成后调用)
- ``match_rules(db, *, event, script_id, instance_id) -> list[NotificationRule]`` —
  按 scope 优先级去重后的命中规则列表

实现要点
--------
- 匹配 rules:scope=global / scope=script(且 script_id 匹配)/
  scope=instance(且 instance_id 匹配);event 命中 "any" 或具体事件
- 同 channel 命中多 rule → 取 scope 更具体的(instance > script > global)
- ``min_interval_sec`` 节流:用 ``last_fired_at`` 比对当前时间
- 单 rule 失败不阻塞其它 rule;**整体 try 包住**,异常只写日志不抛
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from loguru import logger
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.models.notification import NotificationChannel, NotificationRule
from app.notifications import apprise_client as _apprise_mod
from app.notifications import templates as _templates_mod

if TYPE_CHECKING:
    from app.core.crypto import FernetCipher


# scope 优先级(数字越大越具体)
_SCOPE_PRIORITY: dict[str, int] = {"global": 0, "script": 1, "instance": 2}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_repeated_failure(db: Session, run: Any) -> bool:
    """Compare with the previous execution chain, not this chain's retries."""
    from app.db.models.run import Run
    from app.services import settings_service

    if not settings_service.get(db, "notify_on_first_failure_only"):
        return False
    root = run
    visited: set[int] = set()
    while getattr(root, "trigger_type", None) == "retry":
        if root.id in visited or len(visited) > 100 or not root.parent_run_id:
            return False
        visited.add(root.id)
        root = db.get(Run, root.parent_run_id)
        if root is None or root.instance_id != run.instance_id:
            return False
    if not getattr(root, "id", None):
        return False
    previous = db.scalar(
        select(Run.status).where(
            Run.instance_id == run.instance_id, Run.id < root.id,
            Run.status.in_(["success", "failure", "error", "timeout", "cancelled"]),
        ).order_by(Run.id.desc()).limit(1)
    )
    return previous in {"failure", "error", "timeout"}


# ============================================================
# 匹配
# ============================================================
def match_rules(
    db: Session,
    *,
    event: str,
    script_id: int | None,
    instance_id: int | None,
) -> list[NotificationRule]:
    """返回命中且 enabled 的规则,按"同渠道取最具体" 去重后的列表。

    命中条件:
    - rule.enabled = true
    - rule.event = event 或 rule.event = 'any'
    - scope=global → 总命中
      scope=script → script_id 必须等于参数 script_id
      scope=instance → instance_id 必须等于参数 instance_id
    """
    if event not in ("success", "failure", "error", "timeout"):
        # 'any' 不应被 dispatcher 传入(它是规则配置的 wildcard)
        logger.debug("dispatch 收到未知 event={},不处理", event)
        return []

    # 一次查询拉所有可能命中的规则,然后内存里筛/去重
    # 这样比一条条 SQL 调用更省 DB 时间
    scope_filter = NotificationRule.scope.in_(
        ["global", "script", "instance"]
    )
    event_filter = or_(
        NotificationRule.event == event,
        NotificationRule.event == "any",
    )

    stmt = select(NotificationRule).where(
        NotificationRule.enabled.is_(True),
        scope_filter,
        event_filter,
    )
    all_rules = list(db.scalars(stmt).all())

    matched: list[NotificationRule] = []
    for rule in all_rules:
        if rule.scope == "global":
            matched.append(rule)
        elif rule.scope == "script":
            if script_id is not None and rule.script_id == script_id:
                matched.append(rule)
        elif rule.scope == "instance":
            if instance_id is not None and rule.instance_id == instance_id:
                matched.append(rule)
        else:  # pragma: no cover
            continue

    if not matched:
        return []

    # 同 channel 命中多 rule 的 tie-break 决策(audit High #14 锁定 ADR):
    #   1. 主键:scope 优先级(instance=2 > script=1 > global=0)
    #   2. 同优先级:**id 较大者**胜出(即"用户最后创建的规则覆盖"语义)
    # 选 id 大者而非 id 小者:用户在配过 global 兜底后又针对 script 加规则,
    # 直觉期望"新加的覆盖旧的"。设计稿 § 1.6 未明确规定此项,本实现固化为
    # ADR;变更需通知前端 + 写迁移注释。
    best_per_channel: dict[int, NotificationRule] = {}
    for r in matched:
        existing = best_per_channel.get(r.channel_id)
        if existing is None:
            best_per_channel[r.channel_id] = r
            continue
        cur_p = _SCOPE_PRIORITY.get(r.scope, 0)
        ex_p = _SCOPE_PRIORITY.get(existing.scope, 0)
        if cur_p > ex_p or (cur_p == ex_p and r.id > existing.id):
            best_per_channel[r.channel_id] = r

    # 返回 list,保证遍历顺序稳定(按 channel_id 升序)
    return [best_per_channel[k] for k in sorted(best_per_channel.keys())]


# ============================================================
# 节流
# ============================================================
def _is_throttled(rule: NotificationRule, now: datetime) -> bool:
    """检查 rule 是否在 ``min_interval_sec`` 节流期内。"""
    if rule.min_interval_sec is None or rule.min_interval_sec <= 0:
        return False
    last = rule.last_fired_at
    if last is None:
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return (now - last) < timedelta(seconds=int(rule.min_interval_sec))


# ============================================================
# Dispatch 入口
# ============================================================
async def dispatch_run_event(
    db: Session,
    run: Any,
    event: str,
    *,
    cipher: FernetCipher | None = None,
    pool: _apprise_mod.AppriseClientPool | None = None,
) -> int:
    """对一个完成的 run 触发匹配的所有通知。

    参数
    ----
    - ``db``:SQLAlchemy session(由调用方提供,本函数 flush 不 commit)
    - ``run``:已完成的 :class:`app.db.models.run.Run`(或类似 ORM)
    - ``event``:``success`` / ``failure`` / ``error`` / ``timeout``
    - ``cipher``:Fernet 解密器(默认从 ``app.core.crypto.get_cipher()`` 取)
    - ``pool``:apprise 实例池(默认从 ``apprise_client.get_pool()`` 取)

    返回
    ----
    int — 实际成功送达的渠道数(失败/节流跳过的不计)。

    说明
    ----
    - 单条 rule / channel 失败**不影响**其它通道
    - 节流跳过的 rule 不更新 ``last_fired_at``(否则永远节流)
    - 发送结束更新 ``rule.last_fired_at`` 与 ``channel.last_test_*`` 不动
    - 整个流程被 ``try/except`` 兜住,确保 executor 不被通知失败连累
    """
    if cipher is None:
        # 局部 import 避免循环
        from app.core.crypto import get_cipher  # noqa: PLC0415

        cipher = get_cipher()
    if pool is None:
        pool = _apprise_mod.get_pool()

    try:
        if event in {"failure", "error", "timeout"} and _is_repeated_failure(db, run):
            return 0
        script_id = _extract_script_id(db, run)
        instance_id = getattr(run, "instance_id", None)
        rules = match_rules(
            db,
            event=event,
            script_id=script_id,
            instance_id=instance_id,
        )
        if not rules:
            return 0

        # 一次性加载所有相关 channel(避免逐 rule lazy-load)
        channel_ids = [r.channel_id for r in rules]
        channels: dict[int, NotificationChannel] = {
            c.id: c
            for c in db.scalars(
                select(NotificationChannel).where(
                    NotificationChannel.id.in_(channel_ids)
                )
            ).all()
        }

        # 渲染上下文 — 需要 script / instance ORM 完整对象
        script = _load_script(db, script_id)
        instance = _load_instance(db, instance_id)

        ctx = _templates_mod.build_context(
            run=run,
            instance=instance,
            script=script,
            event=event,
        )

        success_count = 0
        now = _utcnow()
        for rule in rules:
            channel = channels.get(rule.channel_id)
            if channel is None or not channel.enabled:
                logger.debug(
                    "渠道不存在或已禁用,跳过 rule_id={} channel_id={}",
                    rule.id,
                    rule.channel_id,
                )
                continue
            if _is_throttled(rule, now):
                logger.info(
                    "rule 节流跳过 rule_id={} min_interval_sec={}",
                    rule.id,
                    rule.min_interval_sec,
                )
                continue

            # 解密 apprise_url
            try:
                apprise_url = cipher.decrypt(channel.apprise_url_blob)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "解密 channel.apprise_url 失败 channel_id={} err={}",
                    channel.id,
                    exc,
                )
                continue

            # 渲染模板
            try:
                title, body = _templates_mod.render_notification(
                    rule.template, ctx
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "渲染通知模板失败 rule_id={} err={}", rule.id, exc
                )
                continue

            ok, latency_ms, err = await pool.send(
                channel_id=channel.id,
                channel_type=channel.type,
                apprise_url=apprise_url,
                title=title,
                body=body,
                body_format="markdown",
            )
            if ok:
                success_count += 1
                rule.last_fired_at = now
            else:
                logger.warning(
                    "rule 发送失败 rule_id={} channel_id={} latency_ms={:.0f} err={}",
                    rule.id,
                    channel.id,
                    latency_ms,
                    err,
                )

        # flush rule.last_fired_at 更新
        if success_count > 0:
            db.flush()

        return success_count

    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "dispatch_run_event 整体异常 run_id={} event={} err={}",
            getattr(run, "id", None),
            event,
            exc,
        )
        return 0


# ============================================================
# 节点事件分发(node_offline 等)— 与 run 通知**完全隔离**
# ============================================================
async def dispatch_node_event(
    delivery_id: int,
    *,
    session_factory: Any,
    cipher: FernetCipher | None = None,
    pool: _apprise_mod.AppriseClientPool | None = None,
    now: datetime | None = None,
) -> int:
    """Deliver one durable node event with no live DB transaction during IO.

    Success is acknowledged per rule, failures get bounded exponential backoff.
    A process failure after provider delivery and before receipt persistence may
    retry (at-least-once); it must never silently mark an unsent event delivered.
    """
    import asyncio

    from app.db.models.node import Node
    from app.db.models.node_alert import NodeAlert, NodeAlertDelivery
    from app.services.node_alert_service import TITLES, event_for
    from app.services.node_metric_service import _aware

    now = now or _utcnow()
    with session_factory() as db:
        delivery = db.get(NodeAlertDelivery, delivery_id)
        if delivery is None or delivery.status not in {"pending", "failed"}:
            return 0
        if _aware(delivery.next_attempt_at) > now:
            return 0
        alert = db.get(NodeAlert, delivery.alert_id)
        node = db.get(Node, alert.node_id) if alert is not None else None
        rule = db.get(NotificationRule, delivery.rule_id) if delivery.rule_id is not None else None
        channel = db.get(NotificationChannel, rule.channel_id) if rule is not None else None
        if alert is None or node is None or not node.enabled or delivery.event != event_for(alert):
            delivery.status = "cancelled"
            db.commit()
            return 0
        if rule is None or channel is None or rule.scope != "global" or rule.event != delivery.event:
            delivery.status = "cancelled"
            db.commit()
            return 0
        if not rule.enabled or not channel.enabled:
            delivery.next_attempt_at = now + timedelta(minutes=5)
            db.commit()
            return 0
        # Node incidents have a per-node/rule throttle. One failed host must not
        # consume another host's notification and falsely mark it delivered.
        previous = db.scalar(select(NodeAlertDelivery.sent_at).join(NodeAlert).where(
            NodeAlert.node_id == node.id,
            NodeAlertDelivery.rule_id == rule.id,
            NodeAlertDelivery.sent_at.is_not(None),
        ).order_by(NodeAlertDelivery.sent_at.desc()).limit(1))
        if previous is not None and rule.min_interval_sec:
            next_allowed = _aware(previous) + timedelta(seconds=rule.min_interval_sec)
            if next_allowed > now:
                delivery.next_attempt_at = next_allowed
                db.commit()
                return 0
        event = delivery.event
        ctx = _templates_mod.build_node_context(node=node, event=event)
        ctx["alert"] = {
            "id": alert.id, "kind": alert.kind, "title": TITLES[alert.kind],
            "value": alert.value, "threshold": alert.threshold,
            "started_at": _aware(alert.started_at).isoformat(),
            "resolved_at": _aware(alert.resolved_at).isoformat() if alert.resolved_at else None,
            "duration_sec": max(0.0, ((_aware(alert.resolved_at) or now) - _aware(alert.started_at)).total_seconds()),
        }
        # Copy only the values needed for IO; do not carry attached ORM objects.
        template, channel_id, channel_type, encrypted_url = rule.template, channel.id, channel.type, channel.apprise_url_blob
        delivery.attempts += 1
        delivery.next_attempt_at = now + timedelta(minutes=5)
        db.commit()

    error_code = None
    ok = False
    try:
        if cipher is None:
            from app.core.crypto import get_cipher

            cipher = get_cipher()
        if pool is None:
            pool = _apprise_mod.get_pool()
        apprise_url = cipher.decrypt(encrypted_url)
        title, body = _templates_mod.render_node_notification(template, ctx)
        ok, _latency, _provider_error = await asyncio.wait_for(pool.send(
            channel_id=channel_id, channel_type=channel_type, apprise_url=apprise_url,
            title=title, body=body, body_format="markdown",
        ), timeout=30)
        if not ok:
            error_code = "provider_failed"
    except TimeoutError:
        error_code = "provider_timeout"
    except Exception as exc:  # noqa: BLE001
        error_code = "delivery_error"
        logger.warning("节点通知投递失败 delivery={} type={}", delivery_id, type(exc).__name__)

    with session_factory() as db:
        delivery = db.get(NodeAlertDelivery, delivery_id)
        if delivery is None:
            return int(ok)
        if ok:
            delivery.status, delivery.sent_at, delivery.last_error = "sent", now, None
            rule = db.get(NotificationRule, delivery.rule_id) if delivery.rule_id is not None else None
            if rule is not None:
                rule.last_fired_at = now
        else:
            delivery.status, delivery.last_error = "failed", error_code
            delay = min(60 * 2 ** min(max(delivery.attempts - 1, 0), 6), 3600)
            delivery.next_attempt_at = now + timedelta(seconds=delay)
        db.commit()
    return int(ok)


async def dispatch_node_alerts(*, session_factory: Any, cipher: Any = None, pool: Any = None, now: datetime | None = None) -> int:
    import asyncio

    from app.db.models.node_alert import NodeAlert, NodeAlertDelivery

    now = now or _utcnow()
    with session_factory() as db:
        due = list(db.execute(select(
            NodeAlertDelivery.id, NodeAlert.node_id, NodeAlertDelivery.rule_id,
        ).join(NodeAlert).where(
            NodeAlertDelivery.status.in_(("pending", "failed")),
            NodeAlertDelivery.next_attempt_at <= now,
        ).order_by(NodeAlertDelivery.next_attempt_at, NodeAlertDelivery.id).limit(16)))
    groups: dict[tuple[int, int | None], list[int]] = {}
    for delivery_id, node_id, rule_id in due:
        groups.setdefault((node_id, rule_id), []).append(delivery_id)
    semaphore = asyncio.Semaphore(4)
    results: list[int] = []

    async def send_group(delivery_ids: list[int]) -> None:
        # The single, non-overlapping health job must not race its own sibling
        # CPU/memory/disk deliveries past the same node/rule throttle. Wait for
        # each receipt before checking the next sibling's persisted sent_at.
        # Other nodes/rules remain independently concurrent.
        async with semaphore:
            for delivery_id in delivery_ids:
                results.append(await dispatch_node_event(
                    delivery_id, session_factory=session_factory, cipher=cipher, pool=pool, now=now,
                ))

    try:
        # Do not let slow channels consume the next minute's health assessment.
        await asyncio.wait_for(asyncio.gather(*(send_group(ids) for ids in groups.values())), timeout=45)
    except TimeoutError:
        logger.warning("节点通知批次达到时间预算，剩余持久意图稍后重试")
    return sum(results)


# ============================================================
# 接力事件分发(relay_activated)— 同样与 run 通知隔离
# ============================================================
async def dispatch_relay_event(
    db: Session,
    *,
    primary: Any,
    standby: Any,
    node_slug: str,
    event: str = "relay_activated",
    cipher: FernetCipher | None = None,
    pool: _apprise_mod.AppriseClientPool | None = None,
) -> int:
    """接力激活事件 → 匹配 ``scope=global`` 且 ``event`` 相等的规则并发送。

    接力是静默发生的(主节点掉线、备用实例接手),必须主动告知用户,否则用户会以为
    还是主实例在跑。与 :func:`dispatch_node_event` 同款隔离路径,对 run 通知零影响。

    返回实际成功送达的渠道数。整体 try 兜住,失败只日志不抛。
    """
    try:
        from app.db.models.node import Node  # noqa: PLC0415

        script = _load_script(db, getattr(primary, "script_id", None))
        standby_node_slug = "local"
        standby_node_id = getattr(standby, "node_id", None)
        if standby_node_id and standby_node_id != 1:
            standby_node = db.get(Node, standby_node_id)
            if standby_node is not None:
                standby_node_slug = standby_node.slug

        ctx = _templates_mod.build_relay_context(
            primary=primary,
            standby=standby,
            script=script,
            primary_node_slug=node_slug,
            standby_node_slug=standby_node_slug,
            event=event,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("build_relay_context 失败 event={} err={}", event, exc)
        return 0

    return await _dispatch_global_event(
        db,
        event=event,
        ctx=ctx,
        renderer=_templates_mod.render_relay_notification,
        kind="relay",
        subject=f"{getattr(primary, 'id', None)}→{getattr(standby, 'id', None)}",
        cipher=cipher,
        pool=pool,
    )


# ============================================================
# 内部:global-scope 事件通用分发(node_offline / relay_activated 共用)
# ============================================================
async def _dispatch_global_event(
    db: Session,
    *,
    event: str,
    ctx: dict[str, Any],
    renderer: Any,
    kind: str,
    subject: str | None,
    cipher: FernetCipher | None = None,
    pool: _apprise_mod.AppriseClientPool | None = None,
) -> int:
    """非 run 事件的通用分发。

    **不走 ``match_rules``**(那是 run 语义、且白名单只认 run 事件),只查
    ``scope=global`` + ``event`` 精确相等的规则,用调用方给的上下文与渲染函数。
    这样对已有 run 通知逻辑零影响。

    :param renderer: ``(rule.template, ctx) -> (title, body)``
    :param kind: 日志用的事件族名(node / relay)
    :param subject: 日志用的主体标识
    """
    if cipher is None:
        from app.core.crypto import get_cipher  # noqa: PLC0415

        cipher = get_cipher()
    if pool is None:
        pool = _apprise_mod.get_pool()

    try:
        stmt = select(NotificationRule).where(
            NotificationRule.enabled.is_(True),
            NotificationRule.scope == "global",
            NotificationRule.event == event,
        )
        rules = list(db.scalars(stmt).all())
        if not rules:
            return 0

        channel_ids = [r.channel_id for r in rules]
        channels: dict[int, NotificationChannel] = {
            c.id: c
            for c in db.scalars(
                select(NotificationChannel).where(
                    NotificationChannel.id.in_(channel_ids)
                )
            ).all()
        }

        success_count = 0
        now = _utcnow()
        for rule in rules:
            channel = channels.get(rule.channel_id)
            if channel is None or not channel.enabled:
                continue
            if _is_throttled(rule, now):
                continue
            try:
                apprise_url = cipher.decrypt(channel.apprise_url_blob)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "解密 channel.apprise_url 失败 channel_id={} err={}",
                    channel.id,
                    exc,
                )
                continue
            try:
                title, body = renderer(rule.template, ctx)
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "渲染 {} 通知模板失败 rule_id={} err={}", kind, rule.id, exc
                )
                continue

            ok, latency_ms, err = await pool.send(
                channel_id=channel.id,
                channel_type=channel.type,
                apprise_url=apprise_url,
                title=title,
                body=body,
                body_format="markdown",
            )
            if ok:
                success_count += 1
                rule.last_fired_at = now
            else:
                logger.warning(
                    "{} 通知发送失败 rule_id={} channel_id={} err={}",
                    kind,
                    rule.id,
                    channel.id,
                    err,
                )

        if success_count > 0:
            db.flush()
        return success_count

    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "dispatch_{}_event 异常 subject={} event={} err={}",
            kind,
            subject,
            event,
            exc,
        )
        return 0


# ============================================================
# 内部:从 run 找 script_id / 加载 ORM
# ============================================================
def _extract_script_id(db: Session, run: Any) -> int | None:
    """从 run 反推 script_id。

    Run 表只有 ``script_slug``,所以需要 join 一次 scripts 表。
    若 instance 还在内存且已 loaded,可以直接走 instance.script_id 省一次查询。
    """
    inst = getattr(run, "instance", None)
    if inst is not None and getattr(inst, "script_id", None):
        return int(inst.script_id)

    slug = getattr(run, "script_slug", None)
    if not slug:
        return None

    # 局部 import 防循环
    from app.db.models.script import Script  # noqa: PLC0415

    row = db.scalars(select(Script.id).where(Script.slug == slug)).one_or_none()
    return int(row) if row is not None else None


def _load_script(db: Session, script_id: int | None) -> Any:
    if script_id is None:
        return None
    from app.db.models.script import Script  # noqa: PLC0415

    return db.get(Script, script_id)


def _load_instance(db: Session, instance_id: int | None) -> Any:
    if instance_id is None:
        return None
    from app.db.models.instance import Instance  # noqa: PLC0415

    return db.get(Instance, instance_id)

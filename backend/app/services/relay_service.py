"""实例接力(故障转移)service — 2026-08-08。

需求
----
同一脚本在 A/B 两台 VPS 各建一个**完全独立**的实例(各自的 cookie / 账密 ——
JM 这类站点 cookie 与出口 IP 强绑定,见 `进度/README.md` 2026-05-23 条目,
所以备用实例必须用它自己那台机器上抓的凭证)。平时只启用 A;**A 所在节点掉线时
让 B 临时"代班"接着签到,A 的节点恢复后 B 自动回到禁用态。**

核心设计
--------
**不动 ``instance.enabled``** —— 它是用户的意图表达,代班期间改它会破坏"实例创建
后彼此隔离"的语义(用户手动禁用的实例不该被系统悄悄改成启用)。代班走**独立一轴**
``relay_active_since``,调度判定改为 ``enabled or relay_active``
(见 :attr:`app.db.models.instance.Instance.schedulable`)。

两层触发
--------
1. **派单时立即接力**(:mod:`app.scheduler.executor`)—— 主实例 cron 到点,发现所在
   节点不可用,当场把这一次执行交给备用实例(今天的签到不漏),同时激活代班态。
2. **掉线期间持续代班**(:mod:`app.tasks.relay`,每分钟)—— 节点持续离线时备用实例
   按**自己的 cron** 继续跑;节点恢复即回收。

单一执行来源
------------
代班激活后,主实例的 ``scheduled`` 触发会被跳过(备用实例已按自己的 cron 覆盖),
避免主备同时执行。备用实例**没有**有效 cron 时不跳过 —— 那种情况下只能靠主实例
cron 时刻驱动的派单时接力,仍然恰好执行一次。

公开函数
--------
- :func:`is_node_available`       节点可用性判定(enabled + 心跳新鲜)
- :func:`instance_node_available` 实例所在节点是否可用(local 恒可用)
- :func:`validate_relay_target`   备用实例合法性校验(写库前)
- :func:`resolve_relay_target`    主实例 → 当前可接力的备用实例(全部前置条件通过)
- :func:`has_recent_run`          去重窗口内是否已有执行(防主备双跑)
- :func:`activate_relay`          激活代班(备用实例)
- :func:`deactivate_relay`        回收代班(备用实例)
- :func:`effective_cron`          实例的有效 cron(自身 → 回落 script.default_cron)
- :func:`list_active_relays`      当前所有代班中的实例(给巡检任务 / UI 用)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.models.run import Run
from app.db.models.script import Script


# ============================================================
# 常量
# ============================================================
#: 节点静默超过该秒数 → 接力判定为"节点不可用"。
#: 与 ``tasks/node_health.py`` 的 OFFLINE_THRESHOLD_SEC 取同值(300s ≈ 漏 10 个心跳):
#: 掉线通知与接力应该在同一时间尺度上动作,用户看到"节点掉线"通知时接力也已就位。
#: 比 UI 显示阈值(``node_service.is_node_online`` 150s)宽,避免跨洋链路抖动误接力。
RELAY_OFFLINE_THRESHOLD_SEC = 300

#: 去重窗口:备用实例在此窗口内已有过执行 → 不再接力,防主备双跑。
#: 场景:主备 cron 都是 ``0 9 * * *``,节点在 08:59 掉线 —— 派单时接力与备用实例
#: 自己的 cron 会在同一分钟内先后触发。签到类脚本天级幂等,30 分钟窗口足够安全。
RELAY_DEDUP_WINDOW_SEC = 1800

#: 派单时接力使用的 trigger_type
RELAY_TRIGGER_TYPE = "relay"

#: 视为"占用中"的 run 状态(备用实例有这类 run 时不重复接力)
_IN_FLIGHT_STATUSES = ("pending", "running")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite 取出来的裸 datetime 补上 UTC tzinfo。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


# ============================================================
# 节点可用性
# ============================================================
def is_node_available(
    node: Node | None,
    *,
    threshold_seconds: int = RELAY_OFFLINE_THRESHOLD_SEC,
) -> bool:
    """节点是否可用于执行。

    "不可用"涵盖两种情况,两者都应触发接力:
    - ``enabled=False``:被用户手动禁用(典型:节点维护 / 迁移中)
    - 心跳陈旧:agent 掉线 / VPS 宕机 / 网络不通

    ``is_local`` 节点(主面板自身)恒可用 —— 面板自己都没跑,谈不上接力。
    """
    if node is None:
        return False
    if not node.enabled:
        return False
    if node.is_local:
        return True
    last = _as_utc(node.last_seen_at)
    if last is None:
        # 从没上线过的节点:视为不可用(它承载的实例本来也跑不了)
        return False
    return (_utcnow() - last).total_seconds() < threshold_seconds


def instance_node_available(
    db: Session,
    instance: Instance,
    *,
    threshold_seconds: int = RELAY_OFFLINE_THRESHOLD_SEC,
) -> bool:
    """实例所在节点是否可用。``node_id`` 为空 / 1 视为 local(恒可用)。"""
    node_id = instance.node_id
    if node_id is None or node_id == 1:
        return True
    node = db.get(Node, node_id)
    return is_node_available(node, threshold_seconds=threshold_seconds)


# ============================================================
# 备用实例校验
# ============================================================
def validate_relay_target(
    db: Session,
    *,
    instance_id: int | None,
    script_id: int,
    node_id: int | None,
    target_instance_id: int,
) -> Instance:
    """校验"把 ``target_instance_id`` 设为备用实例"是否合法,返回目标实例。

    规则(任一不满足抛 :class:`ValidationError` → 422):

    1. 目标实例必须存在
    2. 不能指向自己
    3. 必须是**同一脚本**下的实例(否则跑的根本不是同一个签到)
    4. 必须在**不同节点** —— 同节点毫无意义(节点掉线时它也一起掉)
    5. 目标实例自己**不能再指定备用实例** —— 禁止接力链(A→B→C),
       避免一次掉线引发级联唤醒,状态难以回收

    :param instance_id: 主实例 id;创建场景传 None
    """
    target = db.get(Instance, target_instance_id)
    if target is None:
        raise ValidationError(
            f"备用实例 id={target_instance_id} 不存在",
            details={"relay_target_instance_id": target_instance_id},
        )
    if instance_id is not None and target.id == instance_id:
        raise ValidationError(
            "备用实例不能是自己",
            details={"relay_target_instance_id": target_instance_id},
        )
    if target.script_id != script_id:
        raise ValidationError(
            "备用实例必须是同一个脚本下的实例",
            details={
                "relay_target_instance_id": target_instance_id,
                "target_script_id": target.script_id,
                "script_id": script_id,
            },
        )
    if _same_node(target.node_id, node_id):
        raise ValidationError(
            "备用实例必须在不同的节点上 —— 同节点掉线时两者会一起失效",
            details={
                "relay_target_instance_id": target_instance_id,
                "node_id": node_id,
            },
        )
    if target.relay_target_instance_id is not None:
        raise ValidationError(
            f"备用实例 {target.name!r} 自己也指定了备用实例,不支持接力链",
            details={
                "relay_target_instance_id": target_instance_id,
                "target_relay_target_instance_id": target.relay_target_instance_id,
            },
        )
    return target


def _same_node(a: int | None, b: int | None) -> bool:
    """节点比较 —— ``None`` 与 ``1`` 都表示 local,视为同一节点。"""
    return (a or 1) == (b or 1)


# ============================================================
# 目标解析
# ============================================================
def resolve_relay_target(db: Session, primary: Instance) -> Instance | None:
    """主实例 → 当前真正可以接力过去的备用实例;不满足条件返回 None。

    前置条件:
    - 主实例开了 ``relay_enabled`` 且指定了 ``relay_target_instance_id``
    - 目标实例存在、同脚本、不同节点
    - 目标实例**所在节点当前可用**(否则接力过去也是白跑)

    注意:**不要求**目标实例 ``enabled=True`` —— 备用实例平时就是禁用的,
    这正是本功能的用途。
    """
    if not primary.relay_enabled:
        return None
    target_id = primary.relay_target_instance_id
    if target_id is None:
        return None

    target = db.get(Instance, target_id)
    if target is None:
        logger.warning(
            "relay: instance.{} 的备用实例 id={} 已不存在,忽略接力",
            primary.id,
            target_id,
        )
        return None
    if target.id == primary.id:
        return None
    if target.script_id != primary.script_id:
        logger.warning(
            "relay: instance.{} 的备用实例 {} 不是同一脚本,忽略接力",
            primary.id,
            target.id,
        )
        return None
    if _same_node(target.node_id, primary.node_id):
        logger.warning(
            "relay: instance.{} 的备用实例 {} 在同一节点,忽略接力",
            primary.id,
            target.id,
        )
        return None
    if not instance_node_available(db, target):
        logger.info(
            "relay: instance.{} 的备用实例 {} 所在节点也不可用,无法接力",
            primary.id,
            target.id,
        )
        return None
    return target


# ============================================================
# 去重
# ============================================================
def has_recent_run(
    db: Session,
    instance_id: int,
    *,
    window_sec: int = RELAY_DEDUP_WINDOW_SEC,
) -> bool:
    """备用实例在去重窗口内是否已有执行(含正在跑的)。

    True 表示"它刚跑过/正在跑" → 不应再接力一次,防主备双跑。
    ``manual`` 手动触发不受本函数约束(只有接力路径会调它)。
    """
    since = _utcnow() - timedelta(seconds=max(0, window_sec))
    stmt = (
        select(Run.id)
        .where(Run.instance_id == instance_id, Run.started_at >= since)
        .limit(1)
    )
    if db.scalars(stmt).first() is not None:
        return True
    # 窗口外但仍在跑的 run(长任务:JM 全真浏览器签到可跑几分钟到小时级)
    stmt_inflight = (
        select(Run.id)
        .where(
            Run.instance_id == instance_id,
            Run.status.in_(_IN_FLIGHT_STATUSES),
        )
        .limit(1)
    )
    return db.scalars(stmt_inflight).first() is not None


# ============================================================
# 代班激活 / 回收
# ============================================================
def activate_relay(db: Session, *, standby: Instance, primary: Instance) -> bool:
    """把 ``standby`` 置为代班态(替 ``primary``)。

    幂等:已在替同一个主实例代班则不动,返回 False。
    调用方负责 ``db.commit()`` 与 ``scheduler.register(standby)``。

    :returns: 是否发生了状态变化
    """
    if (
        standby.relay_active_since is not None
        and standby.relay_source_instance_id == primary.id
    ):
        return False
    standby.relay_active_since = _utcnow()
    standby.relay_source_instance_id = primary.id
    db.flush()
    logger.info(
        "relay: 实例 {!r}(id={}) 开始代班,替 {!r}(id={})",
        standby.name,
        standby.id,
        primary.name,
        primary.id,
    )
    return True


def deactivate_relay(db: Session, standby: Instance) -> bool:
    """回收代班态。幂等:本来就不在代班返回 False。

    调用方负责 ``db.commit()`` 与 ``scheduler.register(standby)``
    (``enabled=False`` 时 register 会自动摘除 cron job)。
    """
    if standby.relay_active_since is None and standby.relay_source_instance_id is None:
        return False
    standby.relay_active_since = None
    standby.relay_source_instance_id = None
    db.flush()
    logger.info(
        "relay: 实例 {!r}(id={}) 结束代班,回到自身 enabled={} 状态",
        standby.name,
        standby.id,
        standby.enabled,
    )
    return True


def list_active_relays(db: Session) -> list[Instance]:
    """当前所有处于代班态的实例。"""
    return list(
        db.scalars(
            select(Instance).where(Instance.relay_active_since.is_not(None))
        ).all()
    )


# ============================================================
# cron 辅助
# ============================================================
def effective_cron(db: Session, instance: Instance) -> str | None:
    """实例的有效 cron:自身 ``cron_expr`` → 回落 ``script.default_cron``。

    与 :meth:`app.scheduler.engine.SchedulerService._register_inner` 的回落逻辑一致。
    代班期间用它判断备用实例能否靠自己的 cron 独立跑起来。
    """
    if instance.cron_expr:
        return instance.cron_expr
    script = db.get(Script, instance.script_id)
    if script is not None and script.default_cron:
        return script.default_cron
    return None


def standby_covers_schedule(db: Session, standby: Instance) -> bool:
    """代班中的备用实例是否已能靠自己的 cron 独立跑。

    True → 主实例的 ``scheduled`` 触发应被跳过(否则主备双跑)。
    False(备用实例没有任何有效 cron)→ 主实例仍需在 cron 时刻走派单时接力。
    """
    if standby.relay_active_since is None:
        return False
    return effective_cron(db, standby) is not None

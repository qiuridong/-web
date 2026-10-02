"""实例接力(故障转移)测试 — 2026-08-08。

覆盖:
1. 节点可用性判定(禁用 / 心跳陈旧 / local / 从未上线)
2. 备用实例校验规则(自己 / 跨脚本 / 同节点 / 接力链 / 不存在)
3. 目标解析(开关、目标节点也挂了的情况)
4. 代班激活 / 回收的幂等 + 调度放行(``schedulable``)
5. 去重窗口(近期已跑 / 正在跑)
6. 巡检任务:激活 / 回收(节点恢复、主实例禁用、关开关、改目标、主实例被删)
7. service 层:create/update 校验、关开关即时回收、删实例引用清理
8. 回归:``update_instance`` 应用 ``node_id``(此前被静默丢弃)

用真实 SQLite(临时文件)+ ORM,不 mock DB;不碰生产库。
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix="relay_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP) / 'test.sqlite3'}")
os.environ.setdefault("ENCRYPTION_KEY_PATH", str(Path(_TMP) / "key"))
os.environ.setdefault("APP_DATA_DIR", _TMP)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.exceptions import ValidationError  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models.instance import Instance  # noqa: E402
from app.db.models.node import Node  # noqa: E402
from app.db.models.run import Run  # noqa: E402
from app.db.models.script import Script  # noqa: E402
from app.services import relay_service  # noqa: E402


def _ago(seconds: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=seconds)


# ============================================================
# fixtures — 每个测试一个独立库
# ============================================================
@pytest.fixture()
def db():
    """独立临时 SQLite + session。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmpdir = tempfile.mkdtemp(prefix="relay_case_")
    engine = create_engine(f"sqlite:///{Path(tmpdir) / 'c.sqlite3'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def world(db):
    """建 local + 两个远程节点 + 一个脚本 + 主/备两个实例。

    主实例在 node A(enabled),备用实例在 node B(**禁用**,接力的典型形态)。
    """
    local = Node(id=1, slug="local", is_local=True, enabled=True)
    node_a = Node(id=2, slug="vps-a", enabled=True, last_seen_at=_ago(10))
    node_b = Node(id=3, slug="vps-b", enabled=True, last_seen_at=_ago(10))
    db.add_all([local, node_a, node_b])
    script = Script(
        slug="jmcomic",
        name="JM 签到",
        version="1.0.0",
        manifest_path=str(Path(_TMP) / "manifest.yaml"),
        manifest_hash="h1",
        fields_schema_json="[]",
        default_timeout_sec=300,
        default_cron="0 9 * * *",
        enabled=True,
    )
    db.add(script)
    db.flush()

    primary = Instance(
        script_id=script.id,
        name="JM-主",
        node_id=node_a.id,
        enabled=True,
        cron_expr="0 9 * * *",
        relay_enabled=True,
    )
    standby = Instance(
        script_id=script.id,
        name="JM-备用",
        node_id=node_b.id,
        enabled=False,
        cron_expr="0 9 * * *",
    )
    db.add_all([primary, standby])
    db.flush()
    primary.relay_target_instance_id = standby.id
    db.flush()
    db.commit()

    return {
        "db": db,
        "local": local,
        "node_a": node_a,
        "node_b": node_b,
        "script": script,
        "primary": primary,
        "standby": standby,
    }


# ============================================================
# 1. 节点可用性
# ============================================================
def test_node_available_fresh_heartbeat(world):
    assert relay_service.is_node_available(world["node_a"]) is True


def test_node_unavailable_when_heartbeat_stale(world):
    world["node_a"].last_seen_at = _ago(relay_service.RELAY_OFFLINE_THRESHOLD_SEC + 60)
    assert relay_service.is_node_available(world["node_a"]) is False


def test_node_unavailable_when_disabled(world):
    """被用户手动禁用的节点也算不可用 —— 维护期同样该接力。"""
    world["node_a"].enabled = False
    assert relay_service.is_node_available(world["node_a"]) is False


def test_local_node_always_available(world):
    assert relay_service.is_node_available(world["local"]) is True


def test_never_seen_node_unavailable(world):
    world["node_a"].last_seen_at = None
    assert relay_service.is_node_available(world["node_a"]) is False


def test_none_node_unavailable():
    assert relay_service.is_node_available(None) is False


def test_stale_but_within_threshold_still_available(world):
    """跨洋链路抖动:漏几个心跳但没到阈值 → 不接力(防误接力)。"""
    world["node_a"].last_seen_at = _ago(relay_service.RELAY_OFFLINE_THRESHOLD_SEC - 30)
    assert relay_service.is_node_available(world["node_a"]) is True


def test_instance_node_available_local_shortcut(world):
    """node_id 为 None / 1 → local,恒可用。"""
    db = world["db"]
    inst = world["primary"]
    inst.node_id = None
    assert relay_service.instance_node_available(db, inst) is True
    inst.node_id = 1
    assert relay_service.instance_node_available(db, inst) is True


# ============================================================
# 2. 备用实例校验
# ============================================================
def _validate(world, target_id: int):
    p = world["primary"]
    return relay_service.validate_relay_target(
        world["db"],
        instance_id=p.id,
        script_id=p.script_id,
        node_id=p.node_id,
        target_instance_id=target_id,
    )


def test_validate_accepts_same_script_other_node(world):
    got = _validate(world, world["standby"].id)
    assert got.id == world["standby"].id


def test_validate_rejects_self(world):
    with pytest.raises(ValidationError):
        _validate(world, world["primary"].id)


def test_validate_rejects_missing(world):
    with pytest.raises(ValidationError):
        _validate(world, 999999)


def test_validate_rejects_same_node(world):
    """同节点毫无意义 —— 节点掉线时两个一起失效。"""
    db = world["db"]
    same = Instance(
        script_id=world["script"].id,
        name="同节点实例",
        node_id=world["primary"].node_id,
        enabled=False,
    )
    db.add(same)
    db.flush()
    with pytest.raises(ValidationError):
        _validate(world, same.id)


def test_validate_rejects_cross_script(world):
    db = world["db"]
    other_script = Script(
        slug="cyanbug",
        name="大青虫",
        version="1.0.0",
        manifest_path=str(Path(_TMP) / "m2.yaml"),
        manifest_hash="h2",
        fields_schema_json="[]",
        default_timeout_sec=300,
        enabled=True,
    )
    db.add(other_script)
    db.flush()
    cross = Instance(
        script_id=other_script.id, name="别的脚本", node_id=3, enabled=False
    )
    db.add(cross)
    db.flush()
    with pytest.raises(ValidationError):
        _validate(world, cross.id)


def test_validate_rejects_relay_chain(world):
    """禁止 A→B→C:一次掉线级联唤醒,状态难回收。"""
    db = world["db"]
    chain = Instance(
        script_id=world["script"].id,
        name="链式",
        node_id=3,
        enabled=False,
        relay_target_instance_id=world["standby"].id,
    )
    db.add(chain)
    db.flush()
    with pytest.raises(ValidationError):
        _validate(world, chain.id)


def test_validate_treats_none_node_as_local(world):
    """node_id=None 与 node_id=1 都是 local,视为同节点。"""
    db = world["db"]
    p = world["primary"]
    p.node_id = None
    local_inst = Instance(
        script_id=world["script"].id, name="local 实例", node_id=1, enabled=False
    )
    db.add(local_inst)
    db.flush()
    with pytest.raises(ValidationError):
        _validate(world, local_inst.id)


# ============================================================
# 3. 目标解析
# ============================================================
def test_resolve_requires_switch_on(world):
    world["primary"].relay_enabled = False
    assert relay_service.resolve_relay_target(world["db"], world["primary"]) is None


def test_resolve_requires_target(world):
    world["primary"].relay_target_instance_id = None
    assert relay_service.resolve_relay_target(world["db"], world["primary"]) is None


def test_resolve_ok_even_though_standby_disabled(world):
    """**关键**:备用实例平时是禁用的,解析必须仍然认它。"""
    assert world["standby"].enabled is False
    got = relay_service.resolve_relay_target(world["db"], world["primary"])
    assert got is not None and got.id == world["standby"].id


def test_resolve_none_when_standby_node_also_down(world):
    world["node_b"].last_seen_at = _ago(relay_service.RELAY_OFFLINE_THRESHOLD_SEC + 60)
    assert relay_service.resolve_relay_target(world["db"], world["primary"]) is None


def test_resolve_none_when_target_deleted(world):
    db = world["db"]
    world["primary"].relay_target_instance_id = 424242
    db.flush()
    assert relay_service.resolve_relay_target(db, world["primary"]) is None


# ============================================================
# 4. 激活 / 回收 + 调度放行
# ============================================================
def test_activate_and_schedulable(world):
    db, primary, standby = world["db"], world["primary"], world["standby"]
    assert standby.schedulable is False  # 禁用 → 平时不调度
    assert relay_service.activate_relay(db, standby=standby, primary=primary) is True
    assert standby.relay_active is True
    assert standby.relay_source_instance_id == primary.id
    # 代班期间即使 enabled=False 也要被调度(接力核心)
    assert standby.schedulable is True


def test_activate_idempotent(world):
    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    assert relay_service.activate_relay(db, standby=standby, primary=primary) is False


def test_deactivate_restores_state(world):
    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    assert relay_service.deactivate_relay(db, standby) is True
    assert standby.relay_active is False
    assert standby.relay_source_instance_id is None
    assert standby.schedulable is False
    # 幂等
    assert relay_service.deactivate_relay(db, standby) is False


def test_enabled_instance_stays_schedulable_after_deactivate(world):
    """备用实例本来就是启用的 → 回收代班不该把它关掉。"""
    db, primary, standby = world["db"], world["primary"], world["standby"]
    standby.enabled = True
    relay_service.activate_relay(db, standby=standby, primary=primary)
    relay_service.deactivate_relay(db, standby)
    assert standby.enabled is True
    assert standby.schedulable is True


def test_list_active_relays(world):
    db, primary, standby = world["db"], world["primary"], world["standby"]
    assert relay_service.list_active_relays(db) == []
    relay_service.activate_relay(db, standby=standby, primary=primary)
    assert [i.id for i in relay_service.list_active_relays(db)] == [standby.id]


# ============================================================
# 5. 去重窗口
# ============================================================
def _add_run(db, instance_id: int, *, status="success", started_ago=60):
    run = Run(
        instance_id=instance_id,
        script_slug="jmcomic",
        trigger_type="relay",
        status=status,
        started_at=_ago(started_ago),
    )
    db.add(run)
    db.flush()
    return run


def test_no_recent_run_initially(world):
    assert relay_service.has_recent_run(world["db"], world["standby"].id) is False


def test_recent_run_within_window(world):
    _add_run(world["db"], world["standby"].id, started_ago=60)
    assert relay_service.has_recent_run(world["db"], world["standby"].id) is True


def test_run_outside_window_not_recent(world):
    """昨天跑过不该拦住今天 —— 否则备用实例第二天就不跑了。"""
    _add_run(world["db"], world["standby"].id, started_ago=86400)
    assert relay_service.has_recent_run(world["db"], world["standby"].id) is False


def test_inflight_run_outside_window_still_blocks(world):
    """JM 全真浏览器签到可跑很久 —— 正在跑的 run 无论多老都要拦。"""
    _add_run(
        world["db"], world["standby"].id, status="running", started_ago=86400
    )
    assert relay_service.has_recent_run(world["db"], world["standby"].id) is True


def test_other_instance_run_does_not_block(world):
    _add_run(world["db"], world["primary"].id, started_ago=60)
    assert relay_service.has_recent_run(world["db"], world["standby"].id) is False


# ============================================================
# 6. cron 覆盖判定
# ============================================================
def test_effective_cron_prefers_own(world):
    assert relay_service.effective_cron(world["db"], world["standby"]) == "0 9 * * *"


def test_effective_cron_falls_back_to_script_default(world):
    db, standby = world["db"], world["standby"]
    standby.cron_expr = None
    db.flush()
    assert relay_service.effective_cron(db, standby) == "0 9 * * *"


def test_effective_cron_none_when_no_cron_anywhere(world):
    db, standby, script = world["db"], world["standby"], world["script"]
    standby.cron_expr = None
    script.default_cron = None
    db.flush()
    assert relay_service.effective_cron(db, standby) is None


def test_standby_covers_schedule_only_when_active_and_cron(world):
    db, primary, standby = world["db"], world["primary"], world["standby"]
    assert relay_service.standby_covers_schedule(db, standby) is False
    relay_service.activate_relay(db, standby=standby, primary=primary)
    assert relay_service.standby_covers_schedule(db, standby) is True
    standby.cron_expr = None
    world["script"].default_cron = None
    db.flush()
    # 没有任何 cron → 备用无法自己跑,主实例仍需在 cron 时刻走派单时接力
    assert relay_service.standby_covers_schedule(db, standby) is False


# ============================================================
# 7. 巡检任务(tasks/relay.py)
# ============================================================
class _FakeScheduler:
    """记录 register 调用,免起真 APScheduler。"""

    def __init__(self) -> None:
        self.registered: list[int] = []

    def register(self, instance) -> None:  # noqa: ANN001
        self.registered.append(instance.id)


@pytest.fixture()
def patrol(monkeypatch, db):
    """把 tasks.relay 的 SessionLocal 指到测试 session,并跳过启动宽限。"""
    from contextlib import contextmanager

    from app.tasks import relay as relay_task

    @contextmanager
    def _fake_session():
        yield db

    monkeypatch.setattr(relay_task, "SessionLocal", _fake_session)
    # 绕过启动宽限(默认启动 5 分钟内跳过评估)
    monkeypatch.setattr(relay_task, "_STARTED_MONOTONIC", -10_000.0)
    sched = _FakeScheduler()
    monkeypatch.setattr(relay_task, "_get_scheduler", lambda: sched)
    # 通知走真实 dispatcher 会开新 session,这里静音掉(通知本身在别处验证)
    async def _noop(**kwargs):  # noqa: ANN001, ANN202
        return None

    monkeypatch.setattr(relay_task, "_notify", _noop)
    return relay_task, sched


def _run(coro):
    return asyncio.run(coro)


def test_patrol_activates_when_primary_node_down(world, patrol):
    relay_task, sched = patrol
    db, standby = world["db"], world["standby"]
    world["node_a"].last_seen_at = _ago(relay_service.RELAY_OFFLINE_THRESHOLD_SEC + 60)
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(standby)
    assert standby.relay_active is True
    assert standby.relay_source_instance_id == world["primary"].id
    # 备用实例的 cron job 要被挂上
    assert standby.id in sched.registered


def test_patrol_noop_when_primary_node_healthy(world, patrol):
    relay_task, sched = patrol
    _run(relay_task.relay_job())
    world["db"].refresh(world["standby"])
    assert world["standby"].relay_active is False
    assert sched.registered == []


def test_patrol_respects_startup_grace(world, patrol, monkeypatch):
    """面板刚重启时所有心跳都陈旧 —— 不能把备用实例误唤醒。"""
    relay_task, sched = patrol
    import time as _time

    monkeypatch.setattr(relay_task, "_STARTED_MONOTONIC", _time.monotonic())
    world["node_a"].last_seen_at = _ago(9999)
    world["db"].commit()

    _run(relay_task.relay_job())

    world["db"].refresh(world["standby"])
    assert world["standby"].relay_active is False


def test_patrol_skips_when_switch_off(world, patrol):
    relay_task, _ = patrol
    db = world["db"]
    world["primary"].relay_enabled = False
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(world["standby"])
    assert world["standby"].relay_active is False


def test_patrol_skips_when_primary_disabled(world, patrol):
    relay_task, _ = patrol
    db = world["db"]
    world["primary"].enabled = False
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(world["standby"])
    assert world["standby"].relay_active is False


def test_patrol_reclaims_when_node_recovers(world, patrol):
    relay_task, sched = patrol
    db, standby = world["db"], world["standby"]
    # 先让它代班
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()
    _run(relay_task.relay_job())
    db.refresh(standby)
    assert standby.relay_active is True

    # 节点恢复
    world["node_a"].last_seen_at = _ago(5)
    db.commit()
    _run(relay_task.relay_job())

    db.refresh(standby)
    assert standby.relay_active is False
    assert standby.enabled is False  # 回到用户设定的禁用态
    assert sched.registered.count(standby.id) >= 2  # 挂上 + 摘除各一次


def test_patrol_reclaims_when_primary_disabled_midway(world, patrol):
    relay_task, _ = patrol
    db, standby = world["db"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()
    _run(relay_task.relay_job())
    db.refresh(standby)
    assert standby.relay_active is True

    world["primary"].enabled = False
    db.commit()
    _run(relay_task.relay_job())

    db.refresh(standby)
    assert standby.relay_active is False


def test_patrol_reclaims_when_switch_turned_off_midway(world, patrol):
    relay_task, _ = patrol
    db, standby = world["db"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()
    _run(relay_task.relay_job())
    db.refresh(standby)
    assert standby.relay_active is True

    world["primary"].relay_enabled = False
    db.commit()
    _run(relay_task.relay_job())

    db.refresh(standby)
    assert standby.relay_active is False


def test_patrol_reclaims_orphan_when_primary_deleted(world, patrol):
    relay_task, _ = patrol
    db, standby = world["db"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()
    _run(relay_task.relay_job())
    db.refresh(standby)
    assert standby.relay_active is True

    # 直接从库里删掉主实例(模拟 orphan 状态)
    standby.relay_target_instance_id = None
    db.flush()
    db.delete(world["primary"])
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(standby)
    assert standby.relay_active is False


def test_patrol_ignores_local_primary(world, patrol):
    """主实例在 local(面板自身)→ 谈不上掉线,不该接力。"""
    relay_task, _ = patrol
    db = world["db"]
    world["primary"].node_id = 1
    # local 与备用实例不同节点,配置本身合法
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(world["standby"])
    assert world["standby"].relay_active is False


def test_patrol_no_activation_when_standby_node_also_down(world, patrol):
    relay_task, _ = patrol
    db = world["db"]
    world["node_a"].last_seen_at = _ago(9999)
    world["node_b"].last_seen_at = _ago(9999)
    db.commit()

    _run(relay_task.relay_job())

    db.refresh(world["standby"])
    assert world["standby"].relay_active is False


# ============================================================
# 8. service 层(instance_service)
# ============================================================
class _Payload:
    """轻量 payload 替身 —— 带 ``model_fields_set`` 以复现"显式 null vs 未提交"。"""

    def __init__(self, **kw) -> None:
        self.model_fields_set = set(kw.keys())
        defaults = {
            "name": None,
            "description": None,
            "cron_expr": None,
            "timeout_sec": None,
            "max_retries": None,
            "retry_interval_sec": None,
            "enabled": None,
            "config": None,
            "node_id": None,
            "relay_enabled": None,
            "relay_target_instance_id": None,
        }
        defaults.update(kw)
        for k, v in defaults.items():
            setattr(self, k, v)


@pytest.fixture()
def cipher():
    from app.core.crypto import FernetCipher
    from cryptography.fernet import Fernet

    # FernetCipher 收的是 key **列表**(MultiFernet,支持 rotation)
    return FernetCipher([Fernet.generate_key()])


def test_update_applies_relay_config(world, cipher):
    """开开关 + 指定备用实例。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]
    primary.relay_enabled = False
    primary.relay_target_instance_id = None
    db.flush()

    out = instance_service.update_instance(
        db,
        primary.id,
        _Payload(relay_enabled=True, relay_target_instance_id=standby.id),
        cipher,
    )
    assert out["relay_enabled"] is True
    assert out["relay_target_instance_id"] == standby.id
    # 响应带上备用实例名,前端不用再查一次
    assert out["relay_target_name"] == standby.name


def test_update_rejects_switch_on_without_target(world, cipher):
    from app.services import instance_service

    db, primary = world["db"], world["primary"]
    primary.relay_enabled = False
    primary.relay_target_instance_id = None
    db.flush()

    with pytest.raises(ValidationError):
        instance_service.update_instance(
            db, primary.id, _Payload(relay_enabled=True), cipher
        )


def test_update_explicit_null_clears_target(world, cipher):
    """显式传 null 要能清空(靠 model_fields_set 区分"未提交")。"""
    from app.services import instance_service

    db, primary = world["db"], world["primary"]

    out = instance_service.update_instance(
        db,
        primary.id,
        _Payload(relay_enabled=False, relay_target_instance_id=None),
        cipher,
    )
    assert out["relay_target_instance_id"] is None
    assert out["relay_enabled"] is False


def test_update_without_relay_keys_keeps_config(world, cipher):
    """只改名字不该动接力配置。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]

    out = instance_service.update_instance(
        db, primary.id, _Payload(name="改个名"), cipher
    )
    assert out["name"] == "改个名"
    assert out["relay_enabled"] is True
    assert out["relay_target_instance_id"] == standby.id


def test_update_rejects_same_node_target(world, cipher):
    from app.services import instance_service

    db, primary = world["db"], world["primary"]
    same = Instance(
        script_id=world["script"].id,
        name="同节点",
        node_id=primary.node_id,
        enabled=False,
    )
    db.add(same)
    db.flush()

    with pytest.raises(ValidationError):
        instance_service.update_instance(
            db,
            primary.id,
            _Payload(relay_enabled=True, relay_target_instance_id=same.id),
            cipher,
        )


def test_update_rejects_moving_primary_onto_standby_node(world, cipher):
    """主实例改到备用实例所在节点 → 接力失效,必须拦。"""
    from app.services import instance_service

    db, primary = world["db"], world["primary"]

    with pytest.raises(ValidationError):
        instance_service.update_instance(
            db, primary.id, _Payload(node_id=world["node_b"].id), cipher
        )


def test_update_applies_node_id_regression(world, cipher):
    """回归:PATCH 的 node_id 此前被 service 静默丢弃(前端每次保存都在丢节点变更)。"""
    from app.services import instance_service

    db, standby = world["db"], world["standby"]
    assert standby.node_id == world["node_b"].id

    out = instance_service.update_instance(
        db, standby.id, _Payload(node_id=1), cipher
    )
    assert out["node_id"] == 1
    db.refresh(standby)
    assert standby.node_id == 1


def test_update_rejects_unknown_node_id(world, cipher):
    from app.services import instance_service

    with pytest.raises(ValidationError):
        instance_service.update_instance(
            world["db"], world["standby"].id, _Payload(node_id=98765), cipher
        )


def test_update_rejects_disabled_node_id(world, cipher):
    from app.services import instance_service

    db = world["db"]
    world["node_b"].enabled = False
    db.flush()

    with pytest.raises(ValidationError):
        instance_service.update_instance(
            db, world["primary"].id, _Payload(node_id=world["node_b"].id), cipher
        )


def test_switching_off_relay_reclaims_active_standby(world, cipher):
    """关掉开关要**立即**收回代班,不能等巡检那一分钟。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.flush()
    assert standby.relay_active is True

    instance_service.update_instance(
        db,
        primary.id,
        _Payload(relay_enabled=False, relay_target_instance_id=None),
        cipher,
    )

    db.refresh(standby)
    assert standby.relay_active is False


def test_disable_standby_ends_relay(world, cipher):
    """用户手动禁用代班中的备用实例 → 代班必须结束,否则禁用形同无效。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]
    standby.enabled = True
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.flush()

    instance_service.disable_instance(db, standby.id, cipher=cipher)

    db.refresh(standby)
    assert standby.enabled is False
    assert standby.relay_active is False
    assert standby.schedulable is False


def test_delete_standby_clears_primary_relay_config(world):
    """备用实例被删 → 主实例的接力配置一并失效(不留悬空指针)。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]

    instance_service.delete_instance(db, standby.id)

    db.refresh(primary)
    assert primary.relay_target_instance_id is None
    assert primary.relay_enabled is False


def test_delete_primary_ends_standby_relay(world):
    """主实例被删 → 替它代班的备用实例结束代班。"""
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.flush()

    instance_service.delete_instance(db, primary.id)

    db.refresh(standby)
    assert standby.relay_active is False
    assert standby.relay_source_instance_id is None


def test_create_rejects_switch_on_without_target(world, cipher):
    from app.services import instance_service

    class _CreatePayload:
        script_slug = "jmcomic"
        name = "新实例"
        description = None
        cron_expr = None
        timeout_sec = None
        max_retries = 0
        retry_interval_sec = 60
        config: dict = {}
        node_id = 2
        relay_enabled = True
        relay_target_instance_id = None

    with pytest.raises(ValidationError):
        instance_service.create_instance(
            world["db"], payload=_CreatePayload(), cipher=cipher
        )


def test_create_with_relay_target(world, cipher):
    from app.services import instance_service

    class _CreatePayload:
        script_slug = "jmcomic"
        name = "新主实例"
        description = None
        cron_expr = "0 9 * * *"
        timeout_sec = None
        max_retries = 0
        retry_interval_sec = 60
        config: dict = {}
        node_id = 2
        relay_enabled = True
        relay_target_instance_id = None

    payload = _CreatePayload()
    payload.relay_target_instance_id = world["standby"].id

    out = instance_service.create_instance(
        world["db"], payload=payload, cipher=cipher
    )
    assert out["relay_enabled"] is True
    assert out["relay_target_instance_id"] == world["standby"].id


def test_list_and_detail_expose_relay_fields(world, cipher):
    from app.services import instance_service

    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.commit()

    items, total = instance_service.list_instances(db, script_slug="jmcomic")
    assert total == 2
    by_id = {i["id"]: i for i in items}
    assert by_id[primary.id]["relay_target_name"] == standby.name
    assert by_id[standby.id]["relay_active"] is True
    assert by_id[standby.id]["relay_source_name"] == primary.name

    detail = instance_service.get_instance_detail(db, standby.id, cipher)
    assert detail["relay_active"] is True
    assert detail["relay_active_since"] is not None


# ============================================================
# 9. 派单时接力(executor._dispatch_remote_run / _try_relay)
# ============================================================
@pytest.fixture()
def dispatch(monkeypatch, db):
    """把 executor 的 SessionLocal 指到测试 session,并拦住真正的 execute_run 递归。

    返回 ``(executor, calls, sched)``:``calls`` 记录"最终交给谁执行"。
    """
    from contextlib import contextmanager

    from app.scheduler import executor as ex

    @contextmanager
    def _fake_session():
        yield db

    monkeypatch.setattr(ex, "SessionLocal", _fake_session)

    calls: list[dict] = []

    async def _fake_execute_run(scheduler, instance_id, **kw):  # noqa: ANN001
        calls.append({"instance_id": instance_id, **kw})
        return 10_000 + instance_id

    # _try_relay 内部调 execute_run 把活交给备用实例 —— 拦住它只记录
    monkeypatch.setattr(ex, "execute_run", _fake_execute_run)

    # 通知静音(dispatcher 会开新 session)
    async def _noop(**kwargs):  # noqa: ANN001, ANN202
        return None

    monkeypatch.setattr(ex, "_dispatch_relay_notification", _noop)

    sched = _FakeScheduler()
    return ex, calls, sched


def _dispatch_remote(ex, sched, instance, *, trigger_type="scheduled", run_id=None):
    return asyncio.run(
        ex._dispatch_remote_run(
            scheduler=sched,
            instance_id=instance.id,
            pre_created_run_id=run_id,
            trigger_type=trigger_type,
            trigger_user_id=None,
            parent_run_id=None,
            attempt=1,
        )
    )


def _mk_pending_run(db, instance_id: int) -> Run:
    run = Run(
        instance_id=instance_id,
        script_slug="jmcomic",
        trigger_type="scheduled",
        status="pending",
        started_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.flush()
    return run


def test_dispatch_relays_when_node_down(world, dispatch):
    """核心场景:cron 到点,主节点掉线 → 当场交给备用实例(今天不漏签)。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    run = _mk_pending_run(db, primary.id)
    db.commit()

    _dispatch_remote(ex, sched, primary, run_id=run.id)

    # 交给了备用实例,且标记为 relay 触发、不允许再接力(杜绝链)
    assert len(calls) == 1
    assert calls[0]["instance_id"] == standby.id
    assert calls[0]["trigger_type"] == "relay"
    assert calls[0]["allow_relay"] is False

    # 主 run 标 cancelled 且写清去向
    db.refresh(run)
    assert run.status == "cancelled"
    assert "接力" in (run.result_message or "")
    assert standby.name in (run.result_message or "")

    # 代班已激活 + 备用实例的 cron job 挂上
    db.refresh(standby)
    assert standby.relay_active is True
    assert standby.id in sched.registered


def test_dispatch_relays_when_node_disabled(world, dispatch):
    ex, calls, _sched = dispatch
    db, primary = world["db"], world["primary"]
    world["node_a"].enabled = False
    db.commit()

    _dispatch_remote(ex, _FakeScheduler(), primary)

    assert len(calls) == 1
    assert calls[0]["instance_id"] == world["standby"].id


def test_dispatch_normal_when_node_healthy(world, dispatch):
    """节点健康 → 正常派单,不接力,run 保持 pending 等 agent 拉。"""
    ex, calls, sched = dispatch
    db, primary = world["db"], world["primary"]
    run = _mk_pending_run(db, primary.id)
    db.commit()

    got = _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    assert got == run.id
    db.refresh(run)
    assert run.status == "pending"
    assert run.host == "node:vps-a"


def test_dispatch_no_relay_when_not_configured(world, dispatch):
    """没开接力 → 保持历史行为:节点掉线时 run 留 pending 等 agent 回来。"""
    ex, calls, sched = dispatch
    db, primary = world["db"], world["primary"]
    primary.relay_enabled = False
    world["node_a"].last_seen_at = _ago(9999)
    run = _mk_pending_run(db, primary.id)
    db.commit()

    got = _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    assert got == run.id
    db.refresh(run)
    assert run.status == "pending"


def test_dispatch_cancels_when_node_disabled_and_no_relay(world, dispatch):
    """节点被禁用 + 没接力 → 仍标 cancelled(历史行为不变)。"""
    ex, calls, sched = dispatch
    db, primary = world["db"], world["primary"]
    primary.relay_enabled = False
    world["node_a"].enabled = False
    run = _mk_pending_run(db, primary.id)
    db.commit()

    _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    db.refresh(run)
    assert run.status == "cancelled"
    assert "node_disabled" in (run.result_message or "")


def test_dispatch_dedup_skips_when_standby_just_ran(world, dispatch):
    """备用实例刚跑过 → 不重复触发(主备同 cron 时防双签)。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    _add_run(db, standby.id, started_ago=60)
    run = _mk_pending_run(db, primary.id)
    db.commit()

    _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    db.refresh(run)
    assert run.status == "cancelled"
    assert "去重" in (run.result_message or "")
    # 去重也要激活代班(节点持续掉线时后续由备用 cron 接管)
    db.refresh(standby)
    assert standby.relay_active is True


def test_dispatch_skips_primary_when_standby_already_covers(world, dispatch):
    """代班已生效且备用有自己的 cron → 主实例的 scheduled 直接跳过,单一执行来源。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    relay_service.activate_relay(db, standby=standby, primary=primary)
    run = _mk_pending_run(db, primary.id)
    db.commit()

    _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    db.refresh(run)
    assert run.status == "cancelled"
    assert "代班" in (run.result_message or "")


def test_dispatch_still_relays_when_standby_has_no_cron(world, dispatch):
    """备用实例没有任何 cron → 它自己跑不起来,必须每次都由主实例 cron 驱动接力。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    standby.cron_expr = None
    world["script"].default_cron = None
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.commit()

    _dispatch_remote(ex, sched, primary)

    assert len(calls) == 1
    assert calls[0]["instance_id"] == standby.id


def test_dispatch_manual_relays_even_when_standby_covers(world, dispatch):
    """手动触发不受"备用已覆盖"的跳过逻辑影响 —— 用户点了就得跑。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.commit()

    _dispatch_remote(ex, sched, primary, trigger_type="manual")

    assert len(calls) == 1
    assert calls[0]["instance_id"] == standby.id


def test_dispatch_no_relay_when_standby_paused(world, dispatch):
    """备用实例被用户暂停 → 尊重暂停,不接力。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    standby.paused_until = datetime.now(timezone.utc) + timedelta(hours=2)
    run = _mk_pending_run(db, primary.id)
    db.commit()

    got = _dispatch_remote(ex, sched, primary, run_id=run.id)

    assert calls == []
    assert got == run.id
    db.refresh(run)
    assert run.status == "pending"  # 留 pending 等 agent 恢复


def test_standby_own_cron_skipped_when_relay_run_just_happened(world, monkeypatch, db):
    """备用侧双跑防护:代班中 + 去重窗口内已有执行 → 跳过它自己的 scheduled 触发。

    场景:主备 cron 都是 0 9 * * *,节点 08:59 掉线 —— 派单时接力触发一次,
    备用实例自己的 cron 又在同一分钟触发一次,必须只跑一次。
    """
    from contextlib import contextmanager

    from app.scheduler import executor as ex

    @contextmanager
    def _fake_session():
        yield db

    monkeypatch.setattr(ex, "SessionLocal", _fake_session)

    primary, standby = world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    # 接力刚刚跑过一次
    _add_run(db, standby.id, started_ago=30)
    run = _mk_pending_run(db, standby.id)
    db.commit()

    got = asyncio.run(
        ex.execute_run(None, standby.id, trigger_type="scheduled", pre_created_run_id=run.id)
    )

    assert got == run.id
    db.refresh(run)
    assert run.status == "cancelled"
    assert "去重" in (run.result_message or "")


def test_standby_own_cron_runs_next_day(world, monkeypatch, db):
    """去重窗口不能把第二天挡掉 —— 昨天跑过,今天照跑。"""
    from contextlib import contextmanager

    from app.scheduler import executor as ex

    @contextmanager
    def _fake_session():
        yield db

    monkeypatch.setattr(ex, "SessionLocal", _fake_session)

    primary, standby = world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    _add_run(db, standby.id, started_ago=86400)  # 24h 前
    db.commit()

    calls: list[int] = []

    async def _fake_dispatch(**kw):  # noqa: ANN003
        calls.append(kw["instance_id"])
        return 555

    monkeypatch.setattr(ex, "_dispatch_remote_run", _fake_dispatch)

    asyncio.run(ex.execute_run(None, standby.id, trigger_type="scheduled"))

    # 没被去重拦下,正常走到派单
    assert calls == [standby.id]


def test_relay_notification_uses_relay_template(world, db):
    """接力通知走 relay 模板 + relay 上下文(不是 run 模板)。"""
    from app.notifications import templates as tpl

    primary, standby = world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.flush()

    ctx = tpl.build_relay_context(
        primary=primary,
        standby=standby,
        script=world["script"],
        primary_node_slug="vps-a",
        standby_node_slug="vps-b",
    )
    title, body = tpl.render_relay_notification(None, ctx)

    assert standby.name in title
    assert primary.name in title
    assert "vps-a" in body
    assert "vps-b" in body
    assert world["script"].slug in body


def test_relay_custom_template_renders(world, db):
    """用户自定义模板能用 relay.* 字段。"""
    from app.notifications import templates as tpl

    ctx = tpl.build_relay_context(
        primary=world["primary"],
        standby=world["standby"],
        script=world["script"],
        primary_node_slug="vps-a",
        standby_node_slug="vps-b",
    )
    title, body = tpl.render_relay_notification(
        "接力: {{ relay.standby_name }}\n---\n替 {{ relay.primary_name }} @ {{ relay.primary_node_slug }}",
        ctx,
    )
    assert title == f"接力: {world['standby'].name}"
    assert f"替 {world['primary'].name} @ vps-a" in body


def test_sample_context_supports_relay_preview():
    """通知规则预览:relay 事件的自定义模板不能因 StrictUndefined 报错。"""
    from app.notifications import templates as tpl

    ctx = tpl.build_sample_context(event="relay_activated")
    title, _body = tpl.render_relay_notification(
        "{{ relay.standby_name }} / {{ relay.primary_node_slug }}\n---\nx", ctx
    )
    assert "jm-备用" in title


def test_dispatch_manual_ignores_dedup(world, dispatch):
    """手动触发不受去重窗口约束 —— 用户点了「立即运行」不能被静默吞掉。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    world["node_a"].last_seen_at = _ago(9999)
    _add_run(db, standby.id, started_ago=60)  # 刚跑过
    db.commit()

    _dispatch_remote(ex, sched, primary, trigger_type="manual")

    assert len(calls) == 1
    assert calls[0]["instance_id"] == standby.id


def test_trigger_instance_relays_when_node_unavailable(world, monkeypatch, cipher):
    """「立即运行」主实例、其节点已掉线 → 走 executor 接力,而不是留 pending 干等。

    此前远程实例的 manual 触发只建 pending run 就返回,等 agent poll —— 节点掉了
    就永远等下去,用户点了没任何反馈。
    """
    from app.services import instance_service

    db = world["db"]
    world["node_a"].last_seen_at = _ago(9999)
    db.commit()

    triggered: list[dict] = []

    class _Sched:
        def trigger_now(self, instance_id, **kw):  # noqa: ANN001
            triggered.append({"instance_id": instance_id, **kw})

    run_id = instance_service.trigger_instance(
        db, world["primary"].id, scheduler=_Sched()
    )

    # 交给了 executor(它内部会 _try_relay),而不是原地返回等 agent
    assert len(triggered) == 1
    assert triggered[0]["instance_id"] == world["primary"].id
    assert triggered[0]["pre_created_run_id"] == run_id


def test_trigger_instance_relays_even_when_node_disabled(world, monkeypatch, cipher):
    """节点被禁用 + 配了接力 → 不再直接报错,改走接力。"""
    from app.services import instance_service

    db = world["db"]
    world["node_a"].enabled = False
    db.commit()

    triggered: list[int] = []

    class _Sched:
        def trigger_now(self, instance_id, **kw):  # noqa: ANN001, ARG002
            triggered.append(instance_id)

    instance_service.trigger_instance(db, world["primary"].id, scheduler=_Sched())
    assert triggered == [world["primary"].id]


def test_trigger_instance_still_errors_on_disabled_node_without_relay(world, cipher):
    """节点禁用 + 没接力 → 保持历史行为:直接 422 拒绝。"""
    from app.services import instance_service

    db = world["db"]
    world["primary"].relay_enabled = False
    world["node_a"].enabled = False
    db.commit()

    class _Sched:
        def trigger_now(self, instance_id, **kw):  # noqa: ANN001, ARG002
            raise AssertionError("不该走到 executor")

    with pytest.raises(ValidationError):
        instance_service.trigger_instance(
            db, world["primary"].id, scheduler=_Sched()
        )


def test_trigger_instance_normal_remote_path_unchanged(world, cipher):
    """节点健康 → 仍走原路径:建 pending run + 标 host,等 agent poll(不碰 executor)。"""
    from app.services import instance_service

    db = world["db"]

    class _Sched:
        def trigger_now(self, instance_id, **kw):  # noqa: ANN001, ARG002
            raise AssertionError("健康节点不该走 executor")

    run_id = instance_service.trigger_instance(
        db, world["primary"].id, scheduler=_Sched()
    )
    run = db.get(Run, run_id)
    assert run.status == "pending"
    assert run.host == "node:vps-a"


def test_dispatch_reclaims_relay_when_node_back(world, dispatch):
    """节点恢复后第一次派单就收回代班,不等巡检那一分钟(防主备同分钟双跑)。"""
    ex, calls, sched = dispatch
    db, primary, standby = world["db"], world["primary"], world["standby"]
    relay_service.activate_relay(db, standby=standby, primary=primary)
    db.commit()
    assert standby.relay_active is True

    # 节点心跳新鲜
    world["node_a"].last_seen_at = _ago(5)
    db.commit()

    _dispatch_remote(ex, sched, primary)

    db.refresh(standby)
    assert standby.relay_active is False
    assert standby.id in sched.registered

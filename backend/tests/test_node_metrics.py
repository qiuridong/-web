"""节点资源指标服务测试(2026-08-25,/monitor 页)。

重点覆盖那些"看图看不出错、但数字是假的"的路径 —— 这类 bug 上线后极难发现,
因为曲线照样画得很漂亮:

1. **计数器归零**:agent 重启 / 网卡重置后 ``net_rx_bytes`` 从大数跳回小数。
   若不识别,做差得到巨大负值 → 图上一根反向尖峰,或被 abs 成假的流量高峰。
2. **采样空洞**:节点离线几小时后回来,相邻两点间隔几千秒。拿这个间隔算
   "平均速率"毫无意义(把几小时的流量摊成一个瞬时值)。
3. **空桶补零**:没有数据的时间段若补 0,图上会画出一条"跌到 0"的实线,
   看起来像宕机;必须是 null(断线)。
4. **CPU 首帧无基线**:``/proc/stat`` 差值法第一次必然算不出,不能当成 0%。
5. **字节字段量级**:网卡累计字节轻松超 int32(生产机实测 43GB),
   BigInteger 存取必须无损。
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import Base  # noqa: E402
from app.db.models.node import Node  # noqa: E402
from app.db.models.node_metric import NodeMetric  # noqa: E402
from app.schemas.node_metric import AgentMetricsPayload  # noqa: E402
from app.services import node_metric_service as svc  # noqa: E402


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@pytest.fixture()
def db():
    """独立临时 SQLite + session(同 test_relay 的写法)。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmpdir = tempfile.mkdtemp(prefix="nodemetric_case_")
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
def node(db):
    n = Node(id=2, slug="vps-a", enabled=True, last_seen_at=_utcnow())
    db.add(n)
    db.flush()
    return n


def _add(db, node_id: int, ts: datetime, **kw) -> NodeMetric:
    row = NodeMetric(node_id=node_id, ts=ts, **kw)
    db.add(row)
    db.flush()
    return row


# ============================================================
# 速率派生
# ============================================================
def test_rate_normal_case():
    now = _utcnow()
    # 30s 内收了 3000 字节 → 100 B/s
    assert svc._rate(4000, 1000, now, now - timedelta(seconds=30)) == 100.0


def test_rate_returns_none_on_counter_reset():
    """agent 重启导致累计值归零 —— 必须返回 None,不能是负数或 abs 后的假峰值。"""
    now = _utcnow()
    assert svc._rate(500, 9_000_000, now, now - timedelta(seconds=30)) is None


def test_rate_returns_none_when_gap_too_large():
    """节点离线数小时后回来,不能把几小时流量摊成一个瞬时速率。"""
    now = _utcnow()
    assert svc._rate(9_000_000, 1_000, now, now - timedelta(hours=3)) is None


def test_rate_returns_none_on_zero_or_negative_elapsed():
    now = _utcnow()
    assert svc._rate(2000, 1000, now, now) is None
    assert svc._rate(2000, 1000, now - timedelta(seconds=5), now) is None


def test_rate_returns_none_when_either_side_missing():
    now = _utcnow()
    assert svc._rate(None, 1000, now, now - timedelta(seconds=30)) is None
    assert svc._rate(1000, None, now, now - timedelta(seconds=30)) is None


# ============================================================
# record_metrics
# ============================================================
def test_record_metrics_skips_all_none_payload(db, node):
    """旧 agent / 非 Linux 采不到任何东西时不该写空行。"""
    assert svc.record_metrics(db, node.id, AgentMetricsPayload()) is None
    assert svc.latest_metric_row(db, node.id) is None


def test_record_metrics_writes_row_and_survives_bigint(db, node):
    """生产机实测网卡累计 43GB,远超 int32 —— 必须无损存取。"""
    big_rx = 43_431_179_568
    row = svc.record_metrics(
        db,
        node.id,
        AgentMetricsPayload(cpu_percent=12.5, net_rx_bytes=big_rx, mem_used=1, mem_total=2),
    )
    assert row is not None
    db.commit()
    fetched = svc.latest_metric_row(db, node.id)
    assert fetched is not None
    assert fetched.net_rx_bytes == big_rx
    assert fetched.cpu_percent == 12.5


def test_payload_clamps_cpu_and_drops_negatives():
    """异常值不该污染图表,也不该让整次心跳 422。"""
    p = AgentMetricsPayload(cpu_percent=150.0, mem_used=-5, tcp_count=-1)
    assert p.cpu_percent == 100.0
    assert p.mem_used is None
    assert p.tcp_count is None


def test_payload_ignores_unknown_fields():
    """agent 可能比后端新;多出的字段必须忽略而不是 422(否则心跳挂→误判离线)。"""
    p = AgentMetricsPayload.model_validate(
        {"cpu_percent": 5.0, "gpu_temp_c": 61, "future_thing": "x"}
    )
    assert p.cpu_percent == 5.0


# ============================================================
# /monitor 列表
# ============================================================
def test_monitor_item_has_no_metrics_for_legacy_agent(db, node):
    """没有任何采样(旧 agent)→ latest=None 且 metrics_supported=False。

    前端据此显示"需升级 agent",而不是显示 0%(会被误读成机器很闲)。
    """
    items = svc.build_monitor_items(db)
    item = next(i for i in items if i.id == node.id)
    assert item.latest is None
    assert item.metrics_supported is False


def test_monitor_item_derives_net_rate_from_last_two_points(db, node):
    now = _utcnow()
    _add(db, node.id, now - timedelta(seconds=30), net_rx_bytes=1_000, net_tx_bytes=500)
    _add(db, node.id, now, net_rx_bytes=4_000, net_tx_bytes=1_100)
    db.commit()

    item = next(i for i in svc.build_monitor_items(db) if i.id == node.id)
    assert item.metrics_supported is True
    assert item.latest is not None
    assert item.latest.net_rx_rate == 100.0   # 3000B / 30s
    assert item.latest.net_tx_rate == 20.0    # 600B  / 30s


def test_monitor_item_rate_is_none_with_single_point(db, node):
    """只有一个采样点算不出速率 —— 显示"—"而不是 0(0 会被读成"没流量")。"""
    _add(db, node.id, _utcnow(), net_rx_bytes=1_000)
    db.commit()
    item = next(i for i in svc.build_monitor_items(db) if i.id == node.id)
    assert item.latest is not None
    assert item.latest.net_rx_rate is None


def test_monitor_item_rate_none_after_agent_restart(db, node):
    """重启后累计值归零,不该画出反向尖峰。"""
    now = _utcnow()
    _add(db, node.id, now - timedelta(seconds=30), net_rx_bytes=9_000_000)
    _add(db, node.id, now, net_rx_bytes=1_200)
    db.commit()
    item = next(i for i in svc.build_monitor_items(db) if i.id == node.id)
    assert item.latest is not None
    assert item.latest.net_rx_rate is None


# ============================================================
# 历史曲线
# ============================================================
def test_series_empty_buckets_are_null_not_zero(db, node):
    """没数据的桶必须是 None。补 0 会画出假的"跌到 0",看起来像宕机。"""
    series = svc.build_metric_series(db, node.id, hours=1, buckets=12)
    assert len(series.ts) == 12
    assert all(v is None for v in series.cpu_percent)
    assert all(v is None for v in series.net_rx_rate)


def test_series_lengths_all_match(db, node):
    """前端把这些数组直接喂图表,长度必须严格一致。"""
    now = _utcnow()
    for i in range(5):
        _add(
            db,
            node.id,
            now - timedelta(minutes=i),
            cpu_percent=10.0 + i,
            mem_used=500,
            mem_total=1000,
            disk_used=250,
            disk_total=1000,
            load1=0.5,
        )
    db.commit()
    s = svc.build_metric_series(db, node.id, hours=1, buckets=60)
    n = len(s.ts)
    assert n == 60
    for arr in (
        s.cpu_percent,
        s.mem_percent,
        s.disk_percent,
        s.load1,
        s.net_rx_rate,
        s.net_tx_rate,
    ):
        assert len(arr) == n


def test_series_computes_percentages(db, node):
    now = _utcnow()
    _add(
        db,
        node.id,
        now - timedelta(seconds=10),
        mem_used=512,
        mem_total=1024,
        disk_used=256,
        disk_total=1024,
    )
    db.commit()
    s = svc.build_metric_series(db, node.id, hours=1, buckets=12)
    mem_vals = [v for v in s.mem_percent if v is not None]
    disk_vals = [v for v in s.disk_percent if v is not None]
    assert mem_vals == [50.0]
    assert disk_vals == [25.0]


def test_series_hours_and_buckets_are_clamped(db, node):
    """越界参数被夹住而不是抛错/拖垮查询。"""
    s = svc.build_metric_series(db, node.id, hours=999, buckets=99_999)
    assert s.hours == svc.METRIC_RETENTION_HOURS
    assert len(s.ts) <= 1440


def test_series_default_buckets_keep_30s_samples_contiguous(db, node):
    """未指定桶数时 1h 不能沿用 288 桶:12.5s 的桶比 30s 采样还窄,
    每个样本都被空桶隔开,断线策略下整条曲线画不出来。"""
    now = _utcnow()
    for i in range(1, 120):
        _add(db, node.id, now - timedelta(seconds=30 * i), cpu_percent=20.0)
    db.commit()
    s = svc.build_metric_series(db, node.id, hours=1)
    assert len(s.ts) == svc.default_buckets(1) == 60
    values = s.cpu_percent
    isolated = [
        i
        for i, v in enumerate(values)
        if v is not None
        and (i == 0 or values[i - 1] is None)
        and (i == len(values) - 1 or values[i + 1] is None)
    ]
    assert isolated == []
    assert svc.default_buckets(24) == svc.DEFAULT_BUCKETS


# ============================================================
# 保留期清理
# ============================================================
def test_purge_deletes_only_rows_outside_retention(db, node):
    now = _utcnow()
    _add(db, node.id, now - timedelta(hours=30), cpu_percent=1.0)   # 过期
    _add(db, node.id, now - timedelta(hours=26), cpu_percent=2.0)   # 过期
    _add(db, node.id, now - timedelta(hours=2), cpu_percent=3.0)    # 保留
    db.commit()

    deleted = svc.purge_old_metrics(db, hours=24)
    db.commit()
    assert deleted == 2

    remaining = svc.latest_metric_row(db, node.id)
    assert remaining is not None
    assert remaining.cpu_percent == 3.0


# ============================================================
# 本地节点采样任务
# ============================================================
def test_local_sampler_noop_without_local_node(db):
    """没有 is_local 节点时安全返回 False,不抛(否则会打挂整个 scheduler)。"""
    from app.tasks.node_metrics import sample_local_node_with_session

    assert sample_local_node_with_session(db) is False


def test_local_sampler_writes_row_on_linux_like_host(db, monkeypatch):
    """Linux 上应真的落一行。

    本机是 Windows(读不到 /proc)所以 collect() 会全 None,
    这里 mock 成生产机实测值,把"任务 → 服务 → 落库"这段胶水验穿 ——
    否则这条路径只有部署到 Linux 才第一次被执行。
    """
    from app.services import host_metrics
    from app.tasks import node_metrics as task_mod

    db.add(Node(id=1, slug="local", is_local=True, enabled=True))
    db.flush()

    monkeypatch.setattr(
        task_mod.host_metrics,
        "collect",
        lambda: host_metrics.HostMetrics(
            cpu_percent=0.42,
            mem_used=659_664_896,
            mem_total=2_057_805_824,
            disk_used=11_549_609_984,
            disk_total=42_182_569_984,
            net_rx_bytes=43_494_229_411,
            net_tx_bytes=49_086_490_439,
            load1=0.05,
            load5=0.11,
            load15=0.14,
            uptime_sec=643_847.9,
            process_count=154,
            tcp_count=36,
        ),
    )

    assert task_mod.sample_local_node_with_session(db) is True
    db.commit()

    row = svc.latest_metric_row(db, 1)
    assert row is not None
    assert row.cpu_percent == 0.42
    # 累计字节远超 int32,必须无损
    assert row.net_rx_bytes == 43_494_229_411


def test_local_sampler_skips_write_when_platform_unsupported(db, monkeypatch):
    """非 Linux(全 None)时不该写空行。"""
    from app.services import host_metrics
    from app.tasks import node_metrics as task_mod

    db.add(Node(id=1, slug="local", is_local=True, enabled=True))
    db.flush()
    monkeypatch.setattr(
        task_mod.host_metrics, "collect", lambda: host_metrics.HostMetrics()
    )

    assert task_mod.sample_local_node_with_session(db) is False
    assert svc.latest_metric_row(db, 1) is None

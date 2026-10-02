"""节点"在线"显示判定回归测试(2026-07-16 阈值 60s→150s 修复)。

背景:香港节点(跨洋链路)心跳 30s 一跳,单跳丢失/延迟常见;旧阈值 60s 只容
1 跳,丢 1 个心跳 UI 即闪"离线"误报。新阈值 150s = 5 个心跳周期,容忍连续
4 次丢失。通知告警不走本函数(tasks/node_health.py 300s+2 次确认,不受影响)。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.models.node import Node  # noqa: E402
from app.services.node_service import is_node_online  # noqa: E402


def _node(**kw) -> Node:
    defaults = dict(enabled=True, is_local=False)
    defaults.update(kw)
    return Node(**defaults)


def _ago(seconds: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(seconds=seconds)


def test_disabled_node_is_offline_even_if_fresh():
    assert is_node_online(_node(enabled=False, last_seen_at=_ago(1))) is False


def test_local_node_always_online():
    assert is_node_online(_node(is_local=True, last_seen_at=None)) is True


def test_never_seen_is_offline():
    assert is_node_online(_node(last_seen_at=None)) is False


def test_fresh_heartbeat_online():
    assert is_node_online(_node(last_seen_at=_ago(10))) is True


def test_one_lost_heartbeat_still_online():
    """核心修复断言:丢 1 跳(陈旧 ~90s)不得显示离线(旧 60s 阈值在此误报)。"""
    assert is_node_online(_node(last_seen_at=_ago(90))) is True


def test_within_threshold_boundary():
    assert is_node_online(_node(last_seen_at=_ago(149))) is True
    assert is_node_online(_node(last_seen_at=_ago(151))) is False


def test_naive_datetime_treated_as_utc():
    naive = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=30)
    assert is_node_online(_node(last_seen_at=naive)) is True


def test_long_dead_is_offline():
    assert is_node_online(_node(last_seen_at=_ago(19000))) is False

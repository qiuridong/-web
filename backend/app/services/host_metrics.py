"""宿主机资源指标采集 — 纯 stdlib,读 ``/proc`` + ``os`` 系统调用。

用途
----
- **本地节点(``is_local=1``,即主面板容器自己)** 的指标由本模块采集,
  写入 ``node_metrics``(见 ``app/tasks/node_metrics_sampler.py``)。
- 远程节点由 agent 端**同款实现**上报(``agent/signin_agent.py``
  的 ``_collect_node_metrics()``)。

为什么不上 psutil
----------------
agent 的硬约束是"stdlib 之外只依赖 httpx + PyYAML"(见 agent 文件头),
装 psutil 需要编译扩展,在最小化 VPS 上经常缺 gcc/python3-dev 直接装不上。
两端都读 ``/proc`` 就不引入任何依赖,而且口径完全一致 —— 面板上
本地节点与远程节点的数字可以直接横向比较。

**代价是这份逻辑在 agent 里有一份近乎相同的拷贝。** 这是刻意的:
agent 必须能单文件分发、不 import backend 任何模块。改动本文件的采集口径时
**务必同步改 agent 那份**,否则本地节点与远程节点的数字含义会悄悄分叉。

口径说明
--------
- ``cpu_percent``:``/proc/stat`` 两次采样的差值(非瞬时快照)。**首次调用返回
  None** —— 没有上一次的基线算不出占用率。调用方需容忍 None。
- ``mem_used``:``MemTotal - MemAvailable``。用 MemAvailable 而不是
  ``MemFree``,因为 Linux 会把空闲内存拿去做 page cache,MemFree 看起来
  永远很低,会误报"内存快满了"。
- ``disk_*``:只统计 ``/``。用 ``f_frsize`` 而非 ``f_bsize``(前者才是真实
  块大小);已用 = total - available,**不是** total - free —— free 含 root
  保留块,普通进程用不到,按 free 算会虚高。
- ``net_rx/tx_bytes``:``/proc/net/dev`` 累计值,**跳过 lo 与虚拟网卡**
  (veth/docker/br-/tun),否则容器流量会被重复计一遍。
- 速率不在这里算 —— 累计值存库,速率由查询侧对相邻两点做差(重启导致
  计数器归零的情况在查询侧识别并跳过,见 ``node_service.build_metric_series``)。

非 Linux(如开发机 Windows/macOS)读不到 ``/proc``,各字段返回 None,
不抛异常 —— 面板显示"指标不可用"即可,不能因此让心跳或采样任务失败。
"""
from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, asdict
from typing import Any

# ``/proc/net/dev`` 里要跳过的接口:回环 + 容器/隧道虚拟网卡
_SKIP_IFACE = re.compile(r"^(lo|veth|docker|br-|virbr|tun|tap|kube|cni|flannel)")


def collection_info() -> dict[str, Any]:
    """Report scope, not an unsupported claim that every /proc field is host-wide."""
    supported = sys.platform.startswith("linux")
    container = os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")
    scope = "unsupported" if not supported else "mixed" if container else "host"
    detail = (
        "此平台不支持 /proc 资源采集"
        if not supported
        else "容器混合口径：CPU/内存为宿主 /proc；进程/连接/流量为当前命名空间；磁盘仅根挂载点"
        if container
        else "当前主机口径：磁盘仅根挂载点，网络为过滤回环及容器/隧道接口后的累计量"
    )
    return {
        "schema_version": 1,
        "metrics_supported": supported,
        "sample_interval_sec": 30,
        "collection_scope": scope,
        "collection_scope_detail": detail,
    }


@dataclass
class HostMetrics:
    """一次采样的结果。字段为 None 表示该项在本平台/本次采样不可用。"""

    cpu_percent: float | None = None
    mem_used: int | None = None
    mem_total: int | None = None
    swap_used: int | None = None
    swap_total: int | None = None
    disk_used: int | None = None
    disk_total: int | None = None
    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None
    load1: float | None = None
    load5: float | None = None
    load15: float | None = None
    uptime_sec: float | None = None
    process_count: int | None = None
    tcp_count: int | None = None
    collection_error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------
# CPU:需要跨调用保留上一次的 jiffies 基线
# ---------------------------------------------------------------
# (total_jiffies, idle_jiffies, monotonic_ts)
_cpu_baseline: tuple[int, int, float] | None = None


def _read_cpu_percent() -> float | None:
    """``/proc/stat`` 差值法算 CPU 占用率。首次调用返回 None(无基线)。"""
    global _cpu_baseline
    try:
        with open("/proc/stat", encoding="ascii") as fh:
            first = fh.readline()
    except OSError:
        return None
    if not first.startswith("cpu "):
        return None

    parts = first.split()[1:]
    try:
        vals = [int(v) for v in parts]
    except ValueError:
        return None
    if len(vals) < 5:
        return None

    # user nice system idle iowait irq softirq steal ...
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
    # guest/guest_nice (fields 8/9) are already included in user/nice.
    total = sum(vals[:8])
    now = time.monotonic()

    prev = _cpu_baseline
    _cpu_baseline = (total, idle, now)
    if prev is None:
        return None

    d_total = total - prev[0]
    d_idle = idle - prev[1]
    if d_total <= 0:
        # 计数器回绕或采样间隔过短
        return None
    pct = (1.0 - d_idle / d_total) * 100.0
    return round(max(0.0, min(100.0, pct)), 2)


def _read_meminfo() -> tuple[int | None, int | None, int | None, int | None]:
    """返回 ``(mem_used, mem_total, swap_used, swap_total)``,单位 byte。"""
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            raw = fh.read()
    except OSError:
        return None, None, None, None

    fields: dict[str, int] = {}
    for line in raw.splitlines():
        key, _, rest = line.partition(":")
        val = rest.strip().split(" ")[0]
        try:
            # /proc/meminfo 单位是 kB
            fields[key] = int(val) * 1024
        except ValueError:
            continue

    mem_total = fields.get("MemTotal")
    mem_avail = fields.get("MemAvailable")
    mem_used = (
        mem_total - mem_avail
        if mem_total is not None and mem_avail is not None
        else None
    )
    swap_total = fields.get("SwapTotal")
    swap_free = fields.get("SwapFree")
    swap_used = (
        swap_total - swap_free
        if swap_total is not None and swap_free is not None
        else None
    )
    return mem_used, mem_total, swap_used, swap_total


def _read_disk(path: str = "/") -> tuple[int | None, int | None]:
    """返回 ``(disk_used, disk_total)``,单位 byte。"""
    try:
        st = os.statvfs(path)
    except (OSError, AttributeError):
        return None, None
    # f_frsize 才是真实块大小(f_bsize 是"首选 IO 块大小",可能不同)
    frsize = st.f_frsize or st.f_bsize
    total = st.f_blocks * frsize
    # 已用按 available 算:f_bfree 含 root 保留块,普通进程拿不到
    used = (st.f_blocks - st.f_bavail) * frsize
    return used, total


def _read_net_counters() -> tuple[int | None, int | None]:
    """返回 ``(net_rx_bytes, net_tx_bytes)`` 累计值,跳过 lo 与虚拟网卡。"""
    try:
        with open("/proc/net/dev", encoding="ascii") as fh:
            lines = fh.readlines()
    except OSError:
        return None, None

    rx = tx = 0
    found = False
    for line in lines[2:]:  # 前两行是表头
        name, _, rest = line.partition(":")
        iface = name.strip()
        if not iface or _SKIP_IFACE.match(iface):
            continue
        cols = rest.split()
        if len(cols) < 9:
            continue
        try:
            received, transmitted = int(cols[0]), int(cols[8])
        except ValueError:
            continue
        if received < 0 or transmitted < 0:
            continue
        rx += received
        tx += transmitted
        found = True
    if not found:
        return None, None
    return rx, tx


def _read_loadavg() -> tuple[float | None, float | None, float | None]:
    try:
        l1, l5, l15 = os.getloadavg()
    except (OSError, AttributeError):
        return None, None, None
    return round(l1, 2), round(l5, 2), round(l15, 2)


def _read_uptime() -> float | None:
    try:
        with open("/proc/uptime", encoding="ascii") as fh:
            return round(float(fh.read().split()[0]), 1)
    except (OSError, ValueError, IndexError):
        return None


def _read_process_count() -> int | None:
    """``/proc`` 下的纯数字目录数 = 进程数。"""
    try:
        return sum(1 for name in os.listdir("/proc") if name.isdigit())
    except OSError:
        return None


def _read_tcp_count() -> int | None:
    """``/proc/net/tcp`` + ``tcp6`` 的连接条数(减表头)。"""
    total = 0
    found = False
    for proc_file in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(proc_file, encoding="ascii") as fh:
                # 第一行是表头
                total += max(0, sum(1 for _ in fh) - 1)
            found = True
        except OSError:
            continue
    return total if found else None


def collect() -> HostMetrics:
    """采集一次。任何单项失败只让该项为 None,整体不抛异常。"""
    errors: list[str] = []

    def read(collector, fallback=None):
        try:
            return collector()
        except Exception:  # noqa: BLE001
            errors.append(collector.__name__)
            return fallback

    mem_used, mem_total, swap_used, swap_total = read(_read_meminfo, (None, None, None, None))
    disk_used, disk_total = read(_read_disk, (None, None))
    net_rx, net_tx = read(_read_net_counters, (None, None))
    load1, load5, load15 = read(_read_loadavg, (None, None, None))
    return HostMetrics(
        cpu_percent=read(_read_cpu_percent),
        mem_used=mem_used,
        mem_total=mem_total,
        swap_used=swap_used,
        swap_total=swap_total,
        disk_used=disk_used,
        disk_total=disk_total,
        net_rx_bytes=net_rx,
        net_tx_bytes=net_tx,
        load1=load1,
        load5=load5,
        load15=load15,
        uptime_sec=read(_read_uptime),
        process_count=read(_read_process_count),
        tcp_count=read(_read_tcp_count),
        collection_error="partial_collection" if errors else None,
    )

"""The standalone agent and local collector agree on synthetic /proc data."""
from __future__ import annotations

import importlib.util
import io
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import host_metrics


@pytest.fixture()
def agent(monkeypatch):
    source = Path(__file__).resolve().parents[2] / "agent" / "signin_agent.py"
    spec = importlib.util.spec_from_file_location("_monitor_agent_test", source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def _proc_fixture(monkeypatch, module, *, container=False):
    stat = iter([
        "cpu 100 0 100 800 0 0 0 0 50 0\n",
        "cpu 200 0 100 900 0 0 0 0 150 0\n",
    ])
    files = {
        "/proc/meminfo": "MemTotal: 1000 kB\nMemAvailable: 600 kB\nSwapTotal: 200 kB\nSwapFree: 150 kB\n",
        "/proc/net/dev": "header\nheader\nlo: 100 0 0 0 0 0 0 0 100 0\neth0: 1000 0 0 0 0 0 0 0 2000 0\nveth123: 9000 0 0 0 0 0 0 0 9000 0\n",
        "/proc/uptime": "123.4 456.7\n",
        "/proc/net/tcp": "header\nconnection\n",
        "/proc/net/tcp6": "header\n",
    }

    def read(path, *args, **kwargs):
        return io.StringIO(next(stat) if path == "/proc/stat" else files[path])

    monkeypatch.setattr(module, "open", read, raising=False)
    monkeypatch.setattr(module, "os", SimpleNamespace(
        getloadavg=lambda: (0.5, 0.25, 0.1),
        statvfs=lambda _: SimpleNamespace(f_frsize=1024, f_bsize=1024, f_blocks=100, f_bavail=70),
        listdir=lambda _: ["1", "2", "self"],
        path=SimpleNamespace(exists=lambda path: container and path == "/.dockerenv"),
    ))
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux", version="3.12.0 audit"))
    monkeypatch.setattr(module, "_cpu_baseline", None)


def test_agent_and_local_proc_numbers_match_and_guest_is_not_double_counted(agent, monkeypatch):
    _proc_fixture(monkeypatch, agent)
    _proc_fixture(monkeypatch, host_metrics)
    first_agent = agent._collect_node_metrics()
    first_local = host_metrics.collect().as_dict()
    assert "cpu_percent" not in first_agent
    assert first_local["cpu_percent"] is None
    second_agent = agent._collect_node_metrics()
    second_local = host_metrics.collect().as_dict()
    assert second_agent["cpu_percent"] == second_local["cpu_percent"] == 50.0
    for name in second_agent:
        assert second_agent[name] == second_local[name], name
    assert second_agent["mem_used"] == 400 * 1024
    assert second_agent["net_rx_bytes"] == 1000
    assert second_agent["tcp_count"] == 1


def test_agent_one_collector_failure_keeps_other_samples_and_reports_partial(agent, monkeypatch):
    _proc_fixture(monkeypatch, agent)

    def failed_cpu():
        raise RuntimeError("synthetic collector failure")

    monkeypatch.setattr(agent, "_metric_cpu_percent", failed_cpu)
    sample = agent._collect_node_metrics()
    assert sample["mem_total"] == 1000 * 1024
    assert sample["net_rx_bytes"] == 1000
    assert agent._collect_node_metadata()["monitoring"]["collection_error"] == "partial_collection"


def test_local_one_collector_failure_keeps_other_samples(monkeypatch):
    _proc_fixture(monkeypatch, host_metrics)

    def failed_cpu():
        raise RuntimeError("synthetic collector failure")

    monkeypatch.setattr(host_metrics, "_read_cpu_percent", failed_cpu)
    sample = host_metrics.collect()
    assert sample.cpu_percent is None
    assert sample.mem_total == 1000 * 1024
    assert sample.net_rx_bytes == 1000
    assert sample.collection_error == "partial_collection"


def test_agent_nan_and_oversize_optional_metrics_do_not_break_json_heartbeat(agent, monkeypatch):
    _proc_fixture(monkeypatch, agent)
    monkeypatch.setattr(agent, "_metric_cpu_percent", lambda: float("nan"))
    monkeypatch.setattr(agent, "_metric_meminfo", lambda: {"mem_used": 2**10000})
    sample = agent._collect_node_metrics()
    assert "cpu_percent" not in sample
    assert "mem_used" not in sample
    assert sample["net_rx_bytes"] == 1000


def test_collection_scope_is_honest_for_container_and_unsupported_platform(agent, monkeypatch):
    _proc_fixture(monkeypatch, agent, container=True)
    _proc_fixture(monkeypatch, host_metrics, container=True)
    assert agent._monitor_collection_info()["collection_scope"] == "mixed"
    assert host_metrics.collection_info()["collection_scope"] == "mixed"
    monkeypatch.setattr(agent, "sys", SimpleNamespace(platform="win32", version="3.12 audit"))
    assert agent._monitor_collection_info()["metrics_supported"] is False
    assert agent._monitor_collection_info()["collection_scope"] == "unsupported"


def test_heartbeat_collects_before_metadata_and_sends_without_real_network(agent, monkeypatch):
    _proc_fixture(monkeypatch, agent)
    stop = threading.Event()
    monkeypatch.setattr(agent, "_stop_event", stop)
    requests = []

    def post(path, *, json, timeout):
        requests.append((path, json, timeout))
        stop.set()
        return SimpleNamespace(status_code=200)

    instance = object.__new__(agent.Agent)
    instance.client = SimpleNamespace(post=post)
    instance.logger = SimpleNamespace(debug=lambda *args: None, warning=lambda *args: None)
    instance._start_heartbeat()
    instance._heartbeat_thread.join(timeout=2)
    assert not instance._heartbeat_thread.is_alive()
    assert len(requests) == 1
    path, body, _ = requests[0]
    assert path == "/api/v1/agent/heartbeat"
    assert body["version"] == agent.AGENT_VERSION
    assert body["metadata"]["monitoring"]["metrics_supported"] is True
    assert body["metrics"]["net_rx_bytes"] == 1000

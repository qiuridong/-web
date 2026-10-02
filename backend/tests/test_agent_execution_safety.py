"""Standalone Agent uses fake HTTP and harmless local child processes only."""
import importlib.util
import json
import sys
import time
from pathlib import Path

import httpx
import pytest


@pytest.fixture
def agent(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "agent" / "signin_agent.py"
    spec = importlib.util.spec_from_file_location("_audit_agent", source)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    config = module.AgentConfig(master_url="https://synthetic.invalid", node_token="sa_" + "a" * 43,
        scripts_dir=tmp_path / "scripts", data_dir=tmp_path / "data", python_bin=sys.executable,
        sandbox_runner=source.parents[1] / "backend" / "sandbox_runner.py")
    instance = module.Agent(config)
    monkeypatch.setattr(instance, "_ensure_script_synced", lambda slug: None)
    monkeypatch.setattr(instance, "_post_stdout", lambda *args: None)
    monkeypatch.setattr(instance, "_cancel_requested", lambda run: False)
    yield module, instance, tmp_path
    instance.client.close()


def script(agent, body):
    _, instance, _ = agent
    folder = instance.config.scripts_dir / "fixture"
    folder.mkdir(parents=True)
    (folder / "main.py").write_text(body, encoding="utf-8")
    return {"run_id": 1, "instance_id": 1, "script_slug": "fixture", "timeout_sec": 5,
            "config": {}, "env_passthrough": []}


def test_result_survives_lost_ack_and_agent_restart(agent):
    module, instance, _ = agent
    requests = []
    def lost_ack(request):
        requests.append(json.loads(request.content))
        raise httpx.ReadTimeout("synthetic lost acknowledgement", request=request)
    instance.client.close()
    instance.client = httpx.Client(base_url=instance.config.master_url, transport=httpx.MockTransport(lost_ack))
    payload = {"success": True, "status": "success", "message": "synthetic", "data": {}}
    instance._post_result(1, payload)
    assert len(list(instance._outbox.glob("*.json"))) == 1
    replacement = module.Agent(instance.config)
    replacement.client.close()
    def ack(request):
        requests.append(json.loads(request.content))
        return httpx.Response(204)
    replacement.client = httpx.Client(base_url=instance.config.master_url, transport=httpx.MockTransport(ack))
    try:
        assert replacement._flush_outbox()
        assert requests == [payload, payload]
        assert list(instance._outbox.glob("*.json")) == []
    finally:
        replacement.client.close()


def test_result_outbox_is_bound_to_control_plane_and_token(agent):
    module, instance, _ = agent
    from dataclasses import replace
    different = module.Agent(replace(instance.config, node_token="sa_" + "b" * 43))
    try:
        assert different._outbox != instance._outbox
    finally:
        different.client.close()


@pytest.mark.parametrize('version,accepted', [(1, False), (2, True)])
def test_agent_requires_receipt_capable_control_plane_before_accepting_work(agent, version, accepted):
    _, instance, _ = agent
    instance.client.close()
    instance.client = httpx.Client(base_url=instance.config.master_url,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            'execution_protocol_version': version, 'node_id': 2, 'node_slug': 'fixture'})))
    assert instance._sanity_check() is accepted


def test_bad_receipt_is_quarantined_without_blocking_valid_receipts(agent):
    _, instance, _ = agent
    instance._outbox.mkdir(parents=True)
    (instance._outbox / "1.json").write_text("not-json", encoding="utf-8")
    assert instance._flush_outbox()
    assert (instance._outbox / "1.rejected").exists()


@pytest.mark.parametrize('data,marker', [({'value': float('nan')}, '_unserializable'),
                                      ({'value': 'x' * 20000}, '_truncated')])
def test_invalid_optional_data_does_not_lose_terminal_receipt(agent, data, marker):
    _, instance, _ = agent
    captured = []
    def ack(request):
        captured.append(json.loads(request.content))
        return httpx.Response(204)
    instance.client.close()
    instance.client = httpx.Client(base_url=instance.config.master_url, transport=httpx.MockTransport(ack))
    instance._post_result(1, {'success': True, 'status': 'success', 'message': 'x'*600, 'data': data})
    assert captured[0]['data'] == {marker: True}
    assert len(captured[0]['message']) == 512
    assert list(instance._outbox.iterdir()) == []


def test_output_storage_is_bounded_even_for_long_lines(agent):
    module, *_ = agent
    output = module._TailBuffer(1024)
    for _ in range(100):
        output.append("synthetic" * 1000)
    assert output.truncated
    assert len(output.data) <= 1024


def test_environment_is_allowlisted_case_insensitively(agent, monkeypatch):
    module, _, _ = agent
    monkeypatch.setenv("AUDIT_SECRET", "synthetic-only")
    monkeypatch.setenv("DATABASE_URL", "synthetic-private")
    monkeypatch.setenv("FIXTURE_PUBLIC", "explicit")
    env = module._script_env({"script_slug": "fixture", "env_passthrough": ["database_url", "FIXTURE_PUBLIC"]}, "UTC")
    assert "AUDIT_SECRET" not in env and "DATABASE_URL" not in env
    assert env["FIXTURE_PUBLIC"] == "explicit"


def test_timeout_kills_descendants_and_does_not_expose_environment(agent, monkeypatch):
    _, instance, root = agent
    marker = root / "orphan-marker"
    child = "import time;from pathlib import Path;time.sleep(3);Path(" + repr(str(marker)) + ").write_text('orphan')"
    task = script(agent, "import os,subprocess,sys,time\ndef run(config,context):\n"
        "    print('SECRET='+os.getenv('AUDIT_SECRET','absent'),flush=True)\n"
        "    subprocess.Popen([sys.executable,'-c'," + repr(child) + "])\n"
        "    time.sleep(20)\n    return {'success': True}\n")
    task["timeout_sec"] = 1
    monkeypatch.setenv("AUDIT_SECRET", "synthetic-only")
    reports = []
    monkeypatch.setattr(instance, "_post_result", lambda run, payload: reports.append(payload))
    instance._execute(task)
    time.sleep(3)
    assert not marker.exists()
    assert reports[0]["status"] == "timeout"
    assert "SECRET=absent" in reports[0]["stdout"]


def test_agent_observes_cancel_and_reports_only_after_exit(agent, monkeypatch):
    _, instance, _ = agent
    task = script(agent, "import time\ndef run(config,context):\n    time.sleep(20)\n    return {'success': True}\n")
    monkeypatch.setattr(instance, "_cancel_requested", lambda run: True)
    reports = []
    monkeypatch.setattr(instance, "_post_result", lambda run, payload: reports.append(payload))
    instance._execute(task)
    assert reports[0]["status"] == "cancelled"
    assert reports[0]["success"] is False


def test_large_output_keeps_result_and_is_truncated_during_execution(agent, monkeypatch):
    _, instance, _ = agent
    task = script(agent, "def run(config,context):\n    print('x' * 700000)\n    return {'success': True, 'message': 'retained'}\n")
    reports = []
    monkeypatch.setattr(instance, "_post_result", lambda run, payload: reports.append(payload))
    instance._execute(task)
    assert reports[0]["status"] == "success"
    assert reports[0]["message"] == "retained"
    assert reports[0]["stdout_truncated"]
    assert len(reports[0]["stdout"].encode()) <= 262144

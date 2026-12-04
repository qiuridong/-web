"""COKLW 签到脚本 v1.2.0 离线回归测试。"""
from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COKLW_MAIN = ROOT / "scripts" / "coklw" / "main.py"
COKLW_MANIFEST = ROOT / "scripts" / "coklw" / "manifest.yaml"


def load_coklw_module():
    module_name = "coklw_main_under_test"
    spec = importlib.util.spec_from_file_location(module_name, COKLW_MAIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_normalize_base_url_and_dynamic_cookie_domain():
    """v1.2.0: 换域名后 cookie 必须写入对应域名,不再硬编码 coklw.net。"""
    ck = load_coklw_module()
    assert ck._normalize_base_url("") == "https://moeatlas.xyz"
    assert ck._normalize_base_url("https://example.org/") == "https://example.org"
    with pytest.raises(ck.CoklwError):
        ck._normalize_base_url("ftp://bad.host")

    client = httpx.Client()
    try:
        ck._load_cookie_into_jar(
            client,
            "wordpress_logged_in_abc=val1; wordpress_sec_abc=val2",
            base_url="https://moeatlas.xyz",
        )
        domains = {c.domain for c in client.cookies.jar}
        assert "moeatlas.xyz" in domains
        assert "coklw.net" not in domains
    finally:
        client.close()


def test_sanitize_cookie_strips_prefix_and_rejects_non_ascii():
    ck = load_coklw_module()
    assert ck._sanitize_cookie("Cookie: wordpress_logged_in_1=abc\r\n") == "wordpress_logged_in_1=abc"
    with pytest.raises(ck.CookieMissingError):
        ck._sanitize_cookie("wordpress_logged_in_1=中文脏字符")


def test_fetch_status_retries_transient_521_then_succeeds(monkeypatch):
    """瞬时 521/502 应自动退避重试并在恢复后成功。"""
    ck = load_coklw_module()
    monkeypatch.setattr(ck.time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(521, text="Web server is down", request=request)
        return httpx.Response(
            200,
            json={
                "_nonce": "abcdef123456",
                "user": {"name": "tester", "point": 100},
                "customPointSignDaily": {"signed": False},
            },
            request=request,
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        data = ck.fetch_status(client, logging.getLogger("t"), require_login=True)
    assert attempts["n"] == 2
    assert data["_nonce"] == "abcdef123456"


def test_fetch_status_does_not_retry_403_and_includes_domain_hint(monkeypatch):
    """403 不得重试(防触发风控),且报错应提示可能换域名。"""
    ck = load_coklw_module()
    monkeypatch.setattr(ck.time, "sleep", lambda _s: None)
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(403, text="", request=request)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        with pytest.raises(ck.CoklwError, match="403.*base_url"):
            ck.fetch_status(client, logging.getLogger("t"), require_login=True)
    assert attempts["n"] == 1


def test_dry_run_and_manifest_validation():
    ck = load_coklw_module()

    @dataclass
    class _Ctx:
        run_id: int = 0
        instance_id: int = 0
        timeout_sec: int | None = None
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("t"))

    res = ck.run({}, _Ctx())
    assert res.success is True and "dry-run" in res.message

    from app.plugins.manifest import parse_manifest

    manifest = parse_manifest(COKLW_MANIFEST)
    assert manifest.slug == "coklw"
    assert tuple(int(x) for x in manifest.version.split(".")) >= (1, 2, 0)
    data = yaml.safe_load(COKLW_MANIFEST.read_text(encoding="utf-8"))
    keys = [f["key"] for f in data["fields"]]
    assert "base_url" in keys

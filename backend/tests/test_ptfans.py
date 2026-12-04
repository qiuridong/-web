"""PTFans 签到脚本 v1.1.0 离线回归测试。"""
from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
PF_MAIN = ROOT / "scripts" / "ptfans" / "main.py"
PF_MANIFEST = ROOT / "scripts" / "ptfans" / "manifest.yaml"


def load_pf_module():
    module_name = "ptfans_main_under_test"
    spec = importlib.util.spec_from_file_location(module_name, PF_MAIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_parse_user_info_supports_upgraded_rank_classes():
    """v1.1.0: 解决线上 run 523 每天打 <unknown> 的 Bug(PowerUser_Name/CrazyUser_Name 等)。"""
    pf = load_pf_module()
    samples = [
        '<a href="userdetails.php?id=1001" class="PowerUser_Name"><b>alice</b></a>',
        "<a class='CrazyUser_Name' href='https://ptfans.cc/userdetails.php?id=1002'><b>bob</b></a>",
        '<a href="userdetails.php?id=1003" class="NexusMaster_Name">charlie</a>',
        '<a href="userdetails.php?id=1004" class="custom-rank"><b>dave</b></a>',
    ]
    expected = [(1001, "alice"), (1002, "bob"), (1003, "charlie"), (1004, "dave")]
    for html, (uid, uname) in zip(samples, expected, strict=True):
        info = pf._parse_user_info(html)
        assert info["user_id"] == uid
        assert info["username"] == uname


def test_sanitize_cookie_and_cookie_jar():
    pf = load_pf_module()
    cleaned = pf._sanitize_cookie("Cookie: c_secure_pass=abc123; extra=1\r\n")
    assert cleaned == "c_secure_pass=abc123; extra=1"
    pf._validate_cookie(cleaned)
    with pytest.raises(pf.CookieMissingError):
        pf._sanitize_cookie("c_secure_pass=中文")

    client = httpx.Client()
    try:
        pf._load_cookie_into_jar(client, cleaned)
        assert client.cookies.get("c_secure_pass", domain="ptfans.cc") == "abc123"
    finally:
        client.close()


def test_fetch_index_retries_521_and_does_not_retry_cf_challenge(monkeypatch):
    pf = load_pf_module()
    monkeypatch.setattr(pf.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def handler_521(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(521, text="origin down", request=request)
        return httpx.Response(200, text='<a href="logout.php">退出</a>', request=request)

    with httpx.Client(transport=httpx.MockTransport(handler_521)) as client:
        html = pf.fetch_index(client, logging.getLogger("t"))
    assert calls["n"] == 2
    assert "logout.php" in html

    cf_calls = {"n": 0}

    def handler_cf(request: httpx.Request) -> httpx.Response:
        cf_calls["n"] += 1
        return httpx.Response(503, text="<title>Just a moment...</title>cloudflare challenge", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler_cf)) as client:
        with pytest.raises(pf.CloudflareBlockError):
            pf.fetch_index(client, logging.getLogger("t"))
    assert cf_calls["n"] == 1


def test_fetch_index_redirect_to_login_raises_not_logged_in():
    pf = load_pf_module()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index.php":
            return httpx.Response(302, headers={"Location": "https://ptfans.cc/login.php"}, request=request)
        return httpx.Response(200, text="<html>login</html>", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        with pytest.raises(pf.NotLoggedInError):
            pf.fetch_index(client, logging.getLogger("t"))


def test_dry_run_and_manifest_validation():
    pf = load_pf_module()

    @dataclass
    class _Ctx:
        run_id: int = 0
        instance_id: int = 0
        timeout_sec: int | None = None
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("t"))

    res = pf.run({}, _Ctx())
    assert res.success is True and "dry-run" in res.message

    from app.plugins.manifest import parse_manifest

    manifest = parse_manifest(PF_MANIFEST)
    assert manifest.slug == "ptfans"
    assert tuple(int(x) for x in manifest.version.split(".")) >= (1, 1, 0)

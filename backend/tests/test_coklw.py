"""COKLW 签到脚本 v1.2.1 离线回归测试。"""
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
    with httpx.Client(transport=transport) as client, pytest.raises(
        ck.CoklwError, match=r"403.*base_url"
    ):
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


def test_cookie_cache_persisted_on_login_and_reused_next_run(tmp_path, monkeypatch):
    """v1.2.1: 账密登录成功后落盘 cookie_cache.json(0600)，下次运行优先复用缓存免登录；缓存过期后自动回退重登并刷新。"""
    ck = load_coklw_module()
    monkeypatch.setattr(ck.time, "sleep", lambda _s: None)

    state = {"valid_token": "tok_login_v1", "login_calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        cookie_hdr = request.headers.get("cookie", "")
        if f"action={ck.LOGIN_ACTION}" in url_str:
            state["login_calls"] += 1
            new_tok = f"tok_login_v{state['login_calls']}"
            state["valid_token"] = new_tok
            return httpx.Response(
                200,
                json={"code": 0, "data": {"user": {"name": "cache_user", "point": 88}}},
                headers=[
                    (
                        "set-cookie",
                        f"wordpress_logged_in_hash123={new_tok}; Path=/; Domain=moeatlas.xyz",
                    )
                ],
                request=request,
            )
        if f"action={ck.STATUS_ACTION}" in url_str:
            is_authed = f"wordpress_logged_in_hash123={state['valid_token']}" in cookie_hdr
            payload = {"_nonce": "nonce_ok_12345"}
            if is_authed:
                payload["user"] = {"name": "cache_user", "point": 88}
                payload["customPointSignDaily"] = {"signed": False}
            return httpx.Response(200, json=payload, request=request)
        if f"action={ck.SIGN_ACTION}" in url_str:
            return httpx.Response(
                200,
                json={"code": 0, "msg": "成功获取了签到奖励,你是第 42 个签到勇士!"},
                request=request,
            )
        return httpx.Response(404, request=request)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        ck.httpx,
        "Client",
        lambda **kw: orig_client(transport=transport, **kw),
    )

    @dataclass
    class _Ctx:
        run_id: int = 101
        instance_id: int = 7
        data_dir: str = str(tmp_path)
        timeout_sec: int = 60
        trigger_type: str = "manual"
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("t_cache"))

    cfg = {"account": "user@example.com", "password": "secret", "random_delay_sec": 0}

    # 第 1 次：无缓存 -> 自动登录并写入 cookie_cache.json
    res1 = ck.run(cfg, _Ctx(run_id=101))
    assert res1.success is True
    assert res1.data["already_signed"] is False
    assert state["login_calls"] == 1
    cache_file = tmp_path / "cookie_cache.json"
    assert cache_file.is_file()
    assert "tok_login_v1" in cache_file.read_text(encoding="utf-8")

    # 第 2 次：缓存仍有效 -> 直接命中缓存，不调登录接口
    res2 = ck.run(cfg, _Ctx(run_id=102))
    assert res2.success is True
    assert state["login_calls"] == 1

    # 第 3 次：服务端令旧 token 失效 -> 缓存失效后自动重新登录并刷新缓存文件
    state["valid_token"] = "invalidated_on_server"
    res3 = ck.run(cfg, _Ctx(run_id=103))
    assert res3.success is True
    assert state["login_calls"] == 2
    assert "tok_login_v2" in cache_file.read_text(encoding="utf-8")


def test_sign_response_prioritizes_already_signed_and_structured_error(monkeypatch):
    """v1.2.1: 签到接口返回“今日已签到”时应优先判定 already_signed=True；失败时返回结构化诊断字段。"""
    ck = load_coklw_module()

    def handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        if f"action={ck.STATUS_ACTION}" in url_str:
            return httpx.Response(
                200,
                json={
                    "_nonce": "nonce_abc12345",
                    "user": {"name": "tester", "point": 120},
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={"code": 0, "msg": "您今日已签到，明天再来吧"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        ck.httpx,
        "Client",
        lambda **kw: orig_client(transport=transport, **kw),
    )

    @dataclass
    class _Ctx:
        run_id: int = 1
        instance_id: int = 1
        timeout_sec: int = 30
        trigger_type: str = "manual"
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("t_sign"))

    res = ck.run({"cookie": "wordpress_logged_in_abc=ok"}, _Ctx())
    assert res.success is True
    assert res.data["already_signed"] is True

    # 缺失凭证时返回结构化 stage / error_class / suggestion
    fail_res = ck.run({}, _Ctx())
    assert fail_res.success is False
    assert fail_res.data["stage"] == "config_check"
    assert fail_res.data["error_class"] == "CookieMissingError"
    assert fail_res.data["suggestion"]

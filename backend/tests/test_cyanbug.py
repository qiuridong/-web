"""大青虫(cyanbug)签到脚本 v1.0.0 离线回归测试。

HTML 片段取自 `D:\\大青虫.har`(2026-07-16 实抓)的真实响应结构,已脱敏
(user_id/用户名替换为假值,正则契约不变):
- 未签导航: <a href="attendance.php" class="nav-btn">[签到得魔力]</a>       (href 在前)
- 已签导航: <a class="nav-btn" href="attendance.php">[签到已得100, 补签卡: 0]</a>  (class 在前,"已得"后无空格)
- 用户名:   class='User_Name'(单引号)+ 绝对 URL href
- 魔力值:   mybonus.php 链接文本 `魔力值 使用:3,009.6`(千分位逗号)
- 时魔:     <font class='color_mybonus'>当前时魔:</font>36.744
- 签到成功: <h2 align="left">签到成功</h2> + 全角逗号/冒号详情段 + 补签卡
"""
from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CB_MAIN = ROOT / "scripts" / "cyanbug" / "main.py"
CB_MANIFEST = ROOT / "scripts" / "cyanbug" / "manifest.yaml"


def load_cb_module():
    module_name = "cyanbug_main_under_test"
    spec = importlib.util.spec_from_file_location(module_name, CB_MAIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


# ---- HAR 实抓结构的脱敏样本 ----

NAV_NOT_SIGNED = (
    '\t <a href="attendance.php" class="nav-btn">[签到得魔力]</a>'
    "\t<!-- 魔力相关 -->\n"
    "        \t<a class='nav-btn' href=\"mybonus.php\">魔力值 使用:3,009.6</a>\n"
)

NAV_SIGNED = (
    '\t <a class="nav-btn" href="attendance.php">[签到已得100, 补签卡: 0]</a>'
    "\t<!-- 魔力相关 -->\n"
    "        \t<a class='nav-btn' href=\"mybonus.php\">魔力值 使用:3,109.6</a>\n"
)

USER_BLOCK = (
    '<span class="nowrap"><a  href="https://cyanbug.net/userdetails.php?id=12345"'
    " class='User_Name'><b>tester</b></a></span>\t\t"
    "<!-- 退出 -->\n\t<a class='nav-btn' href=\"logout.php\">退出</a>\n"
    "<font class='color_mybonus'>当前时魔:</font>36.744\t\t<!-- 可连接和连接数 -->\n"
)

INDEX_NOT_SIGNED = "<html><body>" + USER_BLOCK + NAV_NOT_SIGNED + "</body></html>"
INDEX_SIGNED = "<html><body>" + USER_BLOCK + NAV_SIGNED + "</body></html>"

ATTENDANCE_OK = (
    "<html><body>" + USER_BLOCK + NAV_SIGNED
    + '<h2 align="left">签到成功</h2>'
    + '<table width="100%" border="1" cellspacing="0" cellpadding="10"><tr>'
    + '<td class="text" ><p>这是您的第 <b>5</b> 次签到，已连续签到 <b>1</b> 天，'
    + "本次签到获得 <b>100</b> 个魔力值。点击白色背景的圆点进行补签。"
    + '你目前拥有补签卡 <b>0</b> 张。<span style="float:right">'
    + "今日签到排名：<b>3017</b> / <b>3017</b></span></p></td></tr></table>"
    + "</body></html>"
)

LOGIN_PAGE = (
    '<html><body><form method="post" action="takelogin.php">'
    '<input name="username" /><input name="password" type="password" />'
    "</form></body></html>"
)


# ---- 顶部导航签到状态识别 ----

def test_nav_not_signed_detected():
    cb = load_cb_module()
    signed, gain, cards = cb._check_signed_status(INDEX_NOT_SIGNED)
    assert signed is False
    assert gain is None and cards is None


def test_nav_signed_detected_with_no_space_and_cards():
    """大青虫「签到已得100」无空格 + class 在 href 前的属性顺序,都必须识别。"""
    cb = load_cb_module()
    signed, gain, cards = cb._check_signed_status(INDEX_SIGNED)
    assert signed is True
    assert gain == 100.0
    assert cards == 0


def test_nav_unknown_returns_none():
    cb = load_cb_module()
    signed, gain, cards = cb._check_signed_status("<html><body>improvised</body></html>")
    assert signed is None


# ---- 用户信息解析(单引号 class / 绝对 URL / 千分位 / 时魔) ----

def test_parse_user_info_single_quote_class_and_comma_bonus():
    cb = load_cb_module()
    info = cb._parse_user_info(INDEX_NOT_SIGNED)
    assert info["user_id"] == 12345
    assert info["username"] == "tester"
    assert info["bonus"] == 3009.6
    assert info["bonus_per_hour"] == 36.744


# ---- 登录态判定 ----

def test_logged_in_detection():
    cb = load_cb_module()
    assert cb._check_logged_in(INDEX_NOT_SIGNED) is True
    assert cb._check_logged_in(LOGIN_PAGE) is False
    assert cb._check_logged_in("<html><body>nothing here</body></html>") is False


# ---- attendance.php 签到成功响应解析 ----

def test_sign_ok_h2_and_details():
    cb = load_cb_module()
    assert cb.RE_SIGN_OK_H2.search(ATTENDANCE_OK)
    out = cb._parse_sign_result(ATTENDANCE_OK)
    assert out == {
        "bonus_gained": 100.0,
        "total_times": 5,
        "continuous_days": 1,
        "today_rank": 3017,
        "retro_cards": 0,
    }


def test_signed_already_keywords():
    cb = load_cb_module()
    assert cb._signed_already_in_text("<p>您今天已经签过到了,请明天再来</p>") is True
    assert cb._signed_already_in_text(ATTENDANCE_OK) is False


# ---- Cloudflare 拦截识别 ----

def test_cloudflare_challenge_detection():
    cb = load_cb_module()
    cf_html = "<html><title>Just a moment...</title>cloudflare challenge</html>"
    try:
        cb._detect_cloudflare_challenge(cf_html, 403)
        raise AssertionError("应当抛 CloudflareBlockError")
    except cb.CloudflareBlockError:
        pass
    # 业务 200 页面不得误判
    cb._detect_cloudflare_challenge(ATTENDANCE_OK, 200)


# ---- cookie 校验 + dry-run 短路 ----

def test_cookie_validation():
    cb = load_cb_module()
    try:
        cb._validate_cookie("")
        raise AssertionError("空 cookie 应当抛 CookieMissingError")
    except cb.CookieMissingError:
        pass
    try:
        cb._validate_cookie("other=1; foo=bar")
        raise AssertionError("缺 c_secure_pass 应当抛 CookieMissingError")
    except cb.CookieMissingError:
        pass
    cb._validate_cookie("c_secure_pass=abc123")  # 不抛即过


def test_dry_run_short_circuit():
    """上传/在线编辑校验走 run_id=0 instance_id=0,必须无网络直接返回 success。"""
    cb = load_cb_module()

    @dataclass
    class _Ctx:
        run_id: int = 0
        instance_id: int = 0
        timeout_sec: int = 60
        logger: logging.Logger = field(
            default_factory=lambda: logging.getLogger("cyanbug-test")
        )

    result = cb.run({}, _Ctx())
    assert result.success is True
    assert "dry-run" in result.message


def test_parse_user_info_upgraded_rank_classes():
    """v1.1.0: 升级后 class 变为 PowerUser_Name/CrazyUser_Name 等也能正确提取用户名。"""
    cb = load_cb_module()
    html = (
        "<a class='EliteUser_Name' href='https://cyanbug.net/userdetails.php?id=9999'>"
        "<b>vipuser</b></a>"
    )
    info = cb._parse_user_info(html)
    assert info["user_id"] == 9999
    assert info["username"] == "vipuser"


def test_fetch_index_retries_transient_521(monkeypatch):
    """生产曾遇 4 次 HTTP 521/500 断签:v1.1.0 对瞬时 521 自动退避重试。"""
    import httpx
    cb = load_cb_module()
    monkeypatch.setattr(cb.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(521, text="Web server is down", request=request)
        return httpx.Response(200, text=INDEX_NOT_SIGNED, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        html = cb.fetch_index(client, logging.getLogger("t"))
    assert calls["n"] == 2
    assert "tester" in html


def test_sanitize_cookie_handles_prefix_and_non_ascii():
    import pytest
    cb = load_cb_module()
    assert cb._sanitize_cookie("Cookie: c_secure_pass=ok123\r\n") == "c_secure_pass=ok123"
    with pytest.raises(cb.CookieMissingError):
        cb._sanitize_cookie("c_secure_pass=非法中文")


# ---- manifest 契约 ----

def test_manifest_parses_and_fields():
    data = yaml.safe_load(CB_MANIFEST.read_text(encoding="utf-8"))
    assert data["slug"] == "cyanbug"
    assert tuple(int(x) for x in str(data["version"]).split(".")) >= (1, 1, 0)
    assert data["icon"] == "icon.svg"
    keys = [f["key"] for f in data["fields"]]
    assert keys == ["cookie", "random_delay_sec", "user_agent", "skip_if_signed"]
    cookie_field = data["fields"][0]
    assert cookie_field["type"] == "secret"
    assert cookie_field["required"] is True
    # timeout 必须 ≥ 默认随机延迟 + 60(否则会被主程序超时强杀)
    delay_field = data["fields"][1]
    assert data["default_timeout_sec"] >= delay_field["default"] + 60

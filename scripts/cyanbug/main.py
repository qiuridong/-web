"""大青虫(CyanBug)每日签到 — https://cyanbug.net/

实现方案:用户提供已登录 cookie(`c_secure_pass`),脚本走 NexusPHP 标准签到流程。
与 ptfans 脚本同源(两站同为 NexusPHP + Cloudflare),按大青虫实抓 HAR 适配了
用户名/魔力值/时魔/补签卡的解析正则。

流程
----
1. GET `/index.php` —— 读用户名 + 顶部 `[签到已得X, 补签卡: Y]` 或 `[签到得魔力]` 文本
   - 已签到当天显示 `[签到已得X, 补签卡: Y]` → 跳过(若 skip_if_signed=true)
   - 未签到显示 `[签到得魔力]` → 继续到第 2 步
2. GET `/attendance.php` —— NexusPHP 此请求即完成今日签到
   - 响应主体含 `<h2>签到成功</h2>` + `本次签到获得 <b>N</b> 个魔力值` → success
   - 响应主体含 `<h2>签到失败</h2>` 或其它错误 → failure(透传 HTML 摘录)
3. 解析连续签到天数 + 排名 + 总次数 + 补签卡填入 RunResult.data

v1.1.0 维护修复:
- 对源站瞬时 500/502/503/504/520-525(生产曾发生 4 次 HTTP 521/500 断签)与网络传输异常增加有界退避重试(绝不重试 CF 拦截页)
- 升级 RE_USERNAME 兼容所有 NexusPHP 用户等级 class(*_Name)与单双引号/属性顺序,防止升级后变 <unknown>
- Cookie 改由 CookieJar 加载(保留服务端 Set-Cookie)并清洗误粘的 Cookie: 前缀/换行/非 ASCII 字符
- 重定向至 login.php 直接判为 NotLoggedInError;兜底 manual 触发跳延迟与 timeout_sec=None

接口常量从 HAR(`D:\\大青虫.har`,2026-07-16 实抓)提取。
主程序契约:见 `进度/设计/后端架构.md` § 3.3;
本文件可独立用 `python main.py` 测试,见底部 `__main__` 块。
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import random
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

# ---------------------------------------------------------------------------
# 接口常量(从 HAR 真实抓包提取)
# ---------------------------------------------------------------------------

BASE_URL = "https://cyanbug.net"
INDEX_PATH = "/index.php"
ATTENDANCE_PATH = "/attendance.php"

# 必需 cookie 名(NexusPHP 登录态核心 cookie)
REQUIRED_COOKIE = "c_secure_pass"

# 允许自动重试的瞬时服务端状态码(先检查是否为 CF 拦截页,绝不重试 CF 挑战或 403/429)
RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504, 520, 521, 522, 523, 524, 525})
RETRY_BACKOFFS_SEC = (3, 10)

# HTML 解析模式(统一兼容单双引号与属性顺序)
RE_SIGNED_TODAY = re.compile(
    r'<a[^>]*href=["\'][^"\']*attendance\.php["\'][^>]*>\s*\[签到已得\s*([\d.]+)'
    r'[^]]*?(?:补签卡[:：]\s*(\d+))?\s*\]\s*</a>',
    re.IGNORECASE,
)
RE_NOT_SIGNED = re.compile(
    r'<a[^>]*href=["\'][^"\']*attendance\.php["\'][^>]*>\s*\[签到得魔力\]\s*</a>',
    re.IGNORECASE,
)
RE_SIGN_OK_H2 = re.compile(r'<h2[^>]*>\s*签到成功\s*</h2>', re.IGNORECASE)
RE_SIGN_FAIL_H2 = re.compile(r'<h2[^>]*>\s*签到失败\s*</h2>', re.IGNORECASE)
RE_GAIN_BONUS = re.compile(
    r'本次签到获得\s*<b[^>]*>\s*([\d.]+)\s*</b>\s*个魔力值',
    re.IGNORECASE,
)
RE_TOTAL_TIMES = re.compile(
    r'这是您的第\s*<b[^>]*>\s*(\d+)\s*</b>\s*次签到',
    re.IGNORECASE,
)
RE_CONTINUOUS_DAYS = re.compile(
    r'已连续签到\s*<b[^>]*>\s*(\d+)\s*</b>\s*天',
    re.IGNORECASE,
)
RE_TODAY_RANK = re.compile(
    r'今日签到排名[:：]\s*<b[^>]*>\s*(\d+)\s*</b>',
    re.IGNORECASE,
)
RE_RETRO_CARDS = re.compile(
    r'补签卡\s*<b[^>]*>\s*(\d+)\s*</b>\s*张',
    re.IGNORECASE,
)
# 顶部用户区用户名:兼容任意等级 class(*_Name)与 href/class 任意顺序
RE_USERNAME = re.compile(
    r'<a[^>]*href=["\'][^"\']*userdetails\.php\?id=(\d+)[^"\']*["\'][^>]*'
    r'class=["\']?[A-Za-z0-9_-]*_Name["\']?[^>]*>\s*(?:<b[^>]*>)?([^<]+)(?:</b>)?\s*</a>',
    re.IGNORECASE,
)
RE_USERNAME_CLASS_FIRST = re.compile(
    r'<a[^>]*class=["\']?[A-Za-z0-9_-]*_Name["\']?[^>]*'
    r'href=["\'][^"\']*userdetails\.php\?id=(\d+)[^"\']*["\'][^>]*>\s*(?:<b[^>]*>)?([^<]+)(?:</b>)?\s*</a>',
    re.IGNORECASE,
)
RE_USERNAME_FALLBACK = re.compile(
    r'<a[^>]*href=["\'][^"\']*userdetails\.php\?id=(\d+)[^"\']*["\'][^>]*>\s*<b[^>]*>([^<]+)</b>\s*</a>',
    re.IGNORECASE,
)
# 魔力值: <a class='nav-btn' href="mybonus.php">魔力值 使用:3,009.6</a>
RE_BONUS_VALUE = re.compile(
    r'mybonus\.php[^>]*>\s*魔力值\s*使用[:：]\s*([\d.,]+)',
    re.IGNORECASE,
)
# 时魔(每小时魔力): <font class='color_mybonus'>当前时魔:</font>36.744
RE_BONUS_PER_HOUR = re.compile(
    r'当前时魔[:：]\s*</font>\s*([\d.,]+)',
    re.IGNORECASE,
)
# 登录态宽松判定
RE_LOGGED_IN_HINT = re.compile(
    r'(href=["\'][^"\']*userdetails\.php\?id=\d+|href=["\'][^"\']*logout\.php)',
    re.IGNORECASE,
)
# 未登录态(NexusPHP 通常会跳到 login.php 或显示 takelogin 表)
RE_LOGIN_FORM = re.compile(
    r'<form[^>]*action\s*=\s*["\'][^"\']*takelogin\.php["\']',
    re.IGNORECASE,
)

SIGNED_ALREADY_KEYWORDS = (
    "您今天已经签过到了",
    "您今天已签到",
    "今天已签到",
    "您已签到",
    "已经签过到了",
)


# ---------------------------------------------------------------------------
# RunResult — 与主程序 sandbox runner 协议一致
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    success: bool
    message: str = ""
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# 自定义异常
# ---------------------------------------------------------------------------

class CyanBugError(Exception):
    """脚本可识别的业务异常,会被转成 RunResult.failure。"""


class CookieMissingError(CyanBugError):
    """cookie 字段为空 / 格式非法 / 缺关键 c_secure_pass。"""


class NotLoggedInError(CyanBugError):
    """index 页面无用户名 + 看到 takelogin form 或重定向至 login.php,cookie 过期。"""


class CloudflareBlockError(CyanBugError):
    """收到 Cloudflare challenge HTML 而非业务页面。"""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _sanitize_cookie(raw: str | None) -> str:
    """清洗 cookie:自动剥除 Cookie: 前缀与换行,拦截非 ASCII 字符防 httpx 编码崩溃。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    text = text.replace("\r", "").replace("\n", "").strip()
    try:
        text.encode("ascii")
    except UnicodeEncodeError as exc:
        raise CookieMissingError(
            "Cookie 含非 ASCII 字符(可能误粘了中文或全角符号),请重新从浏览器 DevTools 复制纯英文 cookie"
        ) from exc
    return text


def _sanitize_ua(raw: str | None) -> str:
    default_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36 Edg/150.0.0.0"
    )
    text = (raw or "").replace("\r", "").replace("\n", "").strip()
    if not text:
        return default_ua
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        return default_ua
    return text


def _validate_cookie(cookie: str) -> None:
    """简单校验 cookie 字符串是否包含必需的 c_secure_pass。"""
    cleaned = _sanitize_cookie(cookie)
    if not cleaned:
        raise CookieMissingError(
            "Cookie 字段为空,请按字段说明从浏览器复制 cookie 字符串"
        )
    if REQUIRED_COOKIE not in cleaned:
        raise CookieMissingError(
            f"Cookie 字符串中未找到 `{REQUIRED_COOKIE}=...` 项,"
            "请确保从浏览器 DevTools → Application → Cookies 复制了登录后的 cookie"
        )


def _load_cookie_into_jar(client: httpx.Client, cookie_str: str) -> None:
    """将 cookie 装入 CookieJar,便于后续请求自动携带服务端 Set-Cookie。"""
    domain = urlparse(BASE_URL).hostname or "cyanbug.net"
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, _, value = part.partition("=")
        name = name.strip()
        if name:
            client.cookies.set(name, value.strip(), domain=domain, path="/")


def _detect_cloudflare_challenge(html: str, status_code: int) -> None:
    """若响应是 Cloudflare 拦截页面,raise CloudflareBlockError。"""
    if status_code in (403, 503, 429):
        lc = html.lower()
        if "cloudflare" in lc and (
            "challenge" in lc
            or "turnstile" in lc
            or "checking your browser" in lc
            or "just a moment" in lc
        ):
            raise CloudflareBlockError(
                f"Cloudflare 拦截(HTTP {status_code})。可能 IP 触发风控,"
                "建议:换 IP / 等待几小时 / 用与登录浏览器一致的 UA。"
            )


def _parse_user_info(html: str) -> dict[str, Any]:
    """从 index/attendance 页 HTML 提取用户名 + ID + 魔力值 + 时魔。"""
    info: dict[str, Any] = {}
    for pattern in (RE_USERNAME, RE_USERNAME_CLASS_FIRST, RE_USERNAME_FALLBACK):
        m = pattern.search(html)
        if m:
            info["user_id"] = int(m.group(1))
            info["username"] = m.group(2).strip()
            break
    m = RE_BONUS_VALUE.search(html)
    if m:
        try:
            info["bonus"] = float(m.group(1).replace(",", ""))
        except ValueError:
            info["bonus_raw"] = m.group(1)
    m = RE_BONUS_PER_HOUR.search(html)
    if m:
        with contextlib.suppress(ValueError):
            info["bonus_per_hour"] = float(m.group(1).replace(",", ""))
    return info


def _check_signed_status(html: str) -> tuple[bool | None, float | None, int | None]:
    """判断顶部用户栏是已签 / 未签。"""
    m = RE_SIGNED_TODAY.search(html)
    if m:
        bonus: float | None
        try:
            bonus = float(m.group(1))
        except ValueError:
            bonus = None
        cards = int(m.group(2)) if m.group(2) is not None else None
        return True, bonus, cards
    if RE_NOT_SIGNED.search(html):
        return False, None, None
    return None, None, None


def _check_logged_in(html: str) -> bool:
    """页面有 userdetails/logout 链接即视为已登录;若看到 takelogin form 则一定未登录。"""
    if RE_LOGIN_FORM.search(html):
        return False
    return bool(RE_LOGGED_IN_HINT.search(html))


def _parse_sign_result(html: str) -> dict[str, Any]:
    """从 attendance.php 响应抽取签到结果详情。"""
    out: dict[str, Any] = {}
    m = RE_GAIN_BONUS.search(html)
    if m:
        with contextlib.suppress(ValueError):
            out["bonus_gained"] = float(m.group(1))
    m = RE_TOTAL_TIMES.search(html)
    if m:
        out["total_times"] = int(m.group(1))
    m = RE_CONTINUOUS_DAYS.search(html)
    if m:
        out["continuous_days"] = int(m.group(1))
    m = RE_TODAY_RANK.search(html)
    if m:
        out["today_rank"] = int(m.group(1))
    m = RE_RETRO_CARDS.search(html)
    if m:
        out["retro_cards"] = int(m.group(1))
    return out


def _signed_already_in_text(html: str) -> bool:
    return any(kw in html for kw in SIGNED_ALREADY_KEYWORDS)


# ---------------------------------------------------------------------------
# HTTP 调用(带瞬时 5xx/52x 与传输异常有界重试)
# ---------------------------------------------------------------------------

def _get_with_retry(
    client: httpx.Client,
    url: str,
    logger: logging.Logger,
    *,
    label: str,
    deadline: float | None = None,
) -> httpx.Response:
    """发送 GET 请求;仅对非 CF 挑战的瞬时 5xx/52x 及网络传输异常做最多 3 次退避重试。"""
    max_attempts = 1 + len(RETRY_BACKOFFS_SEC)
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            r = client.get(url)
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt >= max_attempts:
                raise
            wait = RETRY_BACKOFFS_SEC[attempt - 1]
            if deadline is not None and time.monotonic() + wait + 5 > deadline:
                raise
            logger.warning(
                f"{label} 网络抖动({type(exc).__name__}: {exc}),{wait}s 后第 {attempt + 1}/{max_attempts} 次重试..."
            )
            time.sleep(wait)
            continue

        _detect_cloudflare_challenge(r.text, r.status_code)
        if r.status_code in RETRYABLE_STATUS_CODES and attempt < max_attempts:
            wait = RETRY_BACKOFFS_SEC[attempt - 1]
            if deadline is not None and time.monotonic() + wait + 5 > deadline:
                return r
            logger.warning(
                f"{label} 瞬时 HTTP {r.status_code},{wait}s 后第 {attempt + 1}/{max_attempts} 次重试..."
            )
            time.sleep(wait)
            continue
        return r
    assert last_exc is not None
    raise last_exc


def fetch_index(
    client: httpx.Client, logger: logging.Logger, *, deadline: float | None = None
) -> str:
    """GET /index.php,返回 HTML;失败抛 CyanBugError。"""
    url = f"{BASE_URL}{INDEX_PATH}"
    logger.debug(f"GET index {url}")
    r = _get_with_retry(client, url, logger, label="首页", deadline=deadline)
    if r.status_code != 200:
        raise CyanBugError(
            f"首页 HTTP {r.status_code}: {r.text[:200]!r}"
        )
    if "login.php" in str(r.url).lower():
        raise NotLoggedInError(
            "首页重定向至 login.php,cookie 已过期 — 请重新登录 cyanbug.net 复制 c_secure_pass"
        )
    return r.text


def fetch_attendance(
    client: httpx.Client, logger: logging.Logger, *, deadline: float | None = None
) -> str:
    """GET /attendance.php(此请求即触发签到),返回 HTML。"""
    url = f"{BASE_URL}{ATTENDANCE_PATH}"
    logger.debug(f"GET attendance {url}")
    r = _get_with_retry(client, url, logger, label="签到接口", deadline=deadline)
    if r.status_code != 200:
        raise CyanBugError(
            f"签到接口 HTTP {r.status_code}: {r.text[:200]!r}"
        )
    if "login.php" in str(r.url).lower():
        raise NotLoggedInError(
            "签到接口重定向至 login.php,cookie 已过期 — 请重新登录 cyanbug.net 复制 c_secure_pass"
        )
    return r.text



def _classify_cyanbug_error(exc: CyanBugError, default_stage: str) -> dict[str, Any]:
    """将 CyanBugError 转换为统一的结构化诊断信息（stage / error_class / suggestion）。"""
    error_class = type(exc).__name__
    if isinstance(exc, CookieMissingError):
        return {
            "stage": "config_check",
            "error_class": error_class,
            "suggestion": "请重新登录 cyanbug.net，在浏览器 DevTools → Application → Cookies 中复制包含 c_secure_pass 的完整 ASCII Cookie",
        }
    if isinstance(exc, CloudflareBlockError):
        return {
            "stage": "cf_bypass",
            "error_class": error_class,
            "suggestion": "请求触发 Cloudflare 质询拦截，请保持 User-Agent 与抓包浏览器一致、补充 cf_clearance Cookie 或切换干净节点 IP",
        }
    if isinstance(exc, NotLoggedInError):
        return {
            "stage": "login",
            "error_class": error_class,
            "suggestion": "登录 Cookie 已过期或失效，请重新登录 cyanbug.net 并更新实例配置中的 c_secure_pass Cookie",
        }
    return {
        "stage": default_stage,
        "error_class": error_class,
        "suggestion": "目标站点返回异常状态，请检查站点是否处于维护期、Cookie 是否有效或节点网络状况",
    }

# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def run(config: dict, context: Any) -> RunResult:
    logger: logging.Logger = context.logger
    # dry-run 短路(上传/在线编辑校验时 run_id=0 instance_id=0,无真实凭证)
    if context.run_id == 0 and context.instance_id == 0:
        return RunResult(success=True, message="dry-run OK")

    delay = int(config.get("random_delay_sec", 0) or 0)
    ua = _sanitize_ua(config.get("user_agent"))
    skip_if_signed = bool(config.get("skip_if_signed", True))

    # 1) cookie 清洗 + 校验
    try:
        cookie = _sanitize_cookie(config.get("cookie"))
        _validate_cookie(cookie)
    except CookieMissingError as e:
        logger.error(f"Cookie 校验失败: {e}")
        return RunResult(
            success=False,
            message=str(e),
            data=_classify_cyanbug_error(e, "config_check"),
        )

    # 2) 随机延迟(manual / test 跳过延迟;scheduled 按 timeout_sec 兜底 cap)
    trigger_type = str(getattr(context, "trigger_type", "scheduled") or "scheduled")
    if trigger_type in ("manual", "test") and delay > 0:
        logger.info(f"trigger_type={trigger_type} → 跳过 random_delay({delay}s)立即开始")
        delay = 0
    instance_timeout = int(getattr(context, "timeout_sec", None) or 0)
    deadline = (time.monotonic() + instance_timeout - 10) if instance_timeout > 20 else None
    if instance_timeout > 0 and delay > instance_timeout - 60:
        original_delay = delay
        delay = max(0, instance_timeout - 60)
        logger.warning(
            f"random_delay_sec={original_delay} > 实例 timeout({instance_timeout}s) - 60,"
            f"会被主程序超时强杀。已临时 cap 到 {delay}s。"
            f"建议把实例 timeout_sec 调到 ≥ {original_delay + 60} 或减小 random_delay。"
        )

    if delay > 0:
        sleep_sec = random.randint(0, delay)
        if sleep_sec > 0:
            logger.info(
                f"随机延迟 {sleep_sec} 秒后开始签到(配置上限 {delay}s)..."
            )
            _chunked_sleep(sleep_sec)
        else:
            logger.info("随机延迟掷骰得 0 秒,立即开始签到")
    else:
        logger.info("随机延迟禁用,立即开始签到")

    headers = {
        "User-Agent": ua,
        "Referer": f"{BASE_URL}/",
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/apng,*/*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Upgrade-Insecure-Requests": "1",
    }

    raw_timeout = int(getattr(context, "timeout_sec", None) or 30)
    http_timeout = max(15, min(max(15, raw_timeout - 10), 60))

    current_stage = "check_status"
    try:
        with httpx.Client(
            headers=headers,
            follow_redirects=True,
            timeout=http_timeout,
            http2=False,  # 避免 Cloudflare 偶发 H2 SETTINGS 异常
        ) as client:
            _load_cookie_into_jar(client, cookie)

            # 3) 拉 index 判断登录态 + 已签状态
            index_html = fetch_index(client, logger, deadline=deadline)

            if not _check_logged_in(index_html):
                raise NotLoggedInError(
                    "首页未识别到用户名(或检测到 takelogin form),"
                    "cookie 已过期 — 请重新登录 cyanbug.net 复制 c_secure_pass"
                )

            user_info = _parse_user_info(index_html)
            username = user_info.get("username", "<unknown>")
            user_id = user_info.get("user_id")
            bonus_now = user_info.get("bonus")
            logger.info(
                f"已登录: {username}"
                + (f" (id={user_id})" if user_id else "")
                + (f", 当前魔力={bonus_now}" if bonus_now is not None else "")
            )

            signed, today_gain, retro_cards = _check_signed_status(index_html)
            if signed is True and skip_if_signed:
                logger.info(
                    f"首页显示今日已签到(今日得 {today_gain} 魔力值),跳过签到请求"
                )
                return RunResult(
                    success=True,
                    message=(
                        f"今日已签到(首页确认,今日得 {today_gain} 魔力值)"
                        if today_gain is not None
                        else "今日已签到(首页确认)"
                    ),
                    data={
                        "already_signed": True,
                        "user": username,
                        "user_id": user_id,
                        "bonus": bonus_now,
                        "bonus_per_hour": user_info.get("bonus_per_hour"),
                        "today_gain": today_gain,
                        "retro_cards": retro_cards,
                    },
                )
            if signed is None:
                logger.warning(
                    "首页未找到 `[签到已得X]` / `[签到得魔力]` 字样,"
                    "可能站点改版;直接尝试访问 attendance.php"
                )
            else:
                logger.info("首页显示今日未签到,继续访问 attendance.php")

            # 4) 触发签到
            current_stage = "sign_in"
            att_html = fetch_attendance(client, logger, deadline=deadline)
            att_user_info = _parse_user_info(att_html)
            sign_result = _parse_sign_result(att_html)
            logger.debug(f"签到响应解析: {sign_result}")

            # 4a) 主路径:成功 H2
            if RE_SIGN_OK_H2.search(att_html):
                bonus_gained = sign_result.get("bonus_gained")
                cont = sign_result.get("continuous_days")
                total = sign_result.get("total_times")
                rank = sign_result.get("today_rank")
                msg_parts = ["签到成功"]
                if bonus_gained is not None:
                    msg_parts.append(f"获得 {bonus_gained} 魔力值")
                if cont is not None:
                    msg_parts.append(f"连续 {cont} 天")
                if total is not None:
                    msg_parts.append(f"第 {total} 次")
                if rank is not None:
                    msg_parts.append(f"今日排名 {rank}")
                logger.info(" / ".join(msg_parts))
                return RunResult(
                    success=True,
                    message=" / ".join(msg_parts),
                    data={
                        "already_signed": False,
                        "user": att_user_info.get("username", username),
                        "user_id": att_user_info.get("user_id", user_id),
                        "bonus": att_user_info.get("bonus", bonus_now),
                        "bonus_per_hour": att_user_info.get("bonus_per_hour"),
                        **sign_result,
                    },
                )

            # 4b) 防御性:attendance.php 返回"今日已签"文案
            if _signed_already_in_text(att_html):
                logger.info("attendance.php 返回'今日已签'文案,作为已签到处理")
                return RunResult(
                    success=True,
                    message="今日已签到(attendance.php 文案确认)",
                    data={
                        "already_signed": True,
                        "user": att_user_info.get("username", username),
                        "user_id": att_user_info.get("user_id", user_id),
                        "bonus": att_user_info.get("bonus", bonus_now),
                    },
                )

            # 4c) 防御性:看顶部是否已被更新为已签状态
            signed_after, today_gain_after, _cards_after = _check_signed_status(att_html)
            if signed_after is True:
                logger.info(
                    f"attendance.php 顶部已显示 `[签到已得{today_gain_after}]`,"
                    "判定为签到生效"
                )
                return RunResult(
                    success=True,
                    message=f"签到成功(顶部已得 {today_gain_after} 魔力值)",
                    data={
                        "already_signed": False,
                        "user": att_user_info.get("username", username),
                        "user_id": att_user_info.get("user_id", user_id),
                        "bonus": att_user_info.get("bonus", bonus_now),
                        "today_gain": today_gain_after,
                        **sign_result,
                    },
                )

            # 4d) 失败 H2
            if RE_SIGN_FAIL_H2.search(att_html):
                m = re.search(
                    r"<h2[^>]*>签到失败</h2>\s*(?:<[^>]+>\s*)*([^<]{0,300})",
                    att_html,
                    re.IGNORECASE,
                )
                detail = m.group(1).strip() if m else "(无详情)"
                return RunResult(
                    success=False,
                    message=f"签到失败: {detail}",
                    data={
                        "stage": "sign_in",
                        "error_class": "SignFailedError",
                        "suggestion": "站点页面返回「签到失败」提示，请查看消息详情或人工访问 attendance.php 确认账号状态",
                        "html_excerpt": att_html[:500],
                    },
                )

            # 4e) 兜底
            return RunResult(
                success=False,
                message=(
                    "签到接口响应未识别(无成功/失败 H2,无已签到字样)。"
                    "可能页面改版或被风控,请人工访问 attendance.php 确认。"
                ),
                data={
                    "stage": "parse_response",
                    "error_class": "UnrecognizedResponseError",
                    "suggestion": "签到页 HTML 结构未能识别（可能站点改版或返回风控页），请人工访问 attendance.php 核对页面内容",
                    "html_excerpt": att_html[:500],
                },
            )

    except CyanBugError as e:
        logger.error(f"业务错误: {e}")
        return RunResult(
            success=False,
            message=str(e),
            data=_classify_cyanbug_error(e, current_stage),
        )
    except httpx.HTTPError as e:
        logger.error(f"网络错误: {type(e).__name__}: {e}")
        is_timeout = isinstance(e, httpx.TimeoutException)
        return RunResult(
            success=False,
            message=f"网络错误({type(e).__name__}): {e}",
            data={
                "stage": "timeout" if is_timeout else current_stage,
                "error_class": type(e).__name__,
                "suggestion": (
                    "请求 cyanbug.net 超时，请检查节点网络连通性、代理设置或适当调大实例超时时间"
                    if is_timeout
                    else "网络连接异常，请检查 cyanbug.net 是否可访问、DNS 解析及代理配置"
                ),
            },
        )


def _chunked_sleep(total_sec: int, chunk: int = 30) -> None:
    """分块 sleep,降低长延迟期间无法响应中断的风险。"""
    remaining = total_sec
    while remaining > 0:
        time.sleep(min(chunk, remaining))
        remaining -= chunk


# ---------------------------------------------------------------------------
# 本地独立测试入口
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("CYANBUG_DEBUG") else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    @dataclass
    class _LocalContext:
        run_id: int = 1
        instance_id: int = 1
        instance_name: str = "local-test"
        script_slug: str = "cyanbug"
        script_dir: str = os.path.dirname(os.path.abspath(__file__))
        data_dir: str = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "_local_data"
        )
        timeout_sec: int = 60
        trigger_type: str = "manual"
        attempt: int = 1
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("cyanbug"))

        def notify(self, title: str, body: str = "", level: str = "info") -> None:
            self.logger.info(f"[notify {level}] {title}: {body}")

    raw_cfg = os.environ.get("CYANBUG_CONFIG")
    if raw_cfg:
        try:
            cfg = json.loads(raw_cfg)
        except json.JSONDecodeError as e:
            print(f"CYANBUG_CONFIG 不是合法 JSON: {e}", file=sys.stderr)
            sys.exit(2)
    else:
        cfg = {
            "cookie": os.environ.get("CYANBUG_COOKIE", ""),
            "random_delay_sec": int(os.environ.get("CYANBUG_DELAY", "0") or 0),
            "skip_if_signed": os.environ.get("CYANBUG_SKIP_IF_SIGNED", "1")
                not in ("0", "false", "False"),
        }
        if os.environ.get("CYANBUG_UA"):
            cfg["user_agent"] = os.environ["CYANBUG_UA"]

    ctx = _LocalContext()
    os.makedirs(ctx.data_dir, exist_ok=True)

    print("=" * 60, file=sys.stderr)
    print(f"大青虫签到 · 本地测试 · script_dir={ctx.script_dir}", file=sys.stderr)
    print("=" * 60, file=sys.stderr)

    result = run(cfg, ctx)
    out = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    print(out)
    sys.exit(0 if result.success else 1)

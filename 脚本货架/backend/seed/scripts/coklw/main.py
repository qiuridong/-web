"""COKLW 每日签到 — https://moeatlas.xyz/ (原 coklw.net / re.coklwllt.net)

实现方案:用户提供已登录 cookie 或账密,脚本走 WordPress admin-ajax.php 接口
1. 调状态接口(action=a1695e2e97b11317858156779ec6ab41,带子查询 checkSigned)
   → 拿响应顶层 `_nonce` + `customPointSignDaily.signed`
2. 若已签到(`signed === True`),直接返回 success
3. 否则用 nonce 调签到接口
   GET /wp-admin/admin-ajax.php?_nonce=<n>&action=07e2fafdb61c964ff31938b1ac72ace4&type=goSign
4. code==0 + msg 含"签到" → success;否则 failure

v1.2.1 增量增强:
- 新增 context.data_dir/cookie_cache.json(0o600 权限,绑定账号 + base_url 指纹)持久化缓存:
  优先复用缓存 Cookie → 失效再试 config.cookie → 仍失效再调 do_login 并刷新缓存,避免每日重复登录触发风控
- 修正签到结果判定顺序:优先识别 "已签"/"签过"(already_signed=True),再走通用成功关键字匹配
- 所有失败 RunResult.data 统一补齐结构化 stage / error_class / suggestion 诊断字段

v1.2.0 维护修复:
- 同步最新站点域名 https://moeatlas.xyz,支持配置字段 base_url(以后换域名无需改代码)
- 修复 Cookie domain 硬编码 "coklw.net" 导致换域名后纯 Cookie 永远无法发送的 Bug
- Cookie/UA 清洗(自动剥除误粘的 Cookie: 前缀与换行,拦截非 ASCII 防 httpx 编码崩溃)
- 对瞬时 5xx/52x 与传输层超时/断连增加有界指数退避重试(绝不对 403/429 重试);403 给出域名迁移提示
主程序契约:见 `进度/设计/后端架构.md` § 3.3。
本文件可独立用 `python main.py` 测试,见底部 __main__ 块。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import random
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

# ---------------------------------------------------------------------------
# 接口常量(从 HAR 真实抓包提取)
# ---------------------------------------------------------------------------

DEFAULT_BASE_URL = "https://moeatlas.xyz"
BASE_URL = DEFAULT_BASE_URL
AJAX_PATH = "/wp-admin/admin-ajax.php"

# 状态聚合接口的外层 action hash
STATUS_ACTION = "a1695e2e97b11317858156779ec6ab41"

# 子查询:检查"今日是否已签到" — 由签到 action 自身用 batch 形式调用
SIGN_ACTION = "07e2fafdb61c964ff31938b1ac72ace4"
CHECK_SIGNED_TYPE = "checkSigned"
GO_SIGN_TYPE = "goSign"

# 登录接口(账密兜底)— 从 HAR 真实抓包提取:
# POST admin-ajax.php?_nonce=<n>&action=<LOGIN_ACTION>&type=login,multipart 表单 email+pwd+type
# 响应 {code:0, data:{user:{...}}} + Set-Cookie wordpress_logged_in_* / wordpress_sec_*
LOGIN_ACTION = "dd3e2aa1548380622059abb314f9077c"
LOGIN_TYPE = "login"

# 签到响应里 msg 中包含以下任一字样视为成功
SUCCESS_MSG_KEYWORDS = ("签到", "勇士", "已签", "成功")

# WordPress logged-in cookie 名前缀(后接 32 位 COOKIEHASH,因站点配置而异)
LOGGED_IN_COOKIE_PREFIX = "wordpress_logged_in_"

# 允许自动重试的瞬时服务端状态码(绝不重试 403/429,避免触发风控)
RETRYABLE_STATUS_CODES = frozenset({500, 502, 503, 504, 520, 521, 522, 523, 524, 525})
RETRY_BACKOFFS_SEC = (3, 10)


# 持久化登录 Cookie 缓存文件名（保存在实例独立 data_dir 下）
COOKIE_CACHE_FILENAME = "cookie_cache.json"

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

class CoklwError(Exception):
    """脚本可识别的业务异常,会被转成 RunResult.failure 而非 error。"""


class CookieMissingError(CoklwError):
    """cookie 字段为空 / 格式非法 / 缺关键 wordpress_logged_in_* 项。"""


class NotLoggedInError(CoklwError):
    """状态接口返回未登录(无 user 字段),通常是 cookie 过期。"""


class NonceMissingError(CoklwError):
    """状态接口响应中没有 _nonce 字段,可能站点改版或被风控。"""


class LoginFailedError(CoklwError):
    """账密登录失败(账号/密码错误、被风控、站点改版等)。"""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _normalize_base_url(raw: str | None) -> str:
    """规范化站点根地址(去尾部斜杠并校验 scheme/host)。"""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return DEFAULT_BASE_URL
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise CoklwError(f"站点地址 base_url 格式非法: {raw!r}(需以 http:// 或 https:// 开头)")
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def _sanitize_cookie(raw: str | None) -> str:
    """清洗 cookie 字符串:剥除误粘的 Cookie: 前缀和换行,拦截非 ASCII 字符防编码崩溃。"""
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
        "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0"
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
    """简单校验 cookie 字符串是否包含 wordpress_logged_in_* 项。"""
    cleaned = _sanitize_cookie(cookie)
    if not cleaned:
        raise CookieMissingError("Cookie 字段为空,请按字段说明从浏览器复制 cookie 字符串")
    if LOGGED_IN_COOKIE_PREFIX not in cleaned:
        raise CookieMissingError(
            f"Cookie 字符串中未找到 `{LOGGED_IN_COOKIE_PREFIX}*=...` 项,"
            "请确保从浏览器复制了登录后的 cookie(典型有效期 14 天)"
        )


def _build_status_query() -> str:
    """构造状态接口 query string(WordPress batch 调用格式)。"""
    inner_key = f"{SIGN_ACTION}[type]"
    return f"?action={STATUS_ACTION}&{inner_key}={CHECK_SIGNED_TYPE}"


def _is_signed(status_json: dict) -> bool | None:
    """判断状态响应里今日是否已签到。

    返回 True/False/None(None = 字段缺失,无法判断)。
    """
    daily = status_json.get("customPointSignDaily")
    if not isinstance(daily, dict):
        return None
    return bool(daily.get("signed"))


def _is_logged_in(status_json: dict) -> bool:
    """状态响应里有 user.name 字段即视为已登录。"""
    user = status_json.get("user")
    return isinstance(user, dict) and bool(user.get("name"))


def _success_msg_match(msg: str) -> bool:
    return any(kw in msg for kw in SUCCESS_MSG_KEYWORDS)


def _format_http_error(label: str, r: httpx.Response, base_url: str) -> str:
    body = r.text[:200].strip()
    if r.status_code == 403:
        hint = f"(可能站点域名 {base_url} 已迁移或触发 Cloudflare 拦截,请检查 base_url 配置)"
        return f"{label} HTTP 403 {hint}" + (f": {body}" if body else "")
    return f"{label} HTTP {r.status_code}: {body}"


# ---------------------------------------------------------------------------
# HTTP 调用(带瞬时 5xx / 网络抖动有界重试)
# ---------------------------------------------------------------------------

def _request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    logger: logging.Logger,
    *,
    label: str,
    deadline: float | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """发送 HTTP 请求;仅对瞬时 5xx/52x 或传输层异常做最多 3 次退避重试。"""
    max_attempts = 1 + len(RETRY_BACKOFFS_SEC)
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            r = client.request(method, url, **kwargs)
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


def fetch_status(
    client: httpx.Client,
    logger: logging.Logger,
    *,
    require_login: bool = True,
    base_url: str = BASE_URL,
    deadline: float | None = None,
) -> dict:
    """调状态接口,返回完整 JSON。"""
    url = f"{base_url}{AJAX_PATH}{_build_status_query()}"
    logger.debug(f"GET status {url}")
    r = _request_with_retry(client, "GET", url, logger, label="状态接口", deadline=deadline)
    if r.status_code != 200:
        raise CoklwError(_format_http_error("状态接口", r, base_url))
    try:
        data = r.json()
    except ValueError as e:
        raise CoklwError(f"状态接口返回非 JSON: {e}; body 头部: {r.text[:200]!r}") from e
    if not isinstance(data, dict):
        raise CoklwError(f"状态接口返回异常 JSON 类型({type(data).__name__}): {str(data)[:160]!r}")

    if require_login and not _is_logged_in(data):
        raise NotLoggedInError(
            "状态接口未返回用户信息,cookie 可能已过期 — 将尝试账密登录兜底"
        )
    if not data.get("_nonce"):
        raise NonceMissingError("状态接口响应中没有 _nonce 字段(站点可能改版)")
    return data


def do_sign(
    client: httpx.Client,
    nonce: str,
    logger: logging.Logger,
    *,
    base_url: str = BASE_URL,
    deadline: float | None = None,
) -> dict:
    """调签到接口,返回完整 JSON。"""
    url = (
        f"{base_url}{AJAX_PATH}"
        f"?_nonce={nonce}&action={SIGN_ACTION}&type={GO_SIGN_TYPE}"
    )
    logger.debug(f"GET sign  {url}")
    r = _request_with_retry(client, "GET", url, logger, label="签到接口", deadline=deadline)
    if r.status_code != 200:
        raise CoklwError(_format_http_error("签到接口", r, base_url))
    try:
        data = r.json()
    except ValueError as e:
        raise CoklwError(f"签到接口返回非 JSON: {e}; body 头部: {r.text[:200]!r}") from e
    if not isinstance(data, dict):
        raise CoklwError(f"签到接口返回异常 JSON 类型({type(data).__name__}): {str(data)[:160]!r}")
    return data


def _load_cookie_into_jar(
    client: httpx.Client, cookie_str: str, *, base_url: str = BASE_URL
) -> None:
    """把 'name=val; name2=val2' cookie 字符串塞进 client 的 cookie jar。

    domain 按 base_url 动态解析,防止站点换域名后 cookie 发不出去(v1.2.0 修复)。
    """
    domain = urlparse(base_url).hostname or urlparse(DEFAULT_BASE_URL).hostname or ""
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, _, value = part.partition("=")
        name = name.strip()
        if name:
            client.cookies.set(name, value.strip(), domain=domain, path="/")


def do_login(
    client: httpx.Client,
    account: str,
    password: str,
    logger: logging.Logger,
    *,
    base_url: str = BASE_URL,
    deadline: float | None = None,
) -> None:
    """账密登录兜底:cookie 失效/缺失时用 email + 密码重新登录换 wordpress_logged_in_* cookie。"""
    pre = fetch_status(client, logger, require_login=False, base_url=base_url, deadline=deadline)
    nonce = pre.get("_nonce")
    if not nonce:
        raise NonceMissingError("登录前取 _nonce 失败(状态接口无 _nonce)")
    url = (
        f"{base_url}{AJAX_PATH}"
        f"?_nonce={nonce}&action={LOGIN_ACTION}&type={LOGIN_TYPE}"
    )
    logger.info("Cookie 无效/缺失,尝试账密登录…")
    r = _request_with_retry(
        client,
        "POST",
        url,
        logger,
        label="登录接口",
        deadline=deadline,
        files={
            "email": (None, account),
            "pwd": (None, password),
            "type": (None, LOGIN_TYPE),
        },
    )
    if r.status_code != 200:
        raise LoginFailedError(_format_http_error("登录接口", r, base_url))
    try:
        data = r.json()
    except ValueError as e:
        raise LoginFailedError(f"登录接口返回非 JSON: {e}; body: {r.text[:200]!r}") from e
    if not isinstance(data, dict) or data.get("code") != 0:
        msg = (
            data.get("msg") or (data.get("data") or {}).get("msg") or str(data)[:160]
            if isinstance(data, dict)
            else str(data)[:160]
        )
        code = data.get("code") if isinstance(data, dict) else type(data).__name__
        raise LoginFailedError(
            f"账密登录失败: code={code}, msg={msg!r}(请检查账号/密码)"
        )
    user = (data.get("data") or {}).get("user") or {}
    logger.info(f"账密登录成功: {user.get('name') or account}")



# ---------------------------------------------------------------------------
# Cookie 持久化缓存与结构化错误诊断
# ---------------------------------------------------------------------------

def _cookie_cache_fingerprint(base_url: str, account: str) -> str:
    """生成绑定站点根地址与登录账号的缓存指纹，切换账号或域名时自动隔离失效。"""
    normalized_url = _normalize_base_url(base_url).lower()
    normalized_acc = (account or "").strip().lower()
    return hashlib.sha256(f"{normalized_url}|{normalized_acc}".encode()).hexdigest()


def _resolve_cookie_cache_path(context: Any) -> Path | None:
    """解析实例私有 data_dir 下的 cookie_cache.json 路径。"""
    raw_dir = getattr(context, "data_dir", None)
    if not raw_dir:
        return None
    return Path(str(raw_dir)) / COOKIE_CACHE_FILENAME


def _load_cached_cookie(
    cache_path: Path | None,
    *,
    base_url: str,
    account: str,
    logger: logging.Logger,
) -> str | None:
    """读取并校验持久化缓存 Cookie；指纹不匹配或文件损坏时静默回退返回 None。"""
    if cache_path is None or not cache_path.is_file():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        expected_fp = _cookie_cache_fingerprint(base_url, account)
        if payload.get("fingerprint") != expected_fp:
            logger.info("cookie_cache 指纹已变更（账号或站点域名改变），忽略旧缓存")
            return None
        cookie_str = _sanitize_cookie(payload.get("cookie"))
        if not cookie_str or LOGGED_IN_COOKIE_PREFIX not in cookie_str:
            return None
        return cookie_str
    except (OSError, ValueError, CoklwError) as exc:
        logger.warning(f"读取 cookie_cache.json 失败，已忽略缓存: {exc}")
        return None


def _save_cached_cookie(
    cache_path: Path | None,
    client: httpx.Client,
    *,
    base_url: str,
    account: str,
    logger: logging.Logger,
) -> None:
    """将当前客户端 Cookie Jar 中的登录态以 0o600 权限原子持久化到 cookie_cache.json。"""
    if cache_path is None:
        return
    domain = (urlparse(base_url).hostname or "").lower()
    pairs: list[str] = []
    has_logged_in_cookie = False
    for c in client.cookies.jar:
        if not c.name or not c.value:
            continue
        c_domain = (c.domain or "").lstrip(".").lower()
        if domain and c_domain and c_domain != domain and not domain.endswith("." + c_domain):
            continue
        if c.name.startswith(LOGGED_IN_COOKIE_PREFIX):
            has_logged_in_cookie = True
        pairs.append(f"{c.name}={c.value}")

    if not has_logged_in_cookie or not pairs:
        return

    payload = {
        "version": 1,
        "fingerprint": _cookie_cache_fingerprint(base_url, account),
        "base_url": _normalize_base_url(base_url),
        "updated_at": int(time.time()),
        "cookie": "; ".join(pairs),
    }
    tmp_path: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        raw_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        with tempfile.NamedTemporaryFile(
            dir=cache_path.parent, prefix=".cookie-cache-", delete=False
        ) as f:
            tmp_path = Path(f.name)
            with contextlib.suppress(OSError):
                os.chmod(tmp_path, 0o600)
            f.write(raw_bytes)
            f.flush()
        os.replace(tmp_path, cache_path)
        with contextlib.suppress(OSError):
            os.chmod(cache_path, 0o600)
        logger.info("已将最新登录 Cookie 写入持久化缓存 cookie_cache.json")
    except OSError as exc:
        logger.warning(f"写入 cookie_cache.json 失败（不影响本次签到）: {exc}")
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _classify_coklw_error(exc: CoklwError, default_stage: str) -> dict[str, Any]:
    """将 CoklwError 映射为统一的结构化诊断字典（stage / error_class / suggestion）。"""
    text = str(exc)
    error_class = type(exc).__name__
    if isinstance(exc, CookieMissingError):
        return {
            "stage": "config_check",
            "error_class": error_class,
            "suggestion": "请检查实例配置中的 Cookie 格式（需纯 ASCII 且含 wordpress_logged_in_*），或改用账号+密码登录",
        }
    if isinstance(exc, LoginFailedError):
        return {
            "stage": "login",
            "error_class": error_class,
            "suggestion": "账密自动登录失败，请核对邮箱与密码是否正确，或检查站点是否开启验证码风控、更换了域名（base_url）",
        }
    if isinstance(exc, NotLoggedInError):
        return {
            "stage": "login",
            "error_class": error_class,
            "suggestion": "登录 Cookie 已过期或缺失，请重新复制最新 Cookie，或在实例配置中填写账号+密码启用自动登录兜底",
        }
    if isinstance(exc, NonceMissingError):
        return {
            "stage": "check_status",
            "error_class": error_class,
            "suggestion": "状态接口未返回 _nonce 字段，站点主题可能改版或请求被风控拦截，请人工访问站点核实",
        }
    if "非 JSON" in text:
        return {
            "stage": "parse_response",
            "error_class": error_class,
            "suggestion": "站点接口返回非 JSON 内容（可能触发 Cloudflare 挑战页或站点维护页），请检查站点连通性与节点 IP",
        }
    if "HTTP 403" in text:
        return {
            "stage": default_stage,
            "error_class": error_class,
            "suggestion": "站点返回 HTTP 403，可能触发 Cloudflare 风控拦截或站点再次更换主域名，请检查 base_url、User-Agent 或切换节点 IP",
        }
    if "base_url" in text and default_stage == "config_check":
        return {
            "stage": "config_check",
            "error_class": error_class,
            "suggestion": "请在实例配置中填写以 http:// 或 https:// 开头的完整站点地址（如 https://moeatlas.xyz）",
        }
    stage = "sign_in" if "签到接口" in text else ("login" if "登录" in text or "Cookie 已失效" in text else default_stage)
    return {
        "stage": stage,
        "error_class": error_class,
        "suggestion": "请检查目标站点连通性、base_url 域名配置以及账号/Cookie 凭证是否有效",
    }

# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def run(config: dict, context: Any) -> RunResult:
    logger: logging.Logger = context.logger
    # dry-run 短路(上传/在线编辑校验时 run_id=0 instance_id=0,无真实凭证)
    if context.run_id == 0 and context.instance_id == 0:
        return RunResult(success=True, message="dry-run OK")

    try:
        base_url = _normalize_base_url(config.get("base_url"))
        cookie = _sanitize_cookie(config.get("cookie"))
    except CoklwError as e:
        logger.error(f"配置校验失败: {e}")
        return RunResult(
            success=False,
            message=str(e),
            data=_classify_coklw_error(e, "config_check"),
        )

    account = (config.get("account") or "").strip()
    password = (config.get("password") or "").strip()
    has_creds = bool(account and password)
    delay = int(config.get("random_delay_sec", 0) or 0)
    ua = _sanitize_ua(config.get("user_agent"))
    skip_if_signed = bool(config.get("skip_if_signed", True))

    # 1) 至少要有 cookie 或 账号+密码 之一
    if not cookie and not has_creds:
        msg = "未配置 Cookie,也未配置「账号+密码」;请至少填一项(填账密可在 cookie 失效时自动登录)"
        logger.error(msg)
        return RunResult(
            success=False,
            message=msg,
            data={
                "stage": "config_check",
                "error_class": "CookieMissingError",
                "suggestion": "请在实例配置中填写「账号+密码」（推荐，支持自动续期）或有效的登录 Cookie",
            },
        )

    # 2) 随机延迟(manual / test 触发跳过延迟;scheduled 按 timeout_sec 兜底 cap)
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
        "Referer": f"{base_url}/",
        "Origin": base_url,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "X-Requested-With": "XMLHttpRequest",
    }

    raw_timeout = int(getattr(context, "timeout_sec", None) or 30)
    http_timeout = max(10, min(raw_timeout - 10, 60))

    cache_path = _resolve_cookie_cache_path(context)
    current_stage = "check_status"

    try:
        with httpx.Client(
            headers=headers,
            follow_redirects=True,
            timeout=http_timeout,
            http2=False,  # 避免 cloudflare 偶发 H2 SETTINGS 异常
        ) as client:
            status: dict | None = None

            # 3a) 优先复用持久化缓存 Cookie（避免每日重复调登录接口触发风控）
            cached_cookie = _load_cached_cookie(
                cache_path, base_url=base_url, account=account, logger=logger
            )
            if cached_cookie:
                client.cookies.clear()
                _load_cookie_into_jar(client, cached_cookie, base_url=base_url)
                try:
                    status = fetch_status(
                        client, logger, require_login=True, base_url=base_url, deadline=deadline
                    )
                    logger.info("命中本地持久化 Cookie 缓存，免登录直接复用会话")
                except NotLoggedInError:
                    logger.info("持久化缓存 Cookie 已过期，回退尝试配置凭证...")
                    client.cookies.clear()
                    status = None

            # 3b) 缓存未命中或已失效时，尝试用户显式配置的 config.cookie
            if status is None and cookie:
                client.cookies.clear()
                _load_cookie_into_jar(client, cookie, base_url=base_url)
                try:
                    status = fetch_status(
                        client, logger, require_login=True, base_url=base_url, deadline=deadline
                    )
                except NotLoggedInError as e:
                    if not has_creds:
                        raise NotLoggedInError(
                            "Cookie 已失效或缺失,且未配置账号+密码,无法自动登录;"
                            "请更新 Cookie,或填写账号+密码启用自动登录兜底"
                        ) from e
                    logger.info("配置的 Cookie 已过期，切换至账密自动登录...")
                    client.cookies.clear()
                    status = None

            # 3c) 均不可用时，使用账密自动登录并将新 Cookie Jar 持久化到缓存
            if status is None:
                if not has_creds:
                    raise NotLoggedInError(
                        "Cookie 已失效或缺失,且未配置账号+密码,无法自动登录;"
                        "请更新 Cookie,或填写账号+密码启用自动登录兜底"
                    )
                current_stage = "login"
                do_login(client, account, password, logger, base_url=base_url, deadline=deadline)
                current_stage = "check_status"
                status = fetch_status(
                    client, logger, require_login=True, base_url=base_url, deadline=deadline
                )
                _save_cached_cookie(
                    cache_path, client, base_url=base_url, account=account, logger=logger
                )

            nonce = status["_nonce"]
            user_obj = status.get("user") or {}
            user_name = user_obj.get("name") or "<unknown>"
            point = user_obj.get("point")
            logger.info(f"已登录: {user_name} (站点={base_url}, 积分={point}, nonce={nonce[:8]}...)")

            signed_now = _is_signed(status)
            if signed_now is True and skip_if_signed:
                logger.info("状态接口显示今日已签到,跳过签到请求")
                return RunResult(
                    success=True,
                    message="今日已签到(状态接口确认)",
                    data={
                        "already_signed": True,
                        "user": user_name,
                        "point": point,
                        "base_url": base_url,
                    },
                )
            if signed_now is None:
                logger.warning(
                    "状态接口未返回 customPointSignDaily 字段,无法预判;直接尝试签到"
                )

            # 4) 调签到（注意判定顺序：先识别“已签”/“签过”，再识别通用成功关键字）
            current_stage = "sign_in"
            sign_resp = do_sign(client, nonce, logger, base_url=base_url, deadline=deadline)
            code = sign_resp.get("code")
            msg = sign_resp.get("msg") or ""
            logger.info(f"签到接口响应: code={code}, msg={msg!r}")

            if code == 0 and ("已签" in msg or "签过" in msg):
                return RunResult(
                    success=True,
                    message=msg or "今日已签到",
                    data={
                        "already_signed": True,
                        "user": user_name,
                        "point": point,
                        "base_url": base_url,
                        "response": sign_resp,
                    },
                )

            if code == 0 and _success_msg_match(msg):
                return RunResult(
                    success=True,
                    message=msg or "签到成功",
                    data={
                        "already_signed": False,
                        "user": user_name,
                        "point": point,
                        "base_url": base_url,
                        "response": sign_resp,
                    },
                )

            return RunResult(
                success=False,
                message=f"签到失败: code={code}, msg={msg!r}",
                data={
                    "stage": "sign_in",
                    "error_class": "SignFailedError",
                    "suggestion": "签到接口返回失败响应，请检查返回消息、账号状态或确认站点接口是否改版",
                    "response": sign_resp,
                    "base_url": base_url,
                },
            )

    except CoklwError as e:
        logger.error(f"业务错误: {e}")
        return RunResult(
            success=False,
            message=str(e),
            data=_classify_coklw_error(e, current_stage),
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
                    "请求目标站点超时，请检查节点网络连通性、代理设置或适当调大实例超时时间"
                    if is_timeout
                    else "网络传输失败，请检查目标站点域名（base_url）是否可访问、DNS 解析及代理配置"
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
    """用法:
        $env:COKLW_ACCOUNT="you@example.com"; $env:COKLW_PASSWORD="***"
        python main.py
        # 或 $env:COKLW_COOKIE="wordpress_logged_in_xxx=yyy"
    """
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("COKLW_DEBUG") else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    @dataclass
    class _LocalContext:
        run_id: int = 1
        instance_id: int = 1
        instance_name: str = "local-test"
        script_slug: str = "coklw"
        script_dir: str = os.path.dirname(os.path.abspath(__file__))
        data_dir: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_local_data")
        timeout_sec: int = 60
        trigger_type: str = "manual"
        attempt: int = 1
        logger: logging.Logger = field(default_factory=lambda: logging.getLogger("coklw"))

        def notify(self, title: str, body: str = "", level: str = "info") -> None:
            self.logger.info(f"[notify {level}] {title}: {body}")

    raw_cfg = os.environ.get("COKLW_CONFIG")
    if raw_cfg:
        try:
            cfg = json.loads(raw_cfg)
        except json.JSONDecodeError as e:
            print(f"COKLW_CONFIG 不是合法 JSON: {e}", file=sys.stderr)
            sys.exit(2)
    else:
        cfg = {
            "cookie": os.environ.get("COKLW_COOKIE", ""),
            "account": os.environ.get("COKLW_ACCOUNT", ""),
            "password": os.environ.get("COKLW_PASSWORD", ""),
            "random_delay_sec": int(os.environ.get("COKLW_DELAY", "0") or 0),
            "skip_if_signed": os.environ.get("COKLW_SKIP_IF_SIGNED", "1") not in ("0", "false", "False"),
        }
        if os.environ.get("COKLW_BASE_URL"):
            cfg["base_url"] = os.environ["COKLW_BASE_URL"]
        if os.environ.get("COKLW_UA"):
            cfg["user_agent"] = os.environ["COKLW_UA"]

    ctx = _LocalContext()
    os.makedirs(ctx.data_dir, exist_ok=True)

    print("=" * 60, file=sys.stderr)
    print(f"COKLW 签到 · 本地测试 · script_dir={ctx.script_dir}", file=sys.stderr)
    print("=" * 60, file=sys.stderr)

    result = run(cfg, ctx)
    out = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    print(out)
    sys.exit(0 if result.success else 1)

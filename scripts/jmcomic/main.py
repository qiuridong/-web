r"""JMComic(18comic.vip)每日签到 — v1.10.0 Pure CDP 双引擎 + 持久化会话 /user/ 签到根治 + 原生 AJAX 保底。

================================================================
为什么是全真浏览器路线(2026-06-17/18 多轮真机验证后的方向)
================================================================
6-17 起 Cloudflare 把这站的防护等级调高:**只有"真实浏览器上下文"里的请求才认 cf_clearance**。
逐一排除(全部真机验证):
- 纯 requests(v1.1)、浏览器内 fetch(v1.2/1.3)、curl_cffi 模拟 Chrome(v1.4/1.5)—— 全部 403。
- 换出口 IP(韩国代理)curl_cffi 仍 403 → 区分变量不是 IP,是"真实浏览器 vs 程序请求"。
- 用户手动用真浏览器(走本 VPS 出口 IP)人工登录签到 → 成功。

结论:别再把 cf_clearance 拿出来给独立客户端/脚本 fetch 重放了。**让登录和签到都在真浏览器里、以真实点击触发页面自己的 $.post 完成**,这才和"真人能成功"对齐。

历史演进:
v1.0/1.1 selenium+requests | v1.2/1.3 浏览器内 fetch | v1.4/1.5 curl_cffi(+代理)| v1.6 全真浏览器
v1.6.1~1.6.6:首页浮层清理 + 出口回退 + 体积守卫防误判 + JS click 兜底。
v1.7.0~1.7.4:/user/ 5xx 首页保底 + 全新 VPS 依赖自举 + 页面状态为 CF 唯一事实源 + 点击后 9s 静默窗口 + 新发 clearance 立即敲门。
v1.8.0:禁用弹窗拦截 + 站内同标签 default_get(根治 Chrome 158 弹窗杀进程) + 代理预检 + Chrome 错误页/驱动崩溃/源站 5xx 精准识别。
v1.9.0(2026-12-04,基于 101 次生产日志实证的 A+B 全量升级):
       ① Pure CDP Mode(sb_cdp)为主引擎,老 UC Mode 自动降级兜底:
          彻底脱离 ChromeDriver(零 cdc_ 特征、零 Runtime.enable 泄漏、零弹窗杀进程),
          内置 sb.solve_captcha() 穿 shadow-DOM 精准点击 Turnstile,支持对齐出口时区(tzone);
       ② 根治 7/7 次偶发 JmLoginFailed(历史 #119/#128/#162/#208/#304/#368/#531):
          - 不再点完登录盲睡 5s 硬跳 /user/ 掐断在途 $.post('/login'),改为最多 20s 轮询登录
            Cookie(remember/remember_id/yuo1 或 AVS 变化)与 DOM 登录态;
          - 区分明确账密错误文案(真 JmLoginFailed 不可重试)与登录未生效竞态(先在已过 CF
            的同浏览器会话内重登一次,不重过 CF、不烧分,失败再允许外层重试);
          - 修正匿名首页自带 "logout" 字符串导致的 logged_markers 误报;
          - 元素不可见时直接走 JS click,省去每次登录+签到 14 秒无效等待;
       ③ 持久化 Chrome Profile(user_data_dir):
          保留浏览器历史缓存信誉与 180 天 remember 登录态(有效时直接跳过登录去签到),
          启动清锁文件+限制缓存体积,退出前发 mycdp.browser.close() 保证 SQLite Cookies 刷盘;
          进站若仍在挑战页自动将遗留旧 cf_clearance 标为已用,避免拿过期凭证空转;
       ④ CF 细节与防烧分熔断:
          - _is_cf_challenge_page 体积守卫 30KB → 80KB(实测挑战页已涨至 44.7KB),补全繁体/德语 title;
          - 拿到新发 cf_clearance 且页面仍在 "Verifying you are human" 转圈时先额外静默 6s;
          - 老 UC 模式 CF 敲门恢复 use_reconnect=True(带 --disable-popup-blocking),避免 CDP 附着态被拒;
          - proxy 支持逗号/换行分隔多备用出口;配了 proxy 默认不盲目回退高风控机房直连(fallback_direct=False);
          - 出口 0-clearance / 终态封锁熔断,杜绝 3 轮连点 12 次烧烂 IP;
          - 移除 Ubuntu 26.04 已废弃的 libasound2 硬列表项。
v1.10.0(2026-12-11,根治 12-04~12-11 连续 8 天持久化会话命中首页后找不到 .login-bouns 故障):
       ① 持久化会话复用路径修正:首页检测到 data-dailyid 或持久化 Cookie 后统一导航进入 /user/
          个人中心(预渲染 #bouns-popup 与 .login-bouns 的标准签到页),仅当 /user/ 5xx 时才回退首页;
       ② 签到弹窗三重加固:清理浮层时全程保护 #bouns-popup 避免写入 display:none !important,显示模态框前
          清除残留内联隐藏属性;页面尚无 .login-bouns 时自动点击 [data-dailyid] 触发动态加载,若选择器仍缺失
          则在真浏览器同源上下文中调用原生 jQuery.post/fetch('/ajax/user_daily_sign') 兜底;
       ③ 可观测性与自洁:登录/签到阶段失败同样自动保存现场截图并按“最多 15 张、最长 14 天”滚动清理旧截图,
          所有异常输出清晰的阶段(stage)与可执行处理建议(suggestion)。
"""
from __future__ import annotations

import importlib.util
import json
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


# ============================================================
# 平台协议:RunResult
# ============================================================
@dataclass
class RunResult:
    success: bool
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)


# ============================================================
# URL + 选择器常量
# ============================================================
BASE_URL = "https://18comic.vip"
HOME_URL = "https://18comic.vip/"
USER_URL = "https://18comic.vip/user/"

SEL_LOGIN_MODAL = "#login-modal"
SEL_USERNAME = "#login_username_"
SEL_PASSWORD = "#login_password"
SEL_REMEMBER = "#login_remember"
SEL_LOGIN_SUBMIT = ".login_submit"
SEL_SIGN_POPUP = "#bouns-popup"
SEL_SIGN_BTN = ".login-bouns"

# 真业务页(首页 / /user/)实测 >500KB;CF 挑战/拦截页 2026-11 起已涨至 ~45KB;空壳页仅几百字节。
_CF_MIN_REAL_PAGE_LEN = 5000
_CF_MAX_CHALLENGE_PAGE_LEN = 80000

_CF_CHALLENGE_TITLES = (
    "just a moment",
    "attention required",
    "access denied",
    "请稍候",
    "请稍后",
    "請稍候",
    "請稍後",
    "einen moment",
    "un instant",
    "un momento",
)

_CF_VERIFYING_TOKENS = (
    "verifying you are human",
    "checking your browser",
    "performing security verification",
    "正在验证您是否是真人",
    "正在驗證您是否是真人",
)

# 明确提示账号或密码有误的文案(仅命中这些才定性为不可重试的真账密错误)
_CREDENTIAL_ERROR_TOKENS = (
    "密碼錯誤",
    "密码错误",
    "帳號或密碼",
    "账号或密码",
    "用戶名或密碼",
    "用户名或密码",
    "帳號不存在",
    "账号不存在",
    "用戶不存在",
    "用户不存在",
    "登入失敗",
    "登录失败",
    "invalid username",
    "invalid password",
    "incorrect password",
    "wrong password",
)

# 明确代表已登录的记住态 Cookie 名(注意 AVS 是 PHP session,匿名页也有,只比值变更)
_AUTH_COOKIE_NAMES = ("remember", "remember_id", "yuo1")

# Chrome 持久化 Profile 缓存清理上限(字节):只清缓存目录,不动 Cookies / Local Storage
_PROFILE_MAX_CACHE_BYTES = 200 * 1024 * 1024
_PROFILE_LOCK_FILES = (
    "SingletonLock",
    "SingletonCookie",
    "SingletonSocket",
    "DevToolsActivePort",
)


# ============================================================
# 业务异常
# ============================================================
SCREENSHOT_MAX_COUNT = 15
SCREENSHOT_MAX_AGE_SEC = 14 * 86400


class JmError(Exception):
    """JMComic 结构化业务异常基类，自动携带错误类名、阶段标识与可执行修复建议。"""

    default_stage: str = "runtime_exception"
    default_suggestion: str = "请结合运行详情中的错误日志与现场截图排查具体原因。"

    def __init__(self, message: str, **diag: Any) -> None:
        super().__init__(message)
        self.diag = diag

    def to_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "error_class": self.__class__.__name__,
            "stage": self.diag.get("stage") or self.default_stage,
            "suggestion": self.diag.get("suggestion") or self.default_suggestion,
            **self.diag,
        }
        return data


class JmAlreadySignedToday(JmError):
    """今日已完成签到（平台语义视为成功）。"""

    default_stage = "sign_in"
    default_suggestion = "今日已完成签到，无需重复执行。"


class JmCloudflareBlocked(JmError):
    """遭遇 Cloudflare Turnstile 挑战未通过或终态封锁页。"""

    default_stage = "cf_bypass"
    default_suggestion = (
        "当前出口 IP 可能触发 Cloudflare 风控或信任分暂时耗尽；请避免短时间连续手动重试，"
        "等待 24 小时自然恢复或检查/切换干净的代理出口。"
    )


class JmLoginFailed(JmError):
    """账号/密码错误或登录后仍未建立登录态（explicit_cred_error=True 时不重试）。"""

    default_stage = "login"
    default_suggestion = "请在实例配置中核对 18comic.vip 用户名与密码是否正确，并查看现场截图确认登录弹窗提示。"


class JmUserPageUnavailable(JmError):
    """/user/ 个人中心返回服务端 5xx 错误页，触发首页保底签到。"""

    default_stage = "user_page_5xx"
    default_suggestion = "禁漫个人中心 /user/ 临时 5xx 故障，脚本会自动尝试首页保底签到，若仍失败建议稍后重试。"


class JmLoginEndpointError(JmError):
    """登录交互异常（登录模态框未就绪、点击失败或会话写入超时，允许重试）。"""

    default_stage = "login"
    default_suggestion = "站点首页加载较慢或网络抖动导致登录请求未及时落袋，建议检查代理延迟或等待自动重试。"


class JmSignEndpointError(JmError):
    """签到交互异常（签到弹窗/按钮未就绪或点击后未观测到已签标记，允许重试）。"""

    default_stage = "click_sign"
    default_suggestion = (
        "签到弹窗交互未确认已签状态，可能是站点前端选择器调整或源站响应超时；请查看现场截图与日志诊断字段。"
    )


class JmNetworkError(JmError):
    """浏览器导航、网络层错误页或源站 5xx 异常。"""

    default_stage = "network"
    default_suggestion = "请检查执行节点及代理上游到 18comic.vip 的网络连通性与源站可用状态。"


class JmProxyError(JmError):
    """本地或上游代理建链失败（出口级故障，自动切换备用代理出口）。"""

    default_stage = "proxy_check"
    default_suggestion = "请检查远程节点上的代理服务（如 jm-proxy / sing-box）运行状态及上游节点连通性。"


class JmBrowserCrashed(JmError):
    """Chrome 或驱动进程意外断开/崩溃（常见于内存不足或系统限制）。"""

    default_stage = "browser_crash"
    default_suggestion = "浏览器进程意外退出，请检查远程节点可用内存（建议 ≥ 2GB）及 systemd MemoryMax/TasksMax 限制。"
# ============================================================
# 依赖自动安装(seleniumbase + xvfbwrapper + 系统库 + Chrome)
# ============================================================
_PKG_MANAGERS = ("apt-get", "dnf", "yum", "zypper", "pacman", "apk")

_SYS_PKG_MAP: dict[str, dict[str, list[str]]] = {
    "xvfb": {
        "apt-get": ["xvfb"],
        "dnf": ["xorg-x11-server-Xvfb"],
        "yum": ["xorg-x11-server-Xvfb"],
        "zypper": ["xorg-x11-server-Xvfb"],
        "pacman": ["xorg-server-xvfb"],
        "apk": ["xvfb"],
    },
    "tk": {
        "apt-get": ["python3-tk", "python3-dev"],
        "dnf": ["python3-tkinter"],
        "yum": ["python3-tkinter"],
        "zypper": ["python3-tk"],
        "pacman": ["tk"],
        "apk": ["python3-tkinter"],
    },
    # Chrome 运行库:仅 Debian/Ubuntu 显式列(v1.9.0 移除 Ubuntu 26.04 废弃的 libasound2,由 chrome .deb 自动补齐)
    "chrome_libs": {
        "apt-get": [
            "libnspr4", "libnss3", "libgbm1",
            "libx11-xcb1", "libxcb-dri3-0", "libdrm2",
            "libxcomposite1", "libxdamage1", "libxrandr2",
            "libpango-1.0-0", "libcairo2", "libatspi2.0-0",
            "fonts-liberation", "libvulkan1",
        ],
    },
}


def _which(name: str) -> bool:
    """命令是否在 PATH 中可用。"""
    return shutil.which(name) is not None


def _detect_pkg_mgr() -> str | None:
    """探测本机可用的系统包管理器(apt/dnf/yum/zypper/pacman/apk)。"""
    for mgr in _PKG_MANAGERS:
        if _which(mgr):
            return mgr
    return None


def _priv_prefix() -> list[str] | None:
    """系统包命令的提权前缀:root → [],非 root 有 sudo → ['sudo', '-n'],否则 None。"""
    if getattr(os, "geteuid", lambda: 1)() == 0:
        return []
    if _which("sudo"):
        return ["sudo", "-n"]
    return None


def _apt_env_prefix() -> list[str]:
    return ["env", "DEBIAN_FRONTEND=noninteractive"]


def _pkg_update_cmd(mgr: str, priv: list[str]) -> list[str]:
    return {
        "apt-get": priv + _apt_env_prefix() + ["apt-get", "update", "-y"],
        "dnf": priv + ["dnf", "-y", "makecache"],
        "yum": priv + ["yum", "-y", "makecache"],
        "zypper": priv + ["zypper", "--non-interactive", "refresh"],
        "pacman": priv + ["pacman", "-Sy", "--noconfirm"],
        "apk": priv + ["apk", "update"],
    }[mgr]


def _pkg_install_cmd(mgr: str, priv: list[str], pkgs: list[str]) -> list[str]:
    return {
        "apt-get": priv + _apt_env_prefix() + ["apt-get", "install", "-y", *pkgs],
        "dnf": priv + ["dnf", "install", "-y", *pkgs],
        "yum": priv + ["yum", "install", "-y", *pkgs],
        "zypper": priv + ["zypper", "--non-interactive", "install", *pkgs],
        "pacman": priv + ["pacman", "-S", "--noconfirm", "--needed", *pkgs],
        "apk": priv + ["apk", "add", *pkgs],
    }[mgr]


def _dep_run(cmd: list[str], logger, *, check: bool = False, timeout: int = 900):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.warning(f"命令超时({timeout}s): {' '.join(cmd[:6])}…")
        if check:
            raise
        return None
    if proc.returncode != 0:
        tail = " | ".join((proc.stderr or proc.stdout or "").strip().splitlines()[-4:])
        logger.warning(f"命令退出码 {proc.returncode}: {' '.join(cmd[:6])}… — {tail}")
        if check:
            raise subprocess.CalledProcessError(proc.returncode, cmd, proc.stdout, proc.stderr)
    return proc


def _refresh_pkg_index(mgr: str, priv: list[str], logger) -> bool:
    for attempt in range(3):
        proc = _dep_run(_pkg_update_cmd(mgr, priv), logger, timeout=300)
        if proc is not None and proc.returncode == 0:
            return True
        logger.warning(f"软件源刷新第 {attempt + 1}/3 次未成功,3 秒后重试...")
        time.sleep(3)
    return False


def _apt_enable_universe(priv: list[str], logger) -> bool:
    tool = "add-apt-repository" if _which("add-apt-repository") else (
        "apt-add-repository" if _which("apt-add-repository") else None)
    if tool is None:
        return False
    logger.info("尝试启用 Ubuntu universe 组件后重装...")
    _dep_run(priv + [tool, "-y", "universe"], logger, timeout=120)
    return True


def _install_chrome(mgr: str, priv: list[str], logger) -> None:
    logger.info("未检测到 Google Chrome,正在安装 Chrome Stable...")
    if mgr == "apt-get":
        url = "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
        dl = _dep_run(["bash", "-c",
                       f"wget -q -O /tmp/chrome.deb {url} || curl -fsSL -o /tmp/chrome.deb {url}"],
                      logger, timeout=300)
        if dl is None or dl.returncode != 0:
            raise RuntimeError("下载 Chrome .deb 失败(节点网络不可达 dl.google.com?)")
        proc = _dep_run(_pkg_install_cmd("apt-get", priv, ["/tmp/chrome.deb"]), logger, timeout=600)
        if proc is None or proc.returncode != 0:
            logger.info("apt 直装本地 deb 失败,改用 dpkg + apt-get -f install 兜底...")
            _dep_run(priv + ["dpkg", "-i", "/tmp/chrome.deb"], logger, timeout=300)
            _dep_run(priv + _apt_env_prefix() + ["apt-get", "install", "-y", "-f"], logger, timeout=600)
    elif mgr in ("dnf", "yum", "zypper"):
        url = "https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm"
        dl = _dep_run(["bash", "-c",
                       f"wget -q -O /tmp/chrome.rpm {url} || curl -fsSL -o /tmp/chrome.rpm {url}"],
                      logger, timeout=300)
        if dl is None or dl.returncode != 0:
            raise RuntimeError("下载 Chrome .rpm 失败(节点网络不可达 dl.google.com?)")
        _dep_run(_pkg_install_cmd(mgr, priv, ["/tmp/chrome.rpm"]), logger, timeout=600)
    else:
        raise RuntimeError(
            f"该发行版(包管理器={mgr})暂不支持自动安装 Google Chrome。"
            "请手动安装 google-chrome-stable(或 chromium)后重试。"
        )
    if not (_which("google-chrome") or _which("google-chrome-stable")):
        raise RuntimeError("Chrome 安装命令已跑但仍找不到可执行文件,请检查上面的安装日志。")
    logger.info("Google Chrome 安装完成")


def _ensure_linux_system_deps(logger) -> None:
    need_xvfb = not _which("Xvfb")
    need_tk = subprocess.run(
        [sys.executable, "-c", "import tkinter"], capture_output=True
    ).returncode != 0
    has_chrome = _which("google-chrome") or _which("google-chrome-stable")
    if not need_xvfb and not need_tk and has_chrome:
        logger.info("系统依赖(Xvfb / tkinter / Chrome)均已就绪,跳过系统包安装")
        return

    mgr = _detect_pkg_mgr()
    if mgr is None:
        raise RuntimeError(
            "未找到受支持的系统包管理器(apt-get/dnf/yum/zypper/pacman/apk),"
            "无法自动安装 Xvfb/Chrome。请在该节点手动安装依赖,或改用 Debian/Ubuntu 节点。"
        )
    priv = _priv_prefix()
    if priv is None:
        raise RuntimeError(
            "当前非 root 且无 sudo,无法安装系统依赖(Xvfb/Chrome)。"
            "请用 root 运行节点 agent,或给运行用户配置免密 sudo(NOPASSWD)。"
        )

    logger.info(f"系统包管理器={mgr};先刷新软件源索引(全新机首装必需,规避 'Unable to locate package')...")
    if not _refresh_pkg_index(mgr, priv, logger):
        logger.warning("软件源刷新未成功(网络受限?),仍继续尝试安装(本地已有索引时可能可用)")

    chrome_libs = _SYS_PKG_MAP["chrome_libs"].get(mgr, [])
    if chrome_libs and (need_xvfb or not has_chrome):
        logger.info("安装 Chrome 运行库(best-effort)...")
        _dep_run(_pkg_install_cmd(mgr, priv, chrome_libs), logger, timeout=600)

    essential: list[str] = []
    if need_xvfb:
        essential += _SYS_PKG_MAP["xvfb"].get(mgr, [])
    if need_tk:
        essential += _SYS_PKG_MAP["tk"].get(mgr, [])
    if essential:
        logger.info(f"检测到缺失系统依赖: {essential},正在安装...")
        proc = _dep_run(_pkg_install_cmd(mgr, priv, essential), logger, timeout=600)
        ok = proc is not None and proc.returncode == 0
        if not ok and mgr == "apt-get" and _apt_enable_universe(priv, logger):
            _refresh_pkg_index(mgr, priv, logger)
            proc = _dep_run(_pkg_install_cmd(mgr, priv, essential), logger, timeout=600)
            ok = proc is not None and proc.returncode == 0
        if not ok:
            raise RuntimeError(
                f"系统依赖安装失败: {essential}(包管理器={mgr})。"
                "常见原因:软件源不可达 / 该发行版包名不同 / 组件未启用。请手动安装后重试。"
            )
        if need_xvfb and not _which("Xvfb"):
            raise RuntimeError("Xvfb 已尝试安装但仍不可用,无头节点无法启动 Chrome。")
        logger.info("系统依赖安装完成")

    if not has_chrome:
        _install_chrome(mgr, priv, logger)


def _ensure_dependencies(logger, *, need_chromedriver: bool = True) -> None:
    required_packages = {"seleniumbase": "seleniumbase", "xvfbwrapper": "xvfbwrapper"}
    missing = [pkg for mod, pkg in required_packages.items() if importlib.util.find_spec(mod) is None]
    if missing:
        logger.info(f"检测到缺失 Python 依赖: {missing},正在自动安装...")
        subprocess.check_call([
            sys.executable, "-m", "pip", "install",
            "--break-system-packages", "--ignore-installed", "--quiet", *missing
        ])
        logger.info("Python 依赖安装完成")

    if importlib.util.find_spec("pyautogui") is None:
        logger.info("预装 pyautogui(Turnstile 真实鼠标点击兜底依赖)...")
        try:
            subprocess.check_call([
                sys.executable, "-m", "pip", "install",
                "--break-system-packages", "--ignore-installed", "--quiet", "pyautogui",
            ])
            logger.info("pyautogui 预装完成")
        except Exception as exc:
            logger.warning(
                f"pyautogui 预装未成功({type(exc).__name__}: {exc});"
                "SeleniumBase 仍会按需自装,若日志出现「Turnstile 点击调用异常」请优先查这里。"
            )

    if sys.platform.startswith("linux"):
        _ensure_linux_system_deps(logger)

    # Pure CDP Mode(sb_cdp)不需要 chromedriver;仅 UC 模式或自动降级备用时才需要
    if need_chromedriver:
        try:
            import seleniumbase
            sb_drivers_dir = Path(seleniumbase.__file__).parent / "drivers"
            has_driver = (sb_drivers_dir / "chromedriver").exists() or (sb_drivers_dir / "uc_driver").exists()
        except Exception:
            has_driver = False
        if not has_driver:
            logger.info("ChromeDriver 未找到,通过 seleniumbase 自动下载(供 UC 兜底)...")
            subprocess.check_call(["seleniumbase", "install", "chromedriver"])
            logger.info("ChromeDriver 安装完成")


# ============================================================
# 代理列表解析 / 代理预检 / Chrome Profile 持久化 / 崩溃与错误页识别
# ============================================================
_DRIVER_DEAD_TYPES = (
    "ConnectionRefusedError",
    "MaxRetryError",
    "NewConnectionError",
    "InvalidSessionIdException",
    "RemoteDisconnected",
    "ConnectionClosedError",
    "WebSocketException",
)
_DRIVER_DEAD_TOKENS = (
    "connection refused",
    "failed to establish a new connection",
    "chrome not reachable",
    "cannot connect to chrome",
    "invalid session id",
    "unable to connect to renderer",
    "connection is closed",
    "target closed",
    "session closed",
)
_BROWSER_ERR_CODE_RE = re.compile(
    r"\bERR_(?:SOCKS|PROXY|TUNNEL|CONNECTION|TIMED_OUT|NAME_NOT_RESOLVED|"
    r"EMPTY_RESPONSE|SSL|CERT|INTERNET_DISCONNECTED|ADDRESS_UNREACHABLE)[A-Z0-9_]*\b"
)
_ORIGIN_5XX_TOKENS = (
    "502: bad gateway",
    "503 service temporarily unavailable",
    "504: gateway time-out",
    "504 gateway time-out",
    "520: web server is returning an unknown error",
    "521: web server is down",
    "522: connection timed out",
    "523: origin is unreachable",
    "524: a timeout occurred",
    "525: ssl handshake failed",
    "error code 502",
    "error code 503",
    "error code 504",
    "error code 520",
    "error code 521",
    "error code 522",
    "error code 523",
    "error code 524",
    "bad gateway | cloudflare",
    "gateway time-out | cloudflare",
    "web server is down | cloudflare",
    "connection timed out | cloudflare",
    "a timeout occurred | cloudflare",
)


def _parse_proxy_list(raw: str | None) -> list[str]:
    """解析 proxy 字段:支持单个地址或逗号/分号/换行分隔的多个备用出口,去重保序。"""
    if not raw or not isinstance(raw, str):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;\r\n]+", raw):
        item = part.strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def _prepare_profile_dir(context: Any, persist_profile: bool, logger) -> str | None:
    """准备持久化 Chrome Profile 目录(v1.9.0):清残留锁 + 超限自动清缓存(不动 Cookies)。"""
    if not persist_profile:
        return None
    data_dir = str(getattr(context, "data_dir", "") or "").strip()
    if not data_dir:
        return None
    prof = Path(data_dir) / "chrome_profile"
    try:
        prof.mkdir(parents=True, exist_ok=True)
        # 清理异常崩溃残留锁文件,防止 Chrome 启动拒绝打开 profile
        for lock_name in _PROFILE_LOCK_FILES:
            lock_path = prof / lock_name
            if lock_path.exists() or lock_path.is_symlink():
                try:
                    lock_path.unlink()
                except OSError:
                    pass
        # 定期控制缓存目录体积(不动 Default/Cookies 与 Local Storage)
        cache_dirs = [
            prof / "Default" / "Cache",
            prof / "Default" / "Code Cache",
            prof / "Default" / "GPUCache",
            prof / "Default" / "Service Worker" / "CacheStorage",
            prof / "ShaderCache",
            prof / "GrShaderCache",
        ]
        cache_bytes = sum(_dir_size_bytes(d) for d in cache_dirs)
        if cache_bytes > _PROFILE_MAX_CACHE_BYTES:
            logger.info(
                f"持久化 Profile 缓存达 {cache_bytes // (1024 * 1024)}MB > 200MB,清理缓存目录(保留 Cookies)..."
            )
            for d in cache_dirs:
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)
        return str(prof)
    except Exception as exc:
        logger.warning(f"准备持久化 Profile 失败(改用临时 Profile): {type(exc).__name__}: {exc}")
        return None


def _is_driver_dead_exc(exc: BaseException | None) -> bool:
    """判定异常是否表示 Chrome/ChromeDriver/CDP 连接已死亡(而非瞬时页面加载抖动)。"""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if type(cur).__name__ in _DRIVER_DEAD_TYPES:
            return True
        msg = str(cur).lower()
        if any(tok in msg for tok in _DRIVER_DEAD_TOKENS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _is_browser_error_page(html: str, title: str = "", url: str = "") -> str | None:
    """检测 Chrome 内置网络/代理错误页(chrome-error://chromewebdata/ 等),返回错误码或 None。"""
    u = (url or "").strip().lower()
    raw_html = html or ""
    low = raw_html.lower()
    if u.startswith("chrome-error://"):
        m = _BROWSER_ERR_CODE_RE.search(raw_html)
        return m.group(0) if m else "chrome-error://"
    if ("main-frame-error" in low or "neterror" in low) and "error-code" in low:
        m = _BROWSER_ERR_CODE_RE.search(raw_html)
        if m:
            return m.group(0)
        return "CHROME_NETERROR"
    return None


def _is_origin_5xx_page(html: str, title: str = "") -> bool:
    """判断是否为源站 502/503/504/52x 错误页(即使经 Cloudflare 模板包装含 cf-error-details)。"""
    low = (html or "").lower()
    t = (title or "").lower()
    combined = f"{t}\n{low[:8000]}"
    return any(tok in combined for tok in _ORIGIN_5XX_TOKENS)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("对端提前关闭连接")
        buf.extend(chunk)
    return bytes(buf)


def _preflight_proxy(
    proxy: str,
    logger,
    *,
    target_host: str = "18comic.vip",
    target_port: int = 443,
    timeout: float = 5.0,
) -> None:
    """开浏览器前 5 秒快检代理监听与上游建链能力(纯 TCP 建链即关,零 TLS/HTTP,不耗 CF 信任分)。"""
    parsed = urlparse(proxy)
    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname
    port = parsed.port
    if not host or not port:
        raise JmProxyError(f"代理地址格式非法: {proxy!r}", stage="proxy_preflight")

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise JmProxyError(
            f"代理入口不可达({host}:{port}): {type(exc).__name__}: {exc}",
            stage="proxy_preflight",
        ) from exc

    try:
        sock.settimeout(timeout)
        if scheme in ("socks5", "socks5h"):
            sock.sendall(b"\x05\x01\x00")
            ver, method = _recv_exact(sock, 2)
            if ver != 5 or method != 0:
                raise JmProxyError(
                    f"SOCKS5 握手被拒(ver={ver} method={method}, Chrome 仅支持无认证 SOCKS5)",
                    stage="proxy_preflight",
                )
            host_b = target_host.encode("ascii")
            req = b"\x05\x01\x00\x03" + bytes([len(host_b)]) + host_b + struct.pack(">H", target_port)
            sock.sendall(req)
            rep_hdr = _recv_exact(sock, 4)
            if rep_hdr[0] != 5 or rep_hdr[1] != 0:
                raise JmProxyError(
                    f"代理上游建链失败({proxy} → {target_host}:{target_port}, SOCKS5 rep=0x{rep_hdr[1]:02x})",
                    stage="proxy_preflight",
                    socks5_rep=rep_hdr[1],
                )
            logger.info(f"✓ 代理预检通过({proxy} → {target_host}:{target_port} TCP 建链 OK)")
        elif scheme in ("http", "https"):
            req = (
                f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                f"Host: {target_host}:{target_port}\r\n\r\n"
            ).encode("ascii")
            sock.sendall(req)
            resp = sock.recv(512).decode("latin1", errors="replace")
            first_line = resp.splitlines()[0] if resp else ""
            if " 200 " not in first_line:
                raise JmProxyError(
                    f"HTTP 代理 CONNECT 失败({proxy} → {target_host}:{target_port}): {first_line!r}",
                    stage="proxy_preflight",
                )
            logger.info(f"✓ 代理预检通过({proxy} → {target_host}:{target_port} HTTP CONNECT OK)")
        else:
            logger.info(f"✓ 代理端口可达({host}:{port}, scheme={scheme or 'unknown'})")
    except JmProxyError:
        raise
    except Exception as exc:
        raise JmProxyError(
            f"代理上游超时/异常({proxy} → {target_host}:{target_port}): {type(exc).__name__}: {exc}",
            stage="proxy_preflight",
        ) from exc
    finally:
        try:
            sock.close()
        except Exception:
            pass


# ============================================================
# Pure CDP Mode (sb_cdp) 适配器 (v1.9.0)
# ============================================================
class _CdpElement:
    """将 CSS 选择器包装为兼容 WebElement 最小接口(.text / .is_enabled() / .click())。"""

    def __init__(self, adapter: _CdpDriverAdapter, selector: str, index: int = 0) -> None:
        self._adapter = adapter
        self._selector = selector
        self._index = index

    @property
    def text(self) -> str:
        val = self._adapter.execute_script(
            "var els=document.querySelectorAll(arguments[0]);"
            "var el=els[arguments[1]];"
            "return el ? (el.innerText || el.textContent || '') : '';",
            self._selector,
            self._index,
        )
        return str(val or "")

    def is_enabled(self) -> bool:
        val = self._adapter.execute_script(
            "var els=document.querySelectorAll(arguments[0]);"
            "var el=els[arguments[1]];"
            "if(!el) return false;"
            "return !el.disabled && !el.classList.contains('disabled') && el.getAttribute('aria-disabled')!=='true';",
            self._selector,
            self._index,
        )
        return bool(val)

    def click(self) -> None:
        if self._index == 0:
            self._adapter._sb.click(self._selector)
            return
        self._adapter.execute_script(
            "var els=document.querySelectorAll(arguments[0]);"
            "var el=els[arguments[1]];"
            "if(!el) throw new Error('element not found');"
            "el.click();",
            self._selector,
            self._index,
        )


class _CdpDriverAdapter:
    """将 SeleniumBase Pure CDP Mode (sb_cdp.Chrome) 适配为统一的 driver 接口。

    优势(v1.9.0, 2026-12-04 在 us8-8 / Chrome 158 / SB 4.59.2 实测验证):
    - 无 ChromeDriver 进程(零 cdc_ 特征、零 Runtime.enable 泄漏、无 Chrome 158 弹窗杀进程);
    - sb.solve_captcha() 穿 shadow-DOM 精准定位 Turnstile,失败再兜底 gui_click_captcha();
    - 退出前先发 mycdp.browser.close() 让持久化 Profile 的 SQLite Cookies 刷盘。
    """

    is_cdp_mode: bool = True

    def __init__(self, sb: Any, logger: Any) -> None:
        self._sb = sb
        self._logger = logger

    @property
    def page_source(self) -> str:
        return self._sb.get_page_source(include_shadow_dom=False) or ""

    @property
    def title(self) -> str:
        return self._sb.get_title() or ""

    @property
    def current_url(self) -> str:
        return self._sb.get_current_url() or ""

    def get_cookies(self) -> list[dict[str, Any]]:
        raw = self._sb.get_all_cookies() or []
        out: list[dict[str, Any]] = []
        for c in raw:
            if isinstance(c, dict):
                out.append(c)
            else:
                out.append({
                    "name": getattr(c, "name", ""),
                    "value": getattr(c, "value", ""),
                    "domain": getattr(c, "domain", ""),
                    "path": getattr(c, "path", "/"),
                })
        return out

    def default_get(self, url: str) -> None:
        self._sb.open(url)

    def get(self, url: str) -> None:
        self._sb.open(url)

    def uc_open_with_reconnect(self, url: str, reconnect_time: int = 3) -> None:
        self._sb.open(url)

    def uc_gui_click_captcha(self) -> None:
        # 优先 Pure CDP 的 shadow-DOM 精准点击;未命中或非致命异常时兜底 PyAutoGUI 点击
        try:
            res = self._sb.solve_captcha()
            if res is not False:
                return
            self._logger.info("CDP solve_captcha 未命中已知选择器,回退 gui_click_captcha...")
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise
            self._logger.warning(f"CDP solve_captcha 异常({type(exc).__name__}),回退 gui_click_captcha...")
        self._sb.gui_click_captcha()

    def execute_script(self, script: str, *args: Any) -> Any:
        # 兼容极少数传入 _CdpElement 的调用(如 arguments[0].click() / scrollIntoView)
        if args and any(isinstance(a, _CdpElement) for a in args):
            el = args[0]
            if isinstance(el, _CdpElement):
                if "click()" in script:
                    return self.execute_script(
                        "var els=document.querySelectorAll(arguments[0]);"
                        "if(els[arguments[1]]) els[arguments[1]].click();",
                        el._selector,
                        el._index,
                    )
                if "scrollIntoView" in script:
                    return self.execute_script(
                        "var els=document.querySelectorAll(arguments[0]);"
                        "if(els[arguments[1]]) els[arguments[1]].scrollIntoView({block:'center'});",
                        el._selector,
                        el._index,
                    )
        if args:
            payload = json.dumps(list(args), ensure_ascii=False)
            wrapped = f"(function() {{\n{script}\n}}).apply(null, {payload})"
        else:
            wrapped = f"(function() {{\n{script}\n}})()"
        return self._sb.evaluate(wrapped)

    def find_elements(self, _by: Any, selector: str) -> list[_CdpElement]:
        cnt = self.execute_script(
            "return document.querySelectorAll(arguments[0]).length;", selector
        )
        n = int(cnt or 0)
        return [_CdpElement(self, selector, i) for i in range(n)]

    def find_element(self, _by: Any, selector: str) -> _CdpElement:
        els = self.find_elements(_by, selector)
        if not els:
            raise LookupError(f"Element not found: {selector}")
        return els[0]

    def uc_click(self, selector: str) -> None:
        self._sb.click(selector)

    def save_screenshot(self, path: str) -> None:
        self._sb.save_screenshot(str(path))

    def quit(self) -> None:
        # 先发 browser.close() 让 Linux 下的 Chrome 把持久化 Profile Cookies 完整刷盘
        try:
            import mycdp
            drv = getattr(self._sb.driver, "cdp_base", self._sb.driver)
            self._sb.loop.run_until_complete(drv.connection.send(mycdp.browser.close()))
            time.sleep(0.5)
        except Exception:
            pass
        self._sb.quit()


def _safe_navigate(
    driver,
    url: str,
    logger,
    *,
    use_reconnect: bool = False,
    reconnect_time: int = 3,
) -> None:
    """安全导航封装(v1.9.0):

    - Pure CDP Mode(is_cdp_mode=True):始终走原生 sb.open(url),无 ChromeDriver 重连/弹窗问题。
    - 旧 UC Mode:
      · use_reconnect=True(首次开站 / CF 挑战页带新 clearance 敲门):走 uc_open_with_reconnect
        (配合启动参数 --disable-popup-blocking,既断开 CDP 避检测又防 Chrome 158 杀进程)。
      · use_reconnect=False(已过 CF 的站内跳转 /user/ / 签到复检):优先同标签 default_get。
    """
    try:
        if getattr(driver, "is_cdp_mode", False):
            driver.default_get(url)
            return
        if use_reconnect and callable(getattr(driver, "uc_open_with_reconnect", None)):
            driver.uc_open_with_reconnect(url, reconnect_time=reconnect_time)
            return
        default_get = getattr(driver, "default_get", None)
        if callable(default_get):
            default_get(url)
            return
        raw_get = getattr(driver, "get", None)
        if callable(raw_get):
            raw_get(url)
            return
        uc_open = getattr(driver, "uc_open_with_reconnect", None)
        if callable(uc_open):
            uc_open(url, reconnect_time=reconnect_time)
            return
        raise RuntimeError("driver 缺少可用的导航方法(default_get/get/uc_open_with_reconnect)")
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(
                f"导航 {url} 时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                stage="navigate",
            ) from exc
        raise


# ============================================================
# 浏览器:Xvfb + Pure CDP(自动降级 UC),过 CF,保持存活
# ============================================================
@dataclass(frozen=True)
class _CFPageState:
    """一次 CF 页面快照。页面离开挑战页是唯一通过判据;cf_clearance 仅作诊断与敲门信号。"""

    html: str
    title: str
    clearance: str | None
    url: str = ""

    @property
    def browser_error(self) -> str | None:
        return _is_browser_error_page(self.html, self.title, self.url)

    @property
    def origin_5xx(self) -> bool:
        return _is_origin_5xx_page(self.html, self.title)

    @property
    def challenge(self) -> bool:
        return _is_cf_challenge_page(self.html, self.title)

    @property
    def blocked(self) -> bool:
        return _is_cf_blocked_page(self.html, self.title)

    @property
    def verifying(self) -> bool:
        """是否正处于 CF 自动转圈验证中(Verifying you are human),此时不宜急着重导航打断。"""
        low = (self.html or "").lower()
        return self.challenge and any(tok in low for tok in _CF_VERIFYING_TOKENS)

    @property
    def transitional(self) -> bool:
        return (
            len(self.html or "") < _CF_MIN_REAL_PAGE_LEN
            and not self.blocked
            and not self.browser_error
            and not self.origin_5xx
        )

    @property
    def passed(self) -> bool:
        return (
            not self.challenge
            and not self.transitional
            and not self.browser_error
            and not self.origin_5xx
        )


def _get_cf_clearance(driver) -> str | None:
    """返回当前页面域下非空的 cf_clearance;读取失败视为不存在(驱动死亡时上抛)。"""
    try:
        for cookie in driver.get_cookies():
            name = cookie.get("name") if isinstance(cookie, dict) else getattr(cookie, "name", "")
            val = cookie.get("value") if isinstance(cookie, dict) else getattr(cookie, "value", "")
            if name == "cf_clearance" and val:
                return str(val)
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(
                f"读取 cookie 时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                stage="read_cookies",
            ) from exc
    return None


def _read_cf_page_state(driver) -> _CFPageState:
    try:
        html = driver.page_source or ""
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(
                f"读取 page_source 时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                stage="read_page_source",
            ) from exc
        html = ""
    try:
        title = driver.title or ""
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(
                f"读取 title 时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                stage="read_title",
            ) from exc
        title = "?"
    try:
        url = getattr(driver, "current_url", "") or ""
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(
                f"读取 current_url 时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                stage="read_url",
            ) from exc
        url = ""
    return _CFPageState(
        html=html,
        title=title,
        clearance=_get_cf_clearance(driver),
        url=url,
    )


def _wait_for_cf_page_state(
    driver,
    wait_sec: int,
    *,
    quiet_sec: int = 9,
    poll_interval: int = 3,
) -> _CFPageState:
    """先完全静默等 quiet_sec(零 driver 调用),再低频轮询页面状态,直到通过/封锁/错误/超时。"""
    quiet = max(0, min(int(quiet_sec), int(wait_sec)))
    if quiet:
        time.sleep(quiet)
    state = _read_cf_page_state(driver)
    remaining = max(0, int(wait_sec) - quiet)
    step = max(1, int(poll_interval))
    while remaining > 0 and not (
        state.passed or state.blocked or state.browser_error or state.origin_5xx
    ):
        nap = min(step, remaining)
        time.sleep(nap)
        remaining -= nap
        state = _read_cf_page_state(driver)
    return state


def _raise_if_non_cf_terminal(state: _CFPageState, *, proxy: str | None = None) -> None:
    """将浏览器网络错误页 / 源站 5xx 从 CF 挑战流程中及时分流,绝不误报为 CF 拦截。"""
    if state.browser_error:
        err_code = state.browser_error
        if proxy:
            raise JmProxyError(
                f"经代理访问首页渲染为 Chrome 网络错误页({err_code}, url={state.url!r} title={state.title!r})",
                stage="open_pass_cf",
                browser_error=err_code,
            )
        raise JmNetworkError(
            f"访问首页渲染为 Chrome 网络错误页({err_code}, url={state.url!r} title={state.title!r})",
            stage="open_pass_cf",
            browser_error=err_code,
        )
    if state.origin_5xx:
        raise JmNetworkError(
            f"JM 源站返回 5xx 临时错误页(title={state.title!r} page_len={len(state.html)}),非 IP 被 CF 封锁",
            stage="origin_5xx",
        )


def _solve_cf_challenge(
    driver,
    logger,
    *,
    max_click_attempts: int = 4,
    max_clearance_navigations: int = 3,
    post_click_wait_sec: int = 12,
    post_reload_wait_sec: int = 8,
    proxy: str | None = None,
) -> _CFPageState:
    """点击 Turnstile / 带新发 clearance 导航,直到页面真正离开挑战页。"""
    is_cdp = bool(getattr(driver, "is_cdp_mode", False))

    def _renavigate(reason: str) -> _CFPageState:
        logger.info(reason)
        try:
            # Pure CDP Mode 用 sb.open();老 UC Mode 在 CF 挑战页敲门用 use_reconnect=True 避开 CDP 附着态检测
            _safe_navigate(
                driver,
                HOME_URL,
                logger,
                use_reconnect=(not is_cdp),
                reconnect_time=4,
            )
            st = _wait_for_cf_page_state(driver, post_reload_wait_sec)
        except JmBrowserCrashed:
            raise
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise JmBrowserCrashed(
                    f"带 clearance 重新导航时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                    stage="open_pass_cf",
                ) from exc
            logger.warning(f"重新导航异常(回到点击流程): {type(exc).__name__}: {exc}")
            st = _read_cf_page_state(driver)
        _raise_if_non_cf_terminal(st, proxy=proxy)
        if st.blocked:
            raise JmCloudflareBlocked(
                f"重新导航后进入 CF 终态封锁页(title={st.title!r} page_len={len(st.html)})",
                stage="open_pass_cf",
                terminal_blocked=True,
            )
        return st

    state = _read_cf_page_state(driver)
    _raise_if_non_cf_terminal(state, proxy=proxy)
    if state.blocked:
        raise JmCloudflareBlocked(
            f"进入 CF 终态封锁页(title={state.title!r} page_len={len(state.html)})",
            stage="open_pass_cf",
            terminal_blocked=True,
        )
    if state.passed:
        return state

    clicks = 0
    navs = 0
    used: set[str] = set()
    had_fresh_clearance = False

    # v1.9.0: 持久化 Profile 可能残留上次过期的 cf_clearance;若首次进站已带着它却仍在挑战页,
    # 先标记为已用旧值,防止拿昨天过期的凭证白跑一次重导航。
    if state.clearance and state.challenge:
        used.add(state.clearance)
        logger.info("检测到进站前已有残留 cf_clearance 但页面仍在挑战页,标为旧值待重新获取")

    for _ in range(max_click_attempts + max_clearance_navigations + 2):
        # ① 手上有未用过的新发 clearance → 先确认非正在转圈,再带它敲门
        if (
            state.clearance
            and state.clearance not in used
            and navs < max_clearance_navigations
        ):
            used.add(state.clearance)
            navs += 1
            state = _renavigate(
                f"拿到未使用过的 cf_clearance(第 {navs}/{max_clearance_navigations} 次),"
                f"页面仍={state.title!r} len={len(state.html)} → 带它重新导航首页补上最后一跳..."
            )
            if state.passed:
                logger.info(
                    f"✓ 带 cf_clearance 导航首页成功(第 {navs} 次),已进入真实首页"
                    f"(title={state.title!r} page_len={len(state.html)})"
                )
                return state
            logger.info(
                f"该 clearance 未被放行(导航后仍={state.title!r} len={len(state.html)}),"
                "不再复用此值,回到点击流程重新拿一张。"
            )
            continue

        # ② 没有可用凭证 → 点击(点击预算用尽则收尾)
        if clicks >= max_click_attempts:
            break
        before_cookie = state.clearance
        clicks += 1
        logger.info(
            f"第 {clicks}/{max_click_attempts} 次点击 CF Turnstile"
            f"(挑战页仍在,cf_clearance cookie="
            f"{'存在但已用过' if before_cookie else '不存在'})..."
        )
        try:
            driver.uc_gui_click_captcha()
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise JmBrowserCrashed(
                    f"第 {clicks} 次 Turnstile 点击时浏览器驱动已断开: {type(exc).__name__}: {exc}",
                    stage="open_pass_cf",
                ) from exc
            logger.warning(
                f"第 {clicks} 次 Turnstile 点击调用异常(继续观察页面): "
                f"{type(exc).__name__}: {exc}"
            )

        state = _wait_for_cf_page_state(driver, post_click_wait_sec)
        _raise_if_non_cf_terminal(state, proxy=proxy)
        if state.blocked:
            raise JmCloudflareBlocked(
                f"点击后进入 CF 终态封锁页(title={state.title!r} page_len={len(state.html)})",
                stage="open_pass_cf",
                terminal_blocked=True,
            )
        if state.passed:
            logger.info(f"✓ 第 {clicks} 次点击后页面已直接离开 CF 挑战页")
            return state

        # v1.9.0: 若页面刚拿到新 clearance 且还在 "Verifying you are human" 转圈,额外静默 6s 看能否自己跳进首页
        if (
            state.clearance
            and state.clearance not in used
            and state.verifying
            and post_click_wait_sec >= 6
        ):
            logger.info("页面已获新 cf_clearance 且仍在转圈验证,额外静默 6 秒等待自动跳转...")
            time.sleep(6)
            state = _read_cf_page_state(driver)
            _raise_if_non_cf_terminal(state, proxy=proxy)
            if state.blocked:
                raise JmCloudflareBlocked(
                    f"转圈等待后进入 CF 终态封锁页(title={state.title!r} page_len={len(state.html)})",
                    stage="open_pass_cf",
                    terminal_blocked=True,
                )
            if state.passed:
                logger.info(f"✓ 第 {clicks} 次点击后静默等待自动离开 CF 挑战页")
                return state

        if state.clearance and state.clearance not in used:
            had_fresh_clearance = True
            logger.info(
                f"第 {clicks} 次点击拿到**新发**的 cf_clearance(页面仍={state.title!r} "
                f"len={len(state.html)})→ 下一步带它导航首页,不再点击。"
            )
        elif state.clearance:
            logger.info(
                f"第 {clicks} 次点击后 cf_clearance 仍是已用过的旧值"
                "(说明这次点击未被接受),继续点击换一张。"
            )
        else:
            logger.info(
                f"第 {clicks} 次点击后页面仍是 CF 挑战页且未拿到 cf_clearance,继续点击。"
            )

    zero_clearance = (not had_fresh_clearance) and (not state.clearance)
    raise JmCloudflareBlocked(
        f"共 {clicks} 次点击 + {navs} 次带 clearance 导航后仍停在 CF 挑战页"
        f"(title={state.title!r} page_len={len(state.html)} "
        f"cf_clearance_cookie={'有但均未获放行' if (state.clearance or had_fresh_clearance) else '始终未下发'})",
        stage="open_pass_cf",
        clicks=clicks,
        navs=navs,
        zero_clearance=zero_clearance,
    )


def _log_click_capability(logger) -> None:
    display = os.environ.get("DISPLAY") or "(未设置)"
    try:
        import pyautogui  # noqa: F401
        logger.info(
            f"点击能力自检 OK:DISPLAY={display},pyautogui 可用(可真实点击 Turnstile)"
        )
    except Exception as exc:
        logger.error(
            f"点击能力自检失败:DISPLAY={display},pyautogui 不可用"
            f"({type(exc).__name__}: {exc})。Turnstile 真实点击兜底将受限 —— 这是**环境问题,与出口 IP 无关**,"
            "请确认 python3-tk / python3-xlib 已装。"
        )


def _launch_cdp_driver(
    logger,
    proxy: str | None,
    profile_dir: str | None,
    browser_timezone: str,
) -> _CdpDriverAdapter:
    """启动 SeleniumBase Pure CDP Mode (sb_cdp.Chrome) 并返回统一适配器。"""
    from seleniumbase import sb_cdp

    cdp_kwargs: dict[str, Any] = {
        "headed": True,
        "lang": "en-US,en;q=0.9",
    }
    if proxy:
        cdp_kwargs["proxy"] = proxy
    if profile_dir:
        cdp_kwargs["user_data_dir"] = profile_dir
    if browser_timezone:
        cdp_kwargs["tzone"] = browser_timezone
    logger.info(
        f"启动 Chrome Pure CDP(sb_cdp, proxy={proxy or '直连'}, "
        f"profile={'持久化' if profile_dir else '临时'}, tz={browser_timezone or '系统默认'})..."
    )
    sb = sb_cdp.Chrome(HOME_URL, **cdp_kwargs)
    return _CdpDriverAdapter(sb, logger)


def _launch_uc_driver(
    logger,
    proxy: str | None,
    profile_dir: str | None,
    browser_timezone: str,
) -> Any:
    """启动传统 SeleniumBase UC Mode (Driver(uc=True)) 作为兜底引擎。"""
    from seleniumbase import Driver

    if browser_timezone:
        os.environ["TZ"] = browser_timezone
    driver_kwargs: dict[str, Any] = {
        "uc": True,
        "headless": False,
        "chromium_arg": "--disable-popup-blocking",
    }
    if proxy:
        driver_kwargs["proxy"] = proxy
    if profile_dir:
        driver_kwargs["user_data_dir"] = profile_dir
    logger.info(
        f"启动 Chrome UC(Driver, proxy={proxy or '直连'}, "
        f"profile={'持久化' if profile_dir else '临时'}, tz={browser_timezone or '系统默认'})..."
    )
    driver = Driver(**driver_kwargs)
    logger.info(f"导航首页过 CF: {HOME_URL}")
    _safe_navigate(driver, HOME_URL, logger, use_reconnect=True, reconnect_time=4)
    return driver


def _open_browser_pass_cf(
    logger,
    context,
    proxy: str | None = None,
    *,
    engine: str = "auto",
    persist_profile: bool = True,
    browser_timezone: str = "",
):
    """打开 Xvfb + Pure CDP(或降级 UC),导航首页过 CF Turnstile,返回 (driver, vdisplay)。"""
    from xvfbwrapper import Xvfb

    if proxy:
        _preflight_proxy(proxy, logger)

    profile_dir = _prepare_profile_dir(context, persist_profile, logger)

    logger.info("启动 Xvfb 虚拟显示器(无头服务器靠它给浏览器一个真实屏幕)...")
    vdisplay = Xvfb(width=1280, height=800)
    vdisplay.start()
    os.environ["DISPLAY"] = f":{vdisplay.new_display}"
    _log_click_capability(logger)

    eng = (engine or "auto").strip().lower()
    driver = None
    used_engine = "uc"
    try:
        if eng in ("auto", "cdp"):
            try:
                driver = _launch_cdp_driver(logger, proxy, profile_dir, browser_timezone)
                used_engine = "cdp"
            except Exception as exc:
                if eng == "cdp":
                    raise
                logger.warning(
                    f"Pure CDP 启动失败({type(exc).__name__}: {exc}),自动降级为 UC Mode..."
                )
                driver = _launch_uc_driver(logger, proxy, profile_dir, browser_timezone)
                used_engine = "uc"
        else:
            driver = _launch_uc_driver(logger, proxy, profile_dir, browser_timezone)
            used_engine = "uc"

        init_wait = 12 if used_engine == "cdp" else 15
        logger.info(f"等待 CF 后台完成初始评估({init_wait} 秒, engine={used_engine})...")
        time.sleep(init_wait)
        state = _solve_cf_challenge(driver, logger, proxy=proxy)
        logger.info(
            f"✓ CF 通过(engine={used_engine},页面已离开挑战页,cf_clearance cookie="
            f"{'存在' if state.clearance else '不存在'} title={state.title!r} "
            f"page_len={len(state.html)}),浏览器保持存活"
        )
        try:
            ua = driver.execute_script("return navigator.userAgent")
            if ua:
                logger.info(f"UA: {str(ua)[:65]}...")
        except Exception:
            pass
        return driver, vdisplay
    except Exception as exc:
        _try_save_error_screenshot(driver, context, logger)
        _quit_browser(driver, vdisplay)
        if isinstance(exc, (JmCloudflareBlocked, JmProxyError, JmBrowserCrashed, JmNetworkError)):
            raise
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(f"过 CF 阶段浏览器驱动崩溃: {type(exc).__name__}: {exc}") from exc
        logger.error(f"浏览器过 CF 异常: {exc}")
        raise JmCloudflareBlocked(f"浏览器过 CF 异常: {exc}") from exc


def _quit_browser(driver, vdisplay) -> None:
    try:
        if driver is not None:
            driver.quit()
    except Exception:
        pass
    try:
        if vdisplay is not None:
            vdisplay.stop()
    except Exception:
        pass


def _cleanup_old_screenshots(data_dir: Path, logger) -> None:
    """按保留上限（最多 15 张、最长 14 天）滚动清理旧故障截图，防止长期占满节点磁盘。"""
    try:
        files = sorted(
            [*data_dir.glob("cf_error_*.png"), *data_dir.glob("cf_error_*.jpg"), *data_dir.glob("sign_error_*.png")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    now_ts = time.time()
    removed = 0
    for idx, fpath in enumerate(files):
        try:
            if idx >= SCREENSHOT_MAX_COUNT or (now_ts - fpath.stat().st_mtime) > SCREENSHOT_MAX_AGE_SEC:
                fpath.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    if removed:
        logger.info(f"已自动清理 {removed} 张超期或超量历史故障截图")


def _try_save_error_screenshot(driver, context, logger, *, prefix: str = "cf_error") -> str | None:
    """保存浏览器现场故障截图到实例 data_dir 并触发旧截图滚动清理，返回截图文件名。"""
    try:
        data_dir = getattr(context, "data_dir", "") or ""
        if data_dir and driver is not None:
            target_dir = Path(data_dir)
            target_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{prefix}_{int(time.time())}.png"
            path = target_dir / filename
            driver.save_screenshot(str(path))
            logger.info(f"失败截图已存: {path}")
            _cleanup_old_screenshots(target_dir, logger)
            return filename
    except Exception as exc:
        logger.warning(f"保存失败截图未能完成: {exc}")
    return None

def _is_cf_challenge_page(html: str, title: str = "") -> bool:
    """判断是否停在 CF 挑战/拦截页(而非真实业务页)。

    v1.9.0: 体积守卫从 30KB 扩至 80KB(实测挑战页已涨至 ~45KB,真首页 >500KB),
    并补全繁体中文与德语等常见本地化 CF title。
    """
    low = (html or "").lower()
    t = (title or "").lower()
    n = len(low)
    if _is_origin_5xx_page(html, title):
        return False
    if any(k in t for k in _CF_CHALLENGE_TITLES):
        return True
    if any(k in low for k in (
        "sorry, you have been blocked", "you have been blocked by",
        "error 1020", "cf-error-details",
    )):
        return True
    if n < _CF_MAX_CHALLENGE_PAGE_LEN and any(k in low for k in (
        "just a moment", "cf-browser-verification", "turnstile",
        "cf_chl_opt", "challenge-platform", "/cdn-cgi/challenge",
        "verifying you are human", "performing security verification",
    )):
        return True
    return False


def _is_cf_blocked_page(html: str, title: str = "") -> bool:
    """终态封锁页(出口 IP 被挡,等也不会自己跳转):Attention Required / blocked / 1020。"""
    if _is_origin_5xx_page(html, title):
        return False
    low = (html or "").lower()
    t = (title or "").lower()
    return (
        "attention required" in t or "access denied" in t
        or "sorry, you have been blocked" in low
        or "you have been blocked by" in low
        or "error 1020" in low or "cf-error-details" in low
    )


# ============================================================
# 真实点击 helper(不可见元素秒切 JS click,可见元素真实点击→兜底)
# ============================================================
def _is_selector_visible(driver, selector: str) -> bool | None:
    """用轻量 JS 判断元素是否可见。若 driver 无法执行该探测返回 None(按旧流程走)。"""
    try:
        res = driver.execute_script(
            "var el=document.querySelector(arguments[0]);"
            "if(!el) return null;"
            "var cs=window.getComputedStyle ? window.getComputedStyle(el) : null;"
            "if(cs && (cs.display==='none' || cs.visibility==='hidden' || cs.opacity==='0')) return false;"
            "return !!(el.offsetWidth || el.offsetHeight || (el.getClientRects && el.getClientRects().length));",
            selector,
        )
        if isinstance(res, bool):
            return res
    except Exception:
        pass
    return None


def _genuine_click(driver, selector: str, label: str, logger) -> bool:
    """元素不可见时直接 JS click(省去 uc_click 7 秒无效等待);可见或无法判定时三层兜底。"""
    # 0) 快速可见性探测:JM 的 modal 按钮常在不可见状态,旧逻辑每次白卡 7s 后必走 JS click
    vis = _is_selector_visible(driver, selector)
    if vis is False:
        try:
            clicked = driver.execute_script(
                "var el=document.querySelector(arguments[0]);"
                "if(!el) return false;"
                "el.click();"
                "return true;",
                selector,
            )
            if clicked:
                logger.info(f"✓ JS click [{label}] ({selector})(元素不可见,跳过等待直接触发 handler)")
                return True
        except Exception as exc:
            logger.warning(f"直连 JS click [{label}] 异常({type(exc).__name__}),回退常规点击链")

    # 1) 真实点击(uc_click / CDP click)
    uc_click = getattr(driver, "uc_click", None)
    if callable(uc_click):
        try:
            uc_click(selector)
            logger.info(f"✓ uc_click [{label}] ({selector})")
            return True
        except Exception as exc:
            logger.warning(f"uc_click [{label}] 失败({type(exc).__name__}),尝试普通点击")

    # 2) 普通 WebDriver / 适配器元素点击
    try:
        from selenium.webdriver.common.by import By
        by_css = By.CSS_SELECTOR
    except Exception:
        by_css = "css selector"

    try:
        el = driver.find_element(by_css, selector)
        try:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
        except Exception:
            pass
        el.click()
        logger.info(f"✓ 普通 click [{label}] ({selector})")
        return True
    except Exception as exc:
        logger.warning(f"普通 click [{label}] 失败({type(exc).__name__}),尝试 JS click 兜底")

    # 3) JS click 兜底
    try:
        el = driver.find_element(by_css, selector)
        driver.execute_script("arguments[0].click();", el)
        logger.info(f"✓ JS click [{label}] ({selector})(绕过可见性触发 handler)")
        return True
    except Exception as exc:
        logger.error(f"点击 [{label}] ({selector}) 三种方式均失败: {type(exc).__name__}: {exc}")
        return False


def _js_show_modal(driver, selector: str, logger) -> None:
    """解除目标模态框可能残留的内联隐藏属性并调用 Bootstrap modal('show') 打开弹窗。"""
    try:
        driver.execute_script(
            "var el=document.querySelector(arguments[0]);"
            "if(el){"
            "  el.style.removeProperty('display');"
            "  el.style.removeProperty('visibility');"
            "  el.style.removeProperty('pointer-events');"
            "}"
            "if(window.jQuery){jQuery(arguments[0]).modal('show');}",
            selector,
        )
    except Exception as exc:
        logger.warning(f"显示模态框 {selector} 异常(继续): {exc}")

_JS_DISMISS_OVERLAYS = (
    "var preserve=arguments[0];"
    "var hidden=0;"
    "function keep(el){try{return preserve&&(el.matches(preserve)||el.closest(preserve));}catch(e){return false;}}"
    "function hide(el){if(!el||keep(el))return;el.style.setProperty('display','none','important');"
    "el.style.setProperty('visibility','hidden','important');el.style.setProperty('pointer-events','none','important');"
    "el.classList.remove('show','in');hidden++;}"
    "['.float-right-image','.black-back','.modal-backdrop','.change-energy-popup','.modal.show','.modal.in',"
    "'.modal[style*=\"display: block\"]'].forEach(function(sel){"
    "document.querySelectorAll(sel).forEach(hide);});"
    "try{localStorage.setItem('float-right-image-close','1');}catch(e){}"
    "if(document.body){document.body.style.overflow='';document.body.style.paddingRight='';}"
    "return {hidden:hidden,preserve:preserve};"
)


def _dismiss_overlays(driver, logger, preserve_selector: str | None = None) -> None:
    try:
        result = driver.execute_script(_JS_DISMISS_OVERLAYS, preserve_selector)
        hidden = result.get("hidden") if isinstance(result, dict) else result
        if hidden:
            logger.info(f"已清理可能遮挡点击的广告/浮层 hidden={hidden} preserve={preserve_selector}")
    except Exception as exc:
        logger.warning(f"清理广告/浮层异常(继续): {type(exc).__name__}: {exc}")


# ============================================================
# 登录态探测与账密登录(v1.9.0: 持久化会话复用 + 真实等待登录完成 + 精准判错)
# ============================================================
def _wait_present(driver, selector: str, timeout: int, logger) -> bool:
    try:
        from selenium.webdriver.common.by import By
        by_css = By.CSS_SELECTOR
    except Exception:
        by_css = "css selector"
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if driver.find_elements(by_css, selector):
                return True
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise JmBrowserCrashed(f"等待 {selector} 时驱动已断开: {exc}") from exc
        time.sleep(1.0)
    return False


def _snapshot_auth_cookies(driver) -> dict[str, str]:
    """读取与登录态相关的 Cookie 快照(remember/remember_id/yuo1/AVS)。"""
    snap: dict[str, str] = {}
    try:
        for c in driver.get_cookies():
            name = c.get("name") if isinstance(c, dict) else getattr(c, "name", "")
            val = c.get("value") if isinstance(c, dict) else getattr(c, "value", "")
            if name in (*_AUTH_COOKIE_NAMES, "AVS") and val:
                snap[str(name)] = str(val)
    except Exception as exc:
        if _is_driver_dead_exc(exc):
            raise JmBrowserCrashed(f"读取登录 Cookie 时驱动已断开: {exc}") from exc
    return snap


def _detect_credential_error_text(html: str, driver=None) -> str | None:
    """检测登录弹窗或提示条是否明确给出账密错误文案。返回命中片段或 None。"""
    # 先尝试直接读 #login-modal 和常见提示容器的纯文本,避免误扫整页脚本
    texts: list[str] = []
    if driver is not None:
        try:
            modal_txt = driver.execute_script(
                "var parts=[];"
                "['#login-modal','.alert-danger','.alert-warning','.swal2-html-container','.toast-message']"
                ".forEach(function(sel){document.querySelectorAll(sel).forEach(function(el){"
                "var t=(el.innerText||'').trim(); if(t) parts.push(t);});});"
                "return parts.join(' | ');"
            )
            if modal_txt:
                texts.append(str(modal_txt))
        except Exception:
            pass
    if html:
        # 仅在没有读取到可见弹窗文本时检查较短错误片段,避免扫描 550KB 全页误报
        if not texts and len(html) < 40000:
            texts.append(html)
    joined = " ".join(texts).lower()
    for tok in _CREDENTIAL_ERROR_TOKENS:
        if tok.lower() in joined:
            return tok
    return None


def _try_reuse_existing_session(driver, logger) -> str | None:
    """持久化 Profile 复用检查(v1.10.0):确认 180 天登录态有效并导航至 /user/ 标准签到页。

    根因修复(2026-12-04 ~ 12-11 连续 8 天故障):
    v1.9.0 在首页(/)匹配到顶部导航的 ``data-dailyid`` 后直接停在首页返回，但首页初始 DOM 并未预渲染
    ``#bouns-popup`` 内的 ``.login-bouns`` 签到提交按钮（该按钮在 ``/user/`` 个人中心页预渲染，或在首页需
    点击 ``[data-dailyid]`` 入口动态加载）。因此命中首页登录特征或持久化记住态 Cookie 时，统一进入 ``/user/``
    核实有效会话并就位标准签到页；仅当 ``/user/`` 源站 5xx 且首页已确认存在 ``data-dailyid`` 时回退首页保底。
    """
    try:
        html = driver.page_source or ""
    except Exception:
        html = ""
    m = re.search(r'data-dailyid=["\'](\d+)["\']', html)
    home_daily_id = m.group(1) if m else None

    auth_cookies = _snapshot_auth_cookies(driver)
    has_remember = any(k in auth_cookies for k in _AUTH_COOKIE_NAMES)
    if home_daily_id is None and not has_remember:
        return None

    if home_daily_id is not None:
        logger.info(
            f"检测到首页持久化登录态(data-dailyid={home_daily_id}),导航 /user/ 进入标准签到页并核实会话..."
        )
    else:
        logger.info(
            f"检测到持久化登录 Cookie({[k for k in _AUTH_COOKIE_NAMES if k in auth_cookies]}),"
            "试探 /user/ 确认会话是否仍有效..."
        )

    try:
        daily_id = _goto_user_and_get_daily_id(driver, logger, recheck_on_missing=False)
        logger.info(f"✓ 持久化会话有效(/user/ data-dailyid={daily_id}),跳过账密登录!")
        return daily_id
    except JmUserPageUnavailable:
        if home_daily_id is not None:
            logger.warning(
                f"/user/ 临时 5xx 不可用,回退至已确认登录态的首页(data-dailyid={home_daily_id})执行保底签到..."
            )
            _safe_navigate(driver, HOME_URL, logger, use_reconnect=False, reconnect_time=3)
            time.sleep(2.0)
            return home_daily_id
        logger.info("持久化会话试探时 /user/ 5xx,交由正常登录/保底流程处理")
        return None
    except JmLoginFailed:
        logger.info("持久化登录会话已过期失效,回到首页执行正常账密登录...")
        _safe_navigate(driver, HOME_URL, logger, use_reconnect=False, reconnect_time=3)
        time.sleep(2.0)
        return None

_JS_LOGIN_DIAG = (
    "var a=[];"
    "document.querySelectorAll(\"input[name='username'],input[name='password'],.login_submit\")"
    ".forEach(function(e){a.push(e.outerHTML.slice(0,140));});"
    "return {jq:(typeof window.jQuery!=='undefined'), cnt:a.length, els:a.slice(0,6)};"
)


def _log_login_diag(driver, logger) -> None:
    try:
        html = driver.page_source or ""
    except Exception:
        html = ""
    try:
        title = driver.title
    except Exception:
        title = "?"
    try:
        url = driver.current_url
    except Exception:
        url = "?"
    logger.warning(
        f"[诊断] url={url} title={title!r} page_len={len(html)} "
        f"is_challenge={_is_cf_challenge_page(html, title)} "
        f"has_login_modal={'login-modal' in html} has_login_username_={'login_username_' in html} "
        f"has_login_submit={'login_submit' in html}"
    )
    try:
        info = driver.execute_script(_JS_LOGIN_DIAG)
        if isinstance(info, dict):
            logger.warning(f"[诊断] jQuery={info.get('jq')} 关键元素数={info.get('cnt')} els={info.get('els')}")
    except Exception as exc:
        logger.warning(f"[诊断] 执行元素探测异常: {exc}")


_JS_FILL_LOGIN = (
    "var btn=document.querySelector(arguments[0]);"
    "if(!btn){return 'NO_SUBMIT_BTN';}"
    "var form=btn.closest('form');"
    "if(!form){return 'NO_FORM';}"
    "var u=form.querySelector(\"[name='username']\");"
    "var p=form.querySelector(\"[name='password']\");"
    "var r=form.querySelector(\"[name='login_remember']\");"
    "if(!u||!p){return 'NO_FIELDS';}"
    "u.value=arguments[1];p.value=arguments[2];if(r){r.checked=true;}"
    "return 'OK';"
)


def _wait_for_login_completion(
    driver,
    before_cookies: dict[str, str],
    logger,
    *,
    timeout_sec: int = 20,
) -> bool:
    """轮询等待 $.post('/login') 真正落袋(v1.9.0,取代旧版盲睡 5s 掐断在途请求)。

    返回 True 表示已观测到登录态生效信号(新登录 Cookie / AVS 刷新 / 页面含 data-dailyid);
    若弹窗明确报账密错误立即抛 JmLoginFailed(explicit_cred_error=True);
    超时返回 False(由后续 /user/ 导航做最终核实)。
    """
    deadline = time.monotonic() + max(1, int(timeout_sec))
    time.sleep(2.0)  # 先给 $.post('/login') 基础 RTT 时间
    while True:
        # 1) 先查是否明确弹出账密错误提示
        cred_err = _detect_credential_error_text("", driver=driver)
        if cred_err:
            raise JmLoginFailed(
                f"登录弹窗提示凭证错误(命中={cred_err!r})",
                stage="login_response",
                explicit_cred_error=True,
            )

        # 2) 检查 Cookie 变化(新增 remember/remember_id/yuo1 或 AVS 刷新)
        now_cookies = _snapshot_auth_cookies(driver)
        new_remember = [
            k for k in _AUTH_COOKIE_NAMES
            if k in now_cookies and now_cookies.get(k) != before_cookies.get(k)
        ]
        avs_changed = (
            "AVS" in now_cookies
            and before_cookies.get("AVS") is not None
            and now_cookies.get("AVS") != before_cookies.get("AVS")
        )
        if new_remember or avs_changed:
            logger.info(
                f"✓ 检测到登录 Cookie 写入(new_remember={new_remember}, avs_changed={avs_changed}),"
                "等待 1.5s 让页面状态稳定..."
            )
            time.sleep(1.5)
            return True

        # 3) 检查页面 DOM 是否已刷新出 data-dailyid
        try:
            has_daily = driver.execute_script(
                "return !!document.querySelector('[data-dailyid]');"
            )
            if has_daily:
                logger.info("✓ 检测到页面已出现 data-dailyid(登录跳转完成)")
                time.sleep(1.0)
                return True
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise JmBrowserCrashed(f"等待登录完成时驱动已断开: {exc}") from exc

        if time.monotonic() >= deadline:
            logger.warning(
                f"等待登录完成超时({timeout_sec}s 未观测到 Cookie/DOM 变化),继续导航 /user/ 核实..."
            )
            return False
        time.sleep(1.0)


def _genuine_login(driver, username: str, password: str, logger) -> None:
    """真浏览器账密登录:等登录按钮出现 → JS 填表 → 点击触发 $.post('/login') → 轮询等落袋。"""
    if not _wait_present(driver, SEL_LOGIN_SUBMIT, 12, logger):
        logger.info("首页暂未见登录按钮,同标签页重新导航首页后再等...")
        try:
            _safe_navigate(driver, HOME_URL, logger, use_reconnect=False, reconnect_time=4)
            time.sleep(3.0)
            try:
                driver.uc_gui_click_captcha()
            except Exception as exc:
                if _is_driver_dead_exc(exc):
                    raise JmBrowserCrashed(f"重导航后点击 CF 时驱动已断开: {exc}") from exc
        except JmBrowserCrashed:
            raise
        except Exception as exc:
            logger.warning(f"重新导航首页异常(继续): {exc}")
        time.sleep(2.0)
        if not _wait_present(driver, SEL_LOGIN_SUBMIT, 18, logger):
            _log_login_diag(driver, logger)
            try:
                _html = driver.page_source or ""
            except Exception as exc:
                if _is_driver_dead_exc(exc):
                    raise JmBrowserCrashed(f"等待登录按钮时驱动已断开: {exc}") from exc
                _html = ""
            try:
                _title = driver.title
            except Exception:
                _title = ""
            try:
                _url = getattr(driver, "current_url", "") or ""
            except Exception:
                _url = ""
            err_code = _is_browser_error_page(_html, _title, _url)
            if err_code:
                raise JmProxyError(
                    f"首页渲染为 Chrome 网络错误页({err_code})— 代理/网络不可达",
                    stage="wait_login_form_neterr",
                    browser_error=err_code,
                )
            if _is_cf_challenge_page(_html, _title):
                raise JmCloudflareBlocked(
                    "首页被 Cloudflare 拦截(Attention Required/挑战页)— 此出口 IP 过不了盾",
                    stage="wait_login_form_cf",
                )
            raise JmLoginEndpointError(
                "登录按钮 .login_submit 始终未出现(真首页未加载完 / 选择器变化)", stage="wait_login_form",
            )
    logger.info("登录入口已就绪")

    before_cookies = _snapshot_auth_cookies(driver)
    _dismiss_overlays(driver, logger)
    _js_show_modal(driver, SEL_LOGIN_MODAL, logger)
    time.sleep(1.5)
    _dismiss_overlays(driver, logger, preserve_selector=SEL_LOGIN_MODAL)
    try:
        ret = driver.execute_script(_JS_FILL_LOGIN, SEL_LOGIN_SUBMIT, username, password)
    except Exception as exc:
        _log_login_diag(driver, logger)
        raise JmLoginEndpointError(f"JS 填写登录表单异常: {type(exc).__name__}: {exc}", stage="fill_login_form") from exc
    logger.info(f"填表结果: {ret}")
    if ret != "OK":
        _log_login_diag(driver, logger)
        raise JmLoginEndpointError(f"填写登录表单失败(返回 {ret})", stage="fill_login_form", fill_ret=ret)

    time.sleep(0.5)
    logger.info("真实点击登录按钮 .login_submit(触发页面原生 $.post('/login'))...")
    if not _genuine_click(driver, SEL_LOGIN_SUBMIT, "登录按钮", logger):
        raise JmLoginEndpointError("点击登录按钮失败", stage="click_login")
    logger.info("已点击登录,轮询等待 $.post('/login') 落袋(最多 20 秒)...")
    _wait_for_login_completion(driver, before_cookies, logger, timeout_sec=20)


def _looks_like_error_page(html: str) -> bool:
    low = (html or "").lower()
    if any(k in low for k in ("data-dailyid", "login-bouns", "bouns-popup")):
        return False
    n = len(low)
    if n < 4000:
        return True
    if any(k in low for k in (
        "无法处理此请求", "unable to handle", "currently unable",
        "internal server error", "500 internal", "502 bad gateway",
        "503 service", "504 gateway", "gateway time-out",
    )):
        return True
    return False


def _goto_user_and_get_daily_id(
    driver,
    logger,
    *,
    recheck_on_missing: bool = True,
) -> str:
    """导航 /user/(genuine),确认登录态并取 daily_id。"""

    def _fetch_and_check(attempt_label: str) -> tuple[str | None, str, str, str]:
        logger.info(f"同标签页导航 {USER_URL}({attempt_label})...")
        try:
            _safe_navigate(driver, USER_URL, logger, use_reconnect=False, reconnect_time=3)
        except JmBrowserCrashed:
            raise
        except Exception as exc:
            raise JmNetworkError(f"导航 /user/ 失败: {type(exc).__name__}: {exc}") from exc
        time.sleep(2.0)
        try:
            html = driver.page_source or ""
        except Exception as exc:
            if _is_driver_dead_exc(exc):
                raise JmBrowserCrashed(f"读取 /user/ 页面时驱动已断开: {exc}") from exc
            html = ""
        try:
            title = driver.title or ""
        except Exception:
            title = ""
        try:
            url = getattr(driver, "current_url", "") or ""
        except Exception:
            url = ""
        err_code = _is_browser_error_page(html, title, url)
        if err_code:
            raise JmNetworkError(f"导航 /user/ 渲染为 Chrome 网络错误页({err_code})", stage="goto_user")
        if _is_cf_challenge_page(html, title):
            raise JmCloudflareBlocked("导航 /user/ 被 CF 拦(出现挑战页)", stage="goto_user")
        m = re.search(r'data-dailyid=["\'](\d+)["\']', html)
        if m:
            return m.group(1), html, title, url
        if _looks_like_error_page(html):
            snippet = re.sub(r"\s+", " ", html[:200])
            logger.warning(f"/user/ 返回服务端错误页(len={len(html)},疑似 JM 5xx),将保底改用首页签到")
            raise JmUserPageUnavailable(
                "/user/ 返回 JM 服务端错误页(5xx,与登录态无关)",
                stage="user_page_5xx", page_len=len(html), page_head=snippet,
            )
        return None, html, title, url

    daily_id, html, _t, _u = _fetch_and_check("验证登录态 + 取 daily_id")
    if daily_id:
        logger.info(f"✓ 已登录(/user/ 含 data-dailyid={daily_id})")
        return daily_id

    # 若页面未显式报账密错且允许复核:等 3s 再刷一次 /user/,避开源站 session 刚写入时的瞬时延迟
    cred_err = _detect_credential_error_text(html, driver=driver)
    if recheck_on_missing and not cred_err:
        logger.warning("/user/ 暂未见 data-dailyid 且无明确报错,等待 3 秒后复核一次...")
        time.sleep(3.0)
        daily_id2, html, _t, _u = _fetch_and_check("复核登录态")
        if daily_id2:
            logger.info(f"✓ 复核确认已登录(/user/ 含 data-dailyid={daily_id2})")
            return daily_id2
        cred_err = _detect_credential_error_text(html, driver=driver)

    # 注意:匿名首页本来就含 "logout" 字符串(2026-12-04 实测),不能把 "logout" 当已登录标记
    auth_cookies = _snapshot_auth_cookies(driver)
    has_remember = any(k in auth_cookies for k in _AUTH_COOKIE_NAMES)
    snippet = re.sub(r"\s+", " ", html[:300])
    raise JmLoginFailed(
        f"登录后 /user/ 仍非登录态({'凭证错误:' + cred_err if cred_err else '登录未生效,非明确账密错'})",
        stage="verify_login",
        explicit_cred_error=bool(cred_err),
        has_remember_cookie=has_remember,
        page_url=_u,
        page_head=snippet,
    )


# ============================================================
# 签到(真浏览器:点击 .login-bouns 触发页面原生 $.post)
# ============================================================
def _read_sign_button_state(driver, logger) -> tuple[bool, str]:
    try:
        from selenium.webdriver.common.by import By
        by_css = By.CSS_SELECTOR
    except Exception:
        by_css = "css selector"
    try:
        btn = driver.find_element(by_css, SEL_SIGN_BTN)
        text = (btn.text or "").strip()
        enabled = btn.is_enabled()
        already = (not enabled) or any(k in text for k in ("已簽", "已签", "已經簽", "已经签"))
        logger.info(f".login-bouns 文字={text!r} enabled={enabled} → 已签={already}")
        return already, text
    except Exception as exc:
        logger.warning(f"读取签到按钮状态异常: {type(exc).__name__}: {exc}")
        return False, ""


def _read_dailyid_entry_state(driver, daily_id: str, logger) -> tuple[bool, bool, str]:
    """检查页面上的 ``[data-dailyid]`` 签到入口元素是否存在、是否已直接呈现“已簽到”文案。

    返回 ``(present, already_signed, text)``。
    """
    selector = f'[data-dailyid="{daily_id}"]' if daily_id else "[data-dailyid]"
    try:
        info = driver.execute_script(
            "var el=document.querySelector(arguments[0])||document.querySelector('[data-dailyid]');"
            "if(!el) return null;"
            "var txt=((el.innerText||el.textContent||'')+' '+(el.getAttribute('title')||'')).trim();"
            "var cls=el.className||'';"
            "var dis=!!el.disabled||cls.indexOf('disabled')>=0;"
            "return {text:txt.slice(0,120), disabled:dis};",
            selector,
        )
        if not isinstance(info, dict):
            return False, False, ""
        text = str(info.get("text") or "").strip()
        already = any(k in text for k in ("已簽", "已签", "已經簽", "已经签", "簽到完畢", "签到完毕"))
        if already:
            logger.info(f"[data-dailyid] 入口已显示已签状态: text={text!r}")
        return True, already, text
    except Exception:
        return False, False, ""


def _trigger_dailyid_entry_if_needed(driver, daily_id: str, logger) -> bool:
    """当页面尚未渲染 ``.login-bouns`` 时（如首页保底场景），点击 ``[data-dailyid]`` 动态加载签到弹窗。"""
    if _wait_present(driver, SEL_SIGN_BTN, 1, logger):
        return True
    selectors = [f'[data-dailyid="{daily_id}"]', "[data-dailyid]"] if daily_id else ["[data-dailyid]"]
    for sel in selectors:
        try:
            clicked = driver.execute_script(
                "var el=document.querySelector(arguments[0]);"
                "if(!el) return false;"
                "el.click();"
                "return true;",
                sel,
            )
            if clicked:
                logger.info(f"已点击签到入口 {sel} 触发动态加载签到弹窗,等待 {SEL_SIGN_BTN} 渲染...")
                if _wait_present(driver, SEL_SIGN_BTN, 5, logger):
                    return True
                break
        except Exception as exc:
            logger.debug(f"点击签到入口 {sel} 异常: {exc}")
    return _wait_present(driver, SEL_SIGN_BTN, 1, logger)


def _native_browser_post_sign_fallback(driver, daily_id: str, logger) -> dict[str, Any] | None:
    """真浏览器同源原生 AJAX 签到兜底（当站点改版或首页弹窗未渲染 ``.login-bouns`` 按钮时触发）。

    在已过 CF 且已登录的当前浏览器页面内直接调用站点自身的 ``jQuery.ajax`` / 同源 ``XMLHttpRequest``
    提交 ``POST /ajax/user_daily_sign``，与 ``.login-bouns`` 的原生点击事件等价。
    """
    logger.warning(
        f"页面未找到可点击的 {SEL_SIGN_BTN} 按钮,启动真浏览器同源原生 XHR POST /ajax/user_daily_sign 兜底..."
    )
    js = (
        "var did=arguments[0]||'';"
        "try{"
        "  var xhr=new XMLHttpRequest();"
        "  xhr.open('POST','/ajax/user_daily_sign',false);"
        "  xhr.setRequestHeader('Content-Type','application/x-www-form-urlencoded; charset=UTF-8');"
        "  xhr.setRequestHeader('X-Requested-With','XMLHttpRequest');"
        "  xhr.send(did ? ('daily_id='+encodeURIComponent(did)) : '');"
        "  return {ok:true, status:xhr.status, body:(xhr.responseText||'').slice(0,500)};"
        "}catch(e){"
        "  return {ok:false, error:String(e)};"
        "}"
    )
    try:
        res = driver.execute_script(js, str(daily_id or ""))
    except Exception as exc:
        logger.warning(f"真浏览器原生 XHR 签到兜底调用异常: {exc}")
        return None
    if not isinstance(res, dict) or not res.get("ok"):
        logger.warning(f"真浏览器原生 XHR 签到兜底未成功: {res}")
        return None
    status_code = int(res.get("status") or 0)
    body = str(res.get("body") or "").strip()
    logger.info(f"原生 XHR POST /ajax/user_daily_sign 返回 HTTP {status_code} body={body[:180]!r}")
    if status_code != 200 or not body:
        return None
    try:
        parsed = json.loads(body)
    except Exception:
        parsed = None
    if isinstance(parsed, dict):
        if "error" in parsed:
            err_val = str(parsed.get("error") or "今日已签到")
            return {"category": "already_signed_today", "detail": err_val, "via_fallback": "native_xhr"}
        msg_val = str(parsed.get("msg") or "").strip()
        if msg_val:
            return {"category": "signed_now", "detail": msg_val, "via_fallback": "native_xhr"}
    return {"triggered": True, "status": status_code, "body_preview": body[:180]}


def _genuine_sign(driver, daily_id: str, logger, recheck_url: str = USER_URL) -> dict[str, Any]:
    logger.info("准备打开签到弹窗 #bouns-popup ...")
    # 全程保护 #bouns-popup，避免先传 preserve=None 把签到弹窗自身刷上 display:none !important
    _dismiss_overlays(driver, logger, preserve_selector=SEL_SIGN_POPUP)

    _entry_present, entry_already, entry_text = _read_dailyid_entry_state(driver, daily_id, logger)
    if entry_already:
        return {"category": "already_signed_today", "detail": entry_text or "签到入口已显示今日已签"}

    _trigger_dailyid_entry_if_needed(driver, daily_id, logger)
    _js_show_modal(driver, SEL_SIGN_POPUP, logger)
    time.sleep(2.0)
    _dismiss_overlays(driver, logger, preserve_selector=SEL_SIGN_POPUP)

    already, text = _read_sign_button_state(driver, logger)
    if already:
        return {"category": "already_signed_today", "detail": text or "按钮已禁用/已签到"}

    logger.info("真实点击签到按钮 .login-bouns(触发页面原生 $.post('/ajax/user_daily_sign'))...")
    clicked_ok = _genuine_click(driver, SEL_SIGN_BTN, "签到按钮", logger)
    if not clicked_ok:
        fallback_res = _native_browser_post_sign_fallback(driver, daily_id, logger)
        if isinstance(fallback_res, dict) and fallback_res.get("category") in ("already_signed_today", "signed_now"):
            logger.info(f"✓ 真浏览器同源原生 XHR 兜底签到完成: {fallback_res}")
            return fallback_res
        if not fallback_res:
            raise JmSignEndpointError(
                "点击签到按钮(.login-bouns)失败且同源原生签到请求未获有效响应",
                stage="click_sign",
                daily_id=daily_id,
                current_url=getattr(driver, "current_url", ""),
            )
    time.sleep(4.0)

    logger.info(f"同标签页重载确认签到结果({recheck_url})...")
    try:
        _safe_navigate(driver, recheck_url, logger, use_reconnect=False, reconnect_time=3)
        time.sleep(2.0)
    except JmBrowserCrashed:
        raise
    except Exception as exc:
        logger.warning(f"重载 {recheck_url} 异常(用当前页判定): {exc}")
    html = driver.page_source or ""
    try:
        _t2 = driver.title
    except Exception:
        _t2 = ""
    if _is_cf_challenge_page(html, _t2):
        raise JmCloudflareBlocked(f"重载 {recheck_url} 被 CF 拦", stage="recheck_sign")
    _js_show_modal(driver, SEL_SIGN_POPUP, logger)
    time.sleep(1.5)
    already2, text2 = _read_sign_button_state(driver, logger)
    if already2:
        logger.info("✓ 签到成功(签到后按钮已变已签状态)")
        return {"category": "signed_now", "detail": text2 or "签到后按钮已禁用"}

    _, entry_already2, entry_text2 = _read_dailyid_entry_state(driver, daily_id, logger)
    if entry_already2:
        logger.info("✓ 签到成功(重载后签到入口已变已签状态)")
        return {"category": "signed_now", "detail": entry_text2 or "签到入口已显示已签"}

    for marker in ("今日已簽到", "已簽到", "今日已签到", "已签到", "已經簽到"):
        if marker in html:
            logger.info(f"✓ 兜底:页面含 '{marker}' = 已签")
            return {"category": "signed_now", "detail": marker}

    raise JmSignEndpointError(
        "点击签到后未检测到已签状态(可能点击未触发或被服务端静默拒绝)",
        stage="post_sign_check",
        btn_text=text2,
    )

# ============================================================
# 平台基础:分块 sleep
# ============================================================
def _chunked_sleep(total_sec: int, chunk: int = 30) -> None:
    remaining = total_sec
    while remaining > 0:
        time.sleep(min(chunk, remaining))
        remaining -= chunk


# ============================================================
# 一次完整尝试:开浏览器过 CF → 复用/账密登录 → 签到 → 关浏览器
# ============================================================
def _get_daily_id_from_home(driver, logger) -> str:
    logger.info("保底:同标签页导航首页(/)取 data-dailyid + 验证登录态(绕开 5xx 的 /user/)...")
    try:
        _safe_navigate(driver, HOME_URL, logger, use_reconnect=False, reconnect_time=3)
        time.sleep(2.0)
    except JmBrowserCrashed:
        raise
    except Exception as exc:
        logger.warning(f"保底导航首页异常(继续): {exc}")
    html = driver.page_source or ""
    try:
        _t = driver.title
    except Exception:
        _t = ""
    if _is_cf_challenge_page(html, _t):
        raise JmCloudflareBlocked("保底导航首页被 CF 拦", stage="home_fallback")
    m = re.search(r'data-dailyid=["\'](\d+)["\']', html)
    if m:
        logger.info(f"✓ 保底:首页确认登录态(data-dailyid={m.group(1)})")
        return m.group(1)
    # 匿名首页含 "logout" 和 ".login_submit",故仅当不含 .login_submit 且含业务签到/用户入口时才认登录态
    if (
        ("login-bouns" in html or "userdetails" in html.lower())
        and "login_submit" not in html
    ):
        logger.info("✓ 保底:首页含登录态标志(无 dailyid 但有签到入口且无登录表单),继续签到")
        return ""
    raise JmLoginFailed(
        "保底:首页仍非登录态(登录未生效,非 /user/ 故障)",
        stage="verify_login_home",
        explicit_cred_error=bool(_detect_credential_error_text(html, driver=driver)),
    )


def _login_and_verify(driver, username: str, password: str, logger) -> tuple[str, str]:
    """执行登录并校验登录态(含同会话重登一次兜底,不重过 CF),返回 (daily_id, via)。"""
    for login_try in range(1, 3):
        if login_try > 1:
            logger.warning("首次登录未生效且无账密报错,在已过 CF 的同一浏览器会话内重登一次...")
            _safe_navigate(driver, HOME_URL, logger, use_reconnect=False, reconnect_time=3)
            time.sleep(2.0)
        _genuine_login(driver, username, password, logger)
        try:
            daily_id = _goto_user_and_get_daily_id(driver, logger)
            return daily_id, "user_page"
        except JmUserPageUnavailable as exc:
            logger.warning(f"⚠️ /user/ 页面 JM 服务端不可用({exc}) → 保底改用首页签到...")
            daily_id = _get_daily_id_from_home(driver, logger)
            return daily_id, "homepage_fallback"
        except JmLoginFailed as exc:
            if exc.diag.get("explicit_cred_error"):
                raise  # 明确账密错误,立即终止绝不重试
            if login_try < 2:
                logger.warning(f"第 {login_try} 次登录后未检测到登录态({exc}),准备同会话重登...")
                continue
            # 同会话连续两次登录均未生效但仍无账密报错 → 转可重试的 JmLoginEndpointError 给外层
            raise JmLoginEndpointError(
                f"同一浏览器会话连续 2 次登录后仍未检测到登录态(非明确账密错): {exc}",
                stage="verify_login_retry_exhausted",
                cf_passed=True,
            ) from exc
    raise JmLoginEndpointError("登录流程异常结束", stage="verify_login")


def _attempt_via_outlet(config: dict, context: Any, logger, proxy: str | None) -> RunResult:
    username = (config.get("username") or "").strip()
    password = (config.get("password") or "").strip()
    engine = str(config.get("browser_engine") or "auto").strip().lower()
    persist_profile = bool(config.get("persist_profile", True))
    browser_timezone = str(config.get("browser_timezone") or "").strip()
    outlet_tag = proxy or "vps-direct"
    driver = None
    vdisplay = None
    cf_passed = False
    try:
        driver, vdisplay = _open_browser_pass_cf(
            logger,
            context,
            proxy,
            engine=engine,
            persist_profile=persist_profile,
            browser_timezone=browser_timezone,
        )
        cf_passed = True

        # v1.9.0: 若持久化 Profile 仍保持 180 天登录态,直接跳过登录去签到
        reused_daily_id = _try_reuse_existing_session(driver, logger) if persist_profile else None
        if reused_daily_id is not None:
            daily_id = reused_daily_id
            via = "session_reused"
            recheck_url = USER_URL if "/user" in (getattr(driver, "current_url", "") or "") else HOME_URL
        else:
            daily_id, via = _login_and_verify(driver, username, password, logger)
            recheck_url = USER_URL if via == "user_page" else HOME_URL

        result = _genuine_sign(driver, daily_id, logger, recheck_url=recheck_url)
        cat = result.get("category", "signed_now")
        detail = result.get("detail", "")
        prefix = "今日已签到过了" if cat == "already_signed_today" else "签到成功"
        return RunResult(
            success=True,
            message=f"{prefix}: {detail}",
            data={
                "category": cat,
                "outlet": outlet_tag,
                "engine": "cdp" if getattr(driver, "is_cdp_mode", False) else "uc",
                "via": via,
                **result,
            },
        )
    except JmError as exc:
        if cf_passed:
            exc.diag.setdefault("cf_passed", True)
            if driver is not None and "screenshot" not in exc.diag:
                shot = _try_save_error_screenshot(driver, context, logger, prefix="sign_error")
                if shot:
                    exc.diag["screenshot"] = shot
        raise
    finally:
        _quit_browser(driver, vdisplay)


def _attempt_once(
    config: dict,
    context: Any,
    logger,
    *,
    burned_outlets: set[str] | None = None,
) -> RunResult:
    """单次尝试:按顺序尝试 proxy 列表中的干净出口;仅显式开启 fallback_direct 才回退直连。"""
    proxies = _parse_proxy_list(config.get("proxy"))
    fallback_direct = bool(config.get("fallback_direct", False))
    if proxies:
        outlets: list[str | None] = [*proxies, None] if fallback_direct else list(proxies)
    else:
        outlets = [None]

    burned = burned_outlets if burned_outlets is not None else set()
    active_outlets = [o for o in outlets if (o or "vps-direct") not in burned]
    if not active_outlets:
        raise JmCloudflareBlocked(
            f"全部出口({[o or 'vps-direct' for o in outlets]})均已触发防烧分熔断,停止重试以保护 IP 信任分",
            stage="outlet_circuit_breaker",
            all_burned=True,
        )

    last_exc: Exception | None = None
    for idx, outlet in enumerate(active_outlets):
        outlet_key = outlet or "vps-direct"
        tag = f"代理出口 {outlet}" if outlet else "本机 VPS IP 直连"
        if idx > 0:
            logger.warning(f"⚠️ 上一出口失败,切换到备用出口【{tag}】(不消耗 max_retries)...")
        else:
            logger.info(f"本次尝试出口:【{tag}】")
        try:
            return _attempt_via_outlet(config, context, logger, outlet)
        except JmLoginFailed:
            raise
        except (
            JmProxyError,
            JmCloudflareBlocked,
            JmLoginEndpointError,
            JmSignEndpointError,
            JmNetworkError,
            JmBrowserCrashed,
        ) as exc:
            last_exc = exc
            logger.error(f"出口【{tag}】失败({type(exc).__name__}): {exc}")
            # 防烧分熔断:某出口整轮 0 clearance 或遭遇 CF 终态封锁,记入熔断集避免后续重复狂点
            if isinstance(exc, JmCloudflareBlocked) and (
                exc.diag.get("zero_clearance") or exc.diag.get("terminal_blocked")
            ):
                burned.add(outlet_key)
                logger.warning(
                    f"出口【{tag}】触发防烧分熔断(zero_clearance={exc.diag.get('zero_clearance')}, "
                    f"terminal_blocked={exc.diag.get('terminal_blocked')}),本次运行不再重复冲击此出口。"
                )
            # 主出口已过 CF 盾后的进程/站内异常不盲目切出口消耗其它 IP 信任分
            if idx == 0 and len(active_outlets) > 1 and exc.diag.get("cf_passed") and not isinstance(exc, JmProxyError):
                logger.warning("主出口已通过 CF,本次异常非出口 IP 问题,跳过切换备用出口以保护 IP 信任分。")
                raise
    raise last_exc if last_exc else JmNetworkError("所有出口均失败且无明确异常")


# ============================================================
# 平台主入口
# ============================================================
def run(config: dict, context: Any) -> RunResult:
    logger = context.logger
    if context.run_id == 0 and context.instance_id == 0:
        return RunResult(success=True, message="dry-run OK")

    username = (config.get("username") or "").strip()
    password = (config.get("password") or "").strip()
    delay = int(config.get("random_delay_sec", 0) or 0)
    max_retries = int(config.get("max_retries", 3) or 3)
    retry_interval = int(config.get("retry_interval_sec", 300) or 300)
    engine = str(config.get("browser_engine") or "auto").strip().lower()

    if not username or not password:
        logger.error("username 或 password 字段为空")
        suggestion = "请进入实例配置填写 18comic.vip 用户名与密码。"
        return RunResult(
            success=False,
            message=f"[配置检查] 请填写 JM 用户名 + 密码(全真浏览器账密登录) —— {suggestion}",
            data={
                "stage": "config_check",
                "error_class": "MissingCredentialsError",
                "suggestion": suggestion,
            },
        )

    trigger_type = str(getattr(context, "trigger_type", "scheduled") or "scheduled")
    if trigger_type in ("manual", "test") and delay > 0:
        logger.info(f"trigger_type={trigger_type}(即时触发)→ 跳过 random_delay({delay}s)立即开始")
        delay = 0
    instance_timeout = int(getattr(context, "timeout_sec", 0) or 0)
    proxies = _parse_proxy_list(config.get("proxy"))
    fallback_direct = bool(config.get("fallback_direct", False))
    outlet_count = max(1, len(proxies) + (1 if (proxies and fallback_direct) else 0))
    single_outlet_budget = 180
    estimated_budget = single_outlet_budget * outlet_count + (max_retries - 1) * retry_interval
    safe_budget = max(0, instance_timeout - estimated_budget)
    if instance_timeout > 0 and delay > safe_budget:
        original = delay
        delay = safe_budget
        logger.warning(
            f"random_delay_sec={original} > 实例 timeout({instance_timeout}) - 预估业务耗时({estimated_budget}),"
            f"会被超时强杀。临时 cap 到 {delay}s。建议 timeout_sec ≥ {original + estimated_budget}。"
        )
    if delay > 0:
        sleep_sec = random.randint(0, delay)
        if sleep_sec > 0:
            logger.info(f"随机延迟 {sleep_sec} 秒后开始签到(配置上限 {delay}s)...")
            _chunked_sleep(sleep_sec)
        else:
            logger.info("随机延迟掷骰得 0,立即开始")
    else:
        logger.info("随机延迟禁用,立即开始")

    try:
        _ensure_dependencies(logger, need_chromedriver=(engine != "cdp"))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        logger.error(f"依赖安装失败(命令执行失败): {exc}")
        suggestion = "请确认执行节点为具备 root/sudo 权限的 Linux 主机，且系统软件源与 Google Chrome 下载源网络可达。"
        return RunResult(
            success=False,
            message=f"[依赖安装] 依赖安装失败(某条安装命令执行失败,详见日志): {exc} —— {suggestion}",
            data={"stage": "dependency_install", "error_class": type(exc).__name__, "suggestion": suggestion},
        )
    except RuntimeError as exc:
        logger.error(f"依赖安装失败: {exc}")
        suggestion = "请确认实例已绑定到远程 Linux 宿主机节点（不可在主面板轻量 Docker 容器中直接运行）。"
        return RunResult(
            success=False,
            message=f"[依赖安装] 依赖安装失败: {exc} —— {suggestion}",
            data={"stage": "dependency_install", "error_class": "RuntimeError", "suggestion": suggestion},
        )
    burned_outlets: set[str] = set()
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        logger.info(f"========= 第 {attempt}/{max_retries} 次尝试(真浏览器 engine={engine}:过 CF → 登录 → 签到)=========")
        try:
            return _attempt_once(config, context, logger, burned_outlets=burned_outlets)
        except JmLoginFailed as exc:
            if exc.diag.get("explicit_cred_error"):
                logger.error(f"登录失败(明确账密错误),无重试: {exc}")
                return RunResult(success=False, message=str(exc), data={"category": "login_failed", **exc.to_data()})
            last_exc = exc
            logger.error(f"第 {attempt} 次登录未生效(非明确账密错): {exc}")
        except (JmCloudflareBlocked, JmLoginEndpointError, JmSignEndpointError,
                JmNetworkError, JmUserPageUnavailable, JmProxyError, JmBrowserCrashed) as exc:
            last_exc = exc
            logger.error(f"第 {attempt} 次失败({type(exc).__name__}): {exc}")
            if isinstance(exc, JmCloudflareBlocked) and exc.diag.get("all_burned"):
                logger.warning("所有出口已触发防烧分熔断,提前结束不再继续重试。")
                break
        except Exception as exc:
            last_exc = exc
            logger.exception(f"第 {attempt} 次未知异常 ({type(exc).__name__})")

        # 检查是否所有出口均已被熔断,若已全部熔断则无需再等 retry_interval
        if proxies:
            planned = [*(proxies), *(["vps-direct"] if fallback_direct else [])]
        else:
            planned = ["vps-direct"]
        if all(o in burned_outlets for o in planned):
            logger.warning("全部配置出口已触发防烧分熔断,跳过剩余重试等待以保护 IP 信任分。")
            break

        if attempt < max_retries:
            logger.info(f"将在 {retry_interval} 秒后整体重试...")
            _chunked_sleep(retry_interval)

    last_diag: dict[str, Any] = {}
    if isinstance(last_exc, JmError):
        last_diag = last_exc.to_data()
    elif last_exc is not None:
        last_diag = {"error_class": type(last_exc).__name__}
    suggestion = last_diag.get("suggestion") or "请查看运行详情中的错误日志(stderr)与现场截图定位具体原因。"
    stage_code = last_diag.get("stage") or "sign_in"
    return RunResult(
        success=False,
        message=f"[{stage_code}] 已达到最大重试次数 {max_retries},最后错误: {last_exc} —— {suggestion}",
        data={
            "category": "exhausted_retries",
            "stage": stage_code,
            "suggestion": suggestion,
            "max_retries": max_retries,
            "retry_interval_sec": retry_interval,
            "burned_outlets": sorted(burned_outlets),
            "last_error_repr": repr(last_exc) if last_exc else None,
            **last_diag,
        },
    )


# ============================================================
# 本地 CLI 调试入口
# ============================================================
if __name__ == "__main__":
    import logging
    from types import SimpleNamespace

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    fake_ctx = SimpleNamespace(
        logger=logging.getLogger("jmcomic-local"),
        timeout_sec=4500, run_id=999, instance_id=999,
        instance_name="local-test", script_slug="jmcomic",
        script_dir=os.path.dirname(os.path.abspath(__file__)),
        data_dir=os.environ.get("JM_DATA_DIR", ""),
        trigger_type="manual", attempt=1, notify=lambda *a, **k: None,
    )
    cfg = {
        "username": os.environ.get("JM_USERNAME", ""),
        "password": os.environ.get("JM_PASSWORD", ""),
        "proxy": os.environ.get("JM_PROXY", ""),
        "browser_engine": os.environ.get("JM_ENGINE", "auto"),
        "persist_profile": os.environ.get("JM_PERSIST_PROFILE", "true").lower() != "false",
        "fallback_direct": os.environ.get("JM_FALLBACK_DIRECT", "false").lower() == "true",
        "browser_timezone": os.environ.get("JM_TIMEZONE", ""),
        "random_delay_sec": int(os.environ.get("JM_DELAY", "0") or 0),
        "max_retries": int(os.environ.get("JM_MAX_RETRIES", "3") or 3),
        "retry_interval_sec": int(os.environ.get("JM_RETRY_INTERVAL", "300") or 300),
    }
    result = run(cfg, fake_ctx)
    print("\n========= RESULT =========")
    print(f"success={result.success}")
    print(f"message={result.message}")
    print(f"data={result.data}")
    sys.exit(0 if result.success else 1)

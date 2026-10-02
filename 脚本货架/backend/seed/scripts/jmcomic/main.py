r"""JMComic(18comic.vip)每日签到 — v1.7.4 全程真浏览器(账密登录 + 真实点击签到,CF 点击时序修复)。

================================================================
为什么是 v1.6.x(2026-06-17/18 多轮真机验证后的最终方向)
================================================================
6-17 起 Cloudflare 把这站的防护等级调高:**只有"真实浏览器上下文"里的请求才认 cf_clearance**。
逐一排除(全部真机验证):
- 纯 requests(v1.1)、浏览器内 fetch(v1.2/1.3)、curl_cffi 模拟 Chrome(v1.4/1.5)—— 全部 403。
- 换出口 IP(韩国代理)curl_cffi 仍 403 → 区分变量不是 IP,是"真实浏览器 vs 程序请求"。
- 用户手动用真浏览器(走本 VPS 出口 IP)人工登录签到 → 成功。

结论:别再把 cf_clearance 拿出来给独立客户端/脚本 fetch 重放了。**让登录和签到都在真浏览器里、以真实点击触发页面自己的 $.post 完成**,这才和"真人能成功"对齐。

实现要点:
- SeleniumBase UC(uc=True)+ Xvfb 虚拟屏(无头服务器靠它;过 CF 的 uc_gui_click_captcha 一直在 Xvfb 上跑,有效)。
- 登录:导航首页过 CF → 显示 #login-modal → 填 #login_username_/#login_password → **uc_click('.login_submit')**
  真实点击 → 触发页面原生 `$.post('/login')`(genuine 上下文,CF 放行)。
- 签到:导航 /user/(已登录) → 显示 #bouns-popup → **uc_click('.login-bouns')** 真实点击 →
  触发页面原生 `$.post('/ajax/user_daily_sign')`。
- 结果判定:读页面 DOM(不发任何额外请求)。.login-bouns 被禁用 / 文字含"已簽到" = 已签;
  /user/ 含 data-dailyid = 已登录。
- **关键**:全程不用 requests / 不用 execute_async_script fetch / 不用 curl —— 这些都会被 CF 当程序请求拦。
  点击用 uc_click(CDP 断开重连,模拟真人);读取用 driver.page_source(读已加载的 DOM,非请求)。

DOM 选择器(抓包还原 jm2.har / jm.har):
- 登录模态框 #login-modal;用户名 #login_username_;密码 #login_password;记住180天 #login_remember;
  提交按钮 .login_submit(点它 → 页面 serialize 表单 + '&submit_login=1' → $.post('/login'))
- 签到弹窗 #bouns-popup;签到按钮 .login-bouns("立即簽到");已签 → 按钮禁用 + 文字"已簽到"
- /login 会 301 跳首页(https://18comic.vip),登录表单在首页 DOM

历史:v1.0/1.1 selenium+requests | v1.2/1.3 浏览器内 fetch | v1.4/1.5 curl_cffi(+代理)| v1.6 全真浏览器
v1.6.1:首页大 HTML/广告浮层适配。等登录按钮真正出现,失败重导航一次;点击前隐藏广告/浮层但保留目标 modal;失败输出 DOM 诊断。
v1.6.2:① CF 拦截页检测扩到 "Attention Required"/被封锁/1020(原来只认 "Just a moment",会把被封页误当过盾);
       ② 出口回退——配了 proxy 先走 proxy,被 CF 拦/页面加载不出/网络错则自动回退本机 VPS IP 直连(真人验证过能成功的环境),不消耗 max_retries;
       ③ 重导航补一次 Turnstile 点击 + 过 CF 阶段输出 title/page_len 诊断。
v1.6.3:修 v1.6.2 误判——CF 的 challenge-platform 脚本会注入所有经其代理的页面(含 537KB 真首页),旧判定把真首页也当挑战页 → 本机过了 CF 却被判失败。
       改用 title 强特征 + 页面体积守卫(真首页 >100KB 不再误判),全部判定点传入 title;过 CF 点击间隔 6→9 秒(给 Turnstile 更充裕评估时间)。
v1.6.4:修过渡态竞态——点击 Turnstile 拿到 cf_clearance 后,页面可能还停在 "Just a moment" 过渡页(JS 正跳转真首页),旧逻辑立即判定会误抓这一瞬判失败。
       拿到 clearance 后轮询等页面跳转到真首页(最多 ~24s);Attention Required/封锁是终态不会跳转,立即判失败回退本机(新增 _is_cf_blocked_page 区分)。
v1.6.5:真机发现点击 captcha 后页面持续卡 "Just a moment" 不跳转(CDP 重连打断 CF 自动跳转),被动等无效。
       借鉴 6-16 的 v1.1.0(拿到 cf_clearance 就够):拿到 clearance 后主动带 cookie 重新导航首页(uc_open_with_reconnect)最多 3 次,让 CF 放行真首页;封锁页(终态)不 reload 直接回退。
v1.6.6:真机 run 121 本机已跑通过 CF→546KB 真首页→找到登录框→填表 OK,只差点击登录按钮失败(.login_submit 在 modal 里不可见,uc_click/普通 click 都要求可见)。
       _genuine_click 加第三层 JS click 兜底(execute_script arguments[0].click()):绕过可见性直接触发 click handler → 页面原生 $.post(登录/签到非过 CF,请求仍由真浏览器发出,无需真人鼠标)。
v1.7.0:真机确诊「登录成功但 /user/ 页面 JM 服务端 500」——2026-07-06 起 /user/ 持续 5xx(空响应),旧逻辑把它误判为账密错、无重试(run 178/179/180)。
       (HAR 证实:首页 / 的 DOM 同样含 data-dailyid + #bouns-popup + .login-bouns;且 /user/ 5xx 早在 2026-05-23 HAR 即间歇出现,是本站老毛病。)
       新增「/user/ 5xx 首页保底」:_looks_like_error_page 识别 5xx 错误页 → 抛 JmUserPageUnavailable(不判账密错) →
       _attempt_via_outlet 保底改用首页(_get_daily_id_from_home + _genuine_sign(recheck_url=HOME_URL))完成签到。/user/ 恢复即自动走回正常路径。
v1.7.1:依赖自举跨 VPS 根治——装到全新节点报 `E: Unable to locate package xvfb`(apt exit 100)。真因:全新机软件源索引为空,
       旧逻辑不先 `apt-get update` 就 `apt-get install`,apt 定位不到包。改造 _ensure_dependencies:
       ① 装任何系统包前先刷新软件源索引(带重试);② 非 root 自动加 sudo;③ 多发行版适配(apt/dnf/yum/zypper/pacman/apk)
       + 各自包名映射 + 按发行版装 Chrome(.deb/.rpm);④ 非致命步骤 best-effort,Xvfb/Chrome 失败给可操作报错。
v1.7.2:修 CF 通过状态误判——浏览器 cookie 存储中出现 cf_clearance 不等于当前挑战已被接受;截图仍显示
       "Verify you are human" 时旧逻辑却记录“已拿 clearance”并连续重导航。改为页面状态是唯一通过判据:
       只要仍是挑战页就继续点击 Turnstile;cookie 仅作诊断。每次点击后最多主动重导航一次,若仍是挑战页则回到点击流程,
       不再把 cookie 存在误报为通过。
v1.7.3:修 v1.7.2 引入的时序回归——真机 run #10 连续 5 次点击 Turnstile 无一被接受(v1.6.6/run 122 能过)。
       比对发现业务侧(登录/填表/签到/复检)的等待一字未改,**唯一**被改动的时序就在点击 CF 之后那一段:
       ① v1.6.6 是 `uc_gui_click_captcha()` → `time.sleep(9)` 全程静默、窗口内仅 1 次 get_cookies;
          v1.7.2 换成 t=0 立刻读 + 每 1 秒读 html+title+cookies(同一窗口约 36 次 CDP 往返、静默 0 秒)。
          UC 模式每次读属性都重新附着 CDP(Runtime.enable),正是 CF challenge-platform 的识别特征 ——
          v1.6.5 早已记录「CDP 重连打断 CF 自动跳转」,v1.7.2 等于把这条教训反着做。
          → 恢复"先完全静默(默认 9s,期间绝不碰 driver),再低频轮询(3s 一次)"。
       ② v1.7.2 把重新导航塞进点击循环(每次点击后 reload 一次)。uc_open_with_reconnect 是全新导航 →
          服务端发全新挑战,当次点击的进度全部作废,5 次点击互相清零(reloads=5),且触发条件只看 cookie
          存在、不看是否新发,第 1 次的旧值会连累后面 4 次。
          → 改成外层换挑战 / 内层在**同一个**挑战上连续点击;reload 只在轮次之间做,预算 2 次。
       ③ `passed` 只判 `not challenge`,导航途中的空壳页(无 CF marker、title 空)会被当场判"CF 通过"、
          一秒都不等,后续必然找不到 .login_submit。→ 新增 transitional(<5KB 且非封锁页)不算通过。
       ④ 依赖:`page_source` 加异常保护(UC 断连瞬间读它旧版会把整轮判成"浏览器过 CF 异常");
          tkinter 探测由 PATH 的 python3 改为 sys.executable(venv 节点会探错解释器,导致真正跑脚本的
          解释器缺 tkinter → pyautogui import 失败 → 一次都点不动);提前用 --break-system-packages
          预装 pyautogui(SeleniumBase 按需装的那条 pip 不带该参数,PEP 668 节点上会失败)。
v1.7.4:修 v1.7.3 的过度纠正——真机 run 12 日志显示 9 次点击里 7 次都拿到**新发**的
       cf_clearance,却因 v1.7.3「点击之间一律不导航」而一张都没用,全部白点。
       clearance 是 CF 挑战通过后才下发的凭证:到手即说明服务端已认,页面还卡
       "Just a moment" 只是最后一跳的 JS 被 UC 的 CDP 重连打断(v1.6.5 已记录)。
       改为按**凭证是否新发**分流:新发 → 立刻带它导航首页补这一跳(v1.1.0/v1.6.5/
       v1.6.6 制胜动作,run 122 靠它成功);陈旧/无 → 再点一次。每个 clearance 值只
       敲门一次(用过即记入 used),既恢复制胜路径,又不会重演 v1.7.2 的 reloads=5 空转。
"""
from __future__ import annotations

import importlib.util
import os
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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

# 真业务页(首页 / /user/)实测 >100KB;CF 挑战/拦截页 <30KB;导航途中的空壳只有几百字节。
# 这个下限只用来把"正在跳转的空壳"挡在"CF 已通过"之外,故取得比挑战页阈值更低,不会误伤。
_CF_MIN_REAL_PAGE_LEN = 5000


# ============================================================
# 业务异常
# ============================================================
class JmError(Exception):
    def __init__(self, message: str, **diag: Any) -> None:
        super().__init__(message)
        self.diag = diag

    def to_data(self) -> dict[str, Any]:
        return {"error_class": self.__class__.__name__, **self.diag}


class JmAlreadySignedToday(JmError):
    """已签到。平台语义 = success。"""


class JmCloudflareBlocked(JmError):
    """被 CF 拦(导航出现 Just a moment 挑战页 / 拿不到 cf_clearance)。"""


class JmLoginFailed(JmError):
    """账号/密码错误(登录后仍非登录态且判定为凭证问题)。无重试价值。"""


class JmUserPageUnavailable(JmError):
    """/user/ 页面 JM 服务端 5xx 不可用(空/错误页,与登录态/账密无关)。
    触发保底:改用首页(/)完成签到(首页 DOM 同样含 data-dailyid + #bouns-popup + .login-bouns)。
    /user/ 间歇 5xx 是本站老毛病(2026-05-23 HAR 即见 503),不可判为账密错、不该放弃。"""


class JmLoginEndpointError(JmError):
    """登录流程异常(模态框未出现 / 点击失败 / 登录后仍未登录态)。可重试。"""


class JmSignEndpointError(JmError):
    """签到流程异常(弹窗/按钮未出现 / 点击后未检测到已签)。可重试。"""


class JmNetworkError(JmError):
    """浏览器导航/交互的底层异常。"""


# ============================================================
# 依赖自动安装(seleniumbase + xvfbwrapper + 系统库 + Chrome)
#
# 设计目标(2026-07-12 v1.7.1):让本脚本能在**任意全新 Linux VPS**上自举依赖。
# 全新机 / 精简镜像的软件源索引(/var/lib/apt/lists)常为空,若不先刷新就 install,
# 会报 `E: Unable to locate package`(apt exit 100)—— 这正是"装到新节点就失败"的头号坑。
# 因此本模块:① 装任何系统包前先刷新软件源索引(带重试);② 非 root 自动加 sudo;
# ③ 多发行版包管理器适配(apt/dnf/yum/zypper/pacman/apk)+ 各自包名映射;
# ④ 非致命步骤 best-effort,致命步骤(Xvfb/Chrome)失败时给出可操作的明确报错。
# ============================================================

# 受支持的系统包管理器,按此顺序探测(先命中先用)
_PKG_MANAGERS = ("apt-get", "dnf", "yum", "zypper", "pacman", "apk")

# 逻辑依赖 → 各包管理器下的具体包名。缺某管理器的键 = 该系统无需/靠依赖解析自动带。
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
    # Chrome 运行库:仅 Debian/Ubuntu 显式列(其余发行版靠 Chrome 包自身依赖解析)
    "chrome_libs": {
        "apt-get": [
            "libnspr4", "libnss3", "libgbm1", "libasound2",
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
    """系统包命令的提权前缀:
    - root(euid==0)→ [](直接执行)
    - 非 root 但有 sudo → ['sudo', '-n'](非交互免密;要密码会立即失败而非挂起)
    - 非 root 且无 sudo → None(无法安装系统包,上层据此明确报错)
    """
    if getattr(os, "geteuid", lambda: 1)() == 0:
        return []
    if _which("sudo"):
        return ["sudo", "-n"]
    return None


def _apt_env_prefix() -> list[str]:
    """apt 非交互前缀:用 `env VAR=..` 形式,确保经 sudo 也不丢环境变量。"""
    return ["env", "DEBIAN_FRONTEND=noninteractive"]


def _pkg_update_cmd(mgr: str, priv: list[str]) -> list[str]:
    """刷新软件源索引的命令(全新机首装必需,规避 'Unable to locate package')。"""
    return {
        "apt-get": priv + _apt_env_prefix() + ["apt-get", "update", "-y"],
        "dnf": priv + ["dnf", "-y", "makecache"],
        "yum": priv + ["yum", "-y", "makecache"],
        "zypper": priv + ["zypper", "--non-interactive", "refresh"],
        "pacman": priv + ["pacman", "-Sy", "--noconfirm"],
        "apk": priv + ["apk", "update"],
    }[mgr]


def _pkg_install_cmd(mgr: str, priv: list[str], pkgs: list[str]) -> list[str]:
    """安装若干系统包的命令(各发行版语法)。"""
    return {
        "apt-get": priv + _apt_env_prefix() + ["apt-get", "install", "-y", *pkgs],
        "dnf": priv + ["dnf", "install", "-y", *pkgs],
        "yum": priv + ["yum", "install", "-y", *pkgs],
        "zypper": priv + ["zypper", "--non-interactive", "install", *pkgs],
        "pacman": priv + ["pacman", "-S", "--noconfirm", "--needed", *pkgs],
        "apk": priv + ["apk", "add", *pkgs],
    }[mgr]


def _dep_run(cmd: list[str], logger, *, check: bool = False, timeout: int = 900):
    """跑一条系统命令:统一超时 + 失败时打印尾部日志。check=True 时失败 raise。"""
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
    """刷新软件源索引(带 3 次重试,应对全新机网络抖动)。返回是否成功。"""
    for attempt in range(3):
        proc = _dep_run(_pkg_update_cmd(mgr, priv), logger, timeout=300)
        if proc is not None and proc.returncode == 0:
            return True
        logger.warning(f"软件源刷新第 {attempt + 1}/3 次未成功,3 秒后重试...")
        time.sleep(3)
    return False


def _apt_enable_universe(priv: list[str], logger) -> bool:
    """Ubuntu 上 xvfb 属 universe 组件;精简镜像可能未启用 → 尝试启用(best-effort)。"""
    tool = "add-apt-repository" if _which("add-apt-repository") else (
        "apt-add-repository" if _which("apt-add-repository") else None)
    if tool is None:
        return False
    logger.info("尝试启用 Ubuntu universe 组件后重装...")
    _dep_run(priv + [tool, "-y", "universe"], logger, timeout=120)
    return True


def _install_chrome(mgr: str, priv: list[str], logger) -> None:
    """按发行版安装 Google Chrome Stable。装不上给可操作报错。"""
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
            # 老 apt 不支持直接装本地 deb → dpkg + apt-get -f install 补依赖兜底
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
    """在 Linux 无头节点上装齐 Xvfb + tkinter + Chrome 运行库 + Google Chrome。

    关键:装任何系统包前先刷新软件源索引,规避全新 VPS 的
    `E: Unable to locate package`(本脚本 2026-07-12 装到新节点失败的真因)。
    """
    need_xvfb = not _which("Xvfb")
    # ⚠️ 必须用 sys.executable 探测,不能用 PATH 上的 python3(v1.7.3 修):
    # pip 装包装进的是 sys.executable 的环境,pyautogui 也是在这个解释器里 import tkinter。
    # 节点用 venv 跑 agent 时两者可能不是同一个解释器 —— 探到系统 python3 有 tkinter 就跳过安装,
    # 而真正跑脚本的解释器仍缺 tkinter,结果 pyautogui import 失败 → Turnstile 一次都点不动。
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

    # 1) Chrome 运行库(best-effort:个别库缺失不致命,装 Chrome 本体时会再补齐依赖)
    chrome_libs = _SYS_PKG_MAP["chrome_libs"].get(mgr, [])
    if chrome_libs and (need_xvfb or not has_chrome):
        logger.info("安装 Chrome 运行库(best-effort)...")
        _dep_run(_pkg_install_cmd(mgr, priv, chrome_libs), logger, timeout=600)

    # 2) Xvfb + tkinter —— 无头点击签到必需,装不上必须明确报错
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

    # 3) Google Chrome 本体
    if not has_chrome:
        _install_chrome(mgr, priv, logger)


def _ensure_dependencies(logger) -> None:
    # Python 依赖(pip)—— 与发行版/出口无关
    required_packages = {"seleniumbase": "seleniumbase", "xvfbwrapper": "xvfbwrapper"}
    missing = [pkg for mod, pkg in required_packages.items() if importlib.util.find_spec(mod) is None]
    if missing:
        logger.info(f"检测到缺失 Python 依赖: {missing},正在自动安装...")
        subprocess.check_call([
            sys.executable, "-m", "pip", "install",
            "--break-system-packages", "--ignore-installed", "--quiet", *missing
        ])
        logger.info("Python 依赖安装完成")

    # pyautogui —— uc_gui_click_captcha() 真实点击 Turnstile 的底层依赖(v1.7.3 提前装)。
    # SeleniumBase 会在首次点击时按需 pip 安装它,但那条 pip **不带** --break-system-packages,
    # 在 Debian 12+/Ubuntu 24.04 这类 PEP 668「externally-managed-environment」节点上会直接失败,
    # 表现就是「每次点击都抛异常 → 一次都点不动 CF」。这里用兼容参数提前装好。
    # best-effort:装不上不致命(SeleniumBase 仍会自己再试一次),但要留下明确日志。
    if importlib.util.find_spec("pyautogui") is None:
        logger.info("预装 pyautogui(uc_gui_click_captcha 真实点击 Turnstile 的底层依赖)...")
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

    # 系统依赖(仅 Linux 无头节点需要)
    if sys.platform.startswith("linux"):
        _ensure_linux_system_deps(logger)

    # ChromeDriver(seleniumbase 自带下载,发行版无关)
    try:
        import seleniumbase
        sb_drivers_dir = Path(seleniumbase.__file__).parent / "drivers"
        has_driver = (sb_drivers_dir / "chromedriver").exists() or (sb_drivers_dir / "uc_driver").exists()
    except Exception:
        has_driver = False
    if not has_driver:
        logger.info("ChromeDriver 未找到,通过 seleniumbase 自动下载...")
        subprocess.check_call(["seleniumbase", "install", "chromedriver"])
        logger.info("ChromeDriver 安装完成")


# ============================================================
# 浏览器:Xvfb + UC,过 CF,保持存活
# ============================================================
@dataclass(frozen=True)
class _CFPageState:
    """一次 CF 页面快照。

    ``cf_clearance`` 只说明浏览器 cookie jar 里存在同名 cookie,不说明服务端已经
    接受它。是否通过必须以页面已离开挑战页为准。
    """

    html: str
    title: str
    clearance: str | None

    @property
    def challenge(self) -> bool:
        return _is_cf_challenge_page(self.html, self.title)

    @property
    def blocked(self) -> bool:
        return _is_cf_blocked_page(self.html, self.title)

    @property
    def transitional(self) -> bool:
        """既没有挑战特征、又小得不像业务页 = 正在跳转的空壳,尚不能判定(v1.7.3)。

        UC 导航/点击后有一瞬 ``page_source`` 是空文档或半截 HTML:没有 CF marker、
        title 也为空,于是 ``not challenge`` 成立 —— 旧逻辑会当场宣布"CF 通过"并
        立刻返回,一秒都不等,后续登录必然找不到 .login_submit。
        真首页/真 /user/ 都 >100KB,这里给一个宽松下限,只把明显的空壳挡住。
        """
        return len(self.html or "") < _CF_MIN_REAL_PAGE_LEN and not self.blocked

    @property
    def passed(self) -> bool:
        return not self.challenge and not self.transitional


def _get_cf_clearance(driver) -> str | None:
    """返回当前页面域下非空的 cf_clearance;读取失败视为不存在。"""
    try:
        for cookie in driver.get_cookies():
            if cookie.get("name") == "cf_clearance" and cookie.get("value"):
                return str(cookie["value"])
    except Exception:
        pass
    return None


def _read_cf_page_state(driver) -> _CFPageState:
    try:
        html = driver.page_source or ""
    except Exception:
        # UC 在断开/重连 CDP 的瞬间读 page_source 会抛异常。这不是失败,只是"此刻读不到":
        # 交给 transitional 判定继续等下一次(旧版这里没保护,一次抖动就整轮判「浏览器过 CF 异常」)。
        html = ""
    try:
        title = driver.title or ""
    except Exception:
        title = "?"
    return _CFPageState(
        html=html,
        title=title,
        clearance=_get_cf_clearance(driver),
    )


def _wait_for_cf_page_state(
    driver,
    wait_sec: int,
    *,
    quiet_sec: int = 9,
    poll_interval: int = 3,
) -> _CFPageState:
    """先**完全静默**等 quiet_sec,再低频轮询页面状态,直到离开挑战页/终态封锁/超时。

    ⚠️ 时序契约(v1.7.3,真机回归 run #10 后确立,别再改回去):
    UC 模式下每一次 ``page_source`` / ``title`` / ``get_cookies`` 都会重新附着 CDP
    (Runtime.enable),而 CF 的 challenge-platform 正是拿这个特征识别自动化 ——
    v1.6.5 已明确记录「CDP 重连打断 CF 自动跳转」。
    v1.7.2 把 v1.6.6 里"点击后 9 秒静默"换成"每 1 秒读 html+title+cookies"
    (同一等待窗口约 36 次 CDP 往返、静默时间 0),Turnstile 从此一次都没过通。
    所以:点击后先安静把时间让给 CF 自己跳转,静默期内**绝不碰 driver**;
    之后也只低频轮询(默认 3 秒一次),不再每秒探页面。
    """
    quiet = max(0, min(int(quiet_sec), int(wait_sec)))
    if quiet:
        time.sleep(quiet)  # 静默窗口:不做任何 driver 调用,避免打断 CF 自动跳转
    state = _read_cf_page_state(driver)
    remaining = max(0, int(wait_sec) - quiet)
    step = max(1, int(poll_interval))
    while remaining > 0 and not (state.passed or state.blocked):
        nap = min(step, remaining)
        time.sleep(nap)
        remaining -= nap
        state = _read_cf_page_state(driver)
    return state


def _solve_cf_challenge(
    driver,
    logger,
    *,
    max_click_attempts: int = 4,
    max_clearance_navigations: int = 3,
    post_click_wait_sec: int = 12,
    post_reload_wait_sec: int = 8,
) -> _CFPageState:
    """点击 Turnstile / 带 clearance 导航,直到**页面**离开挑战页。

    三条契约,少一条真机就过不了(每条都是一次真机事故换来的):

    契约一(v1.7.2):**cookie 存在永远不直接返回成功。** CF 可能留下旧值、发出尚未被当前
    请求接受的值,或在 UC 重连后再次要求交互;页面状态才是唯一事实源。

    契约二(v1.7.3):**点击后必须静默等待**(见 _wait_for_cf_page_state)。期间零 driver
    调用,否则 CDP 反复附着会让 Turnstile 判定失败。

    契约三(v1.7.4,真机 run 12 教训):**拿到"新发"的 cf_clearance 时,立刻带着它导航首页,
    不要再点。** clearance 是 CF 在挑战**通过后**才下发的凭证 —— 到手即说明服务端已认;
    页面还卡在 "Just a moment" 只是因为最后那一跳由挑战页自己的 JS 完成,而 UC 反检测的
    CDP 断开重连恰好打断了它(v1.6.5 已记录)。此时 cookie jar 是好的、页面是坏的,正解是
    自己走这一跳(v1.1.0/v1.6.5/v1.6.6 的制胜动作,run 122 靠它成功)。
    v1.7.3 为了纠正 v1.7.2 的"cookie 存在就 reload"而**禁掉了点击之间的一切导航**,
    结果 run 12 连拿 7 张新凭证却一张都没用,9 次点击全废(见 08:02-08:04 日志)。
    所以按**凭证是否新发**分流,而不是一刀切:
      · 新发 clearance + 仍在挑战页 → 带它导航首页(每个值只用一次,用过即入 used)
      · 无 clearance / 与上次同值(陈旧)→ 这次点击没被接受 → 再点一次
      · 页面已离开挑战页 → 通过
    "每个值只用一次"是防 v1.7.2 空转的关键:一个值没能把我们送进门,就不再拿它试第二次。

    预算(别随手放大,Turnstile 点击次数会消耗出口 IP 信任分):最坏 4 次点击 × 12s +
    3 次导航 × 8s ≈ 72s,加首页 15s 初始评估 ≈ 87s。
    """

    def _renavigate(reason: str) -> _CFPageState:
        """带当前 cookie 主动导航首页;终态封锁页直接抛,其余返回导航后的页面状态。"""
        logger.info(reason)
        try:
            driver.uc_open_with_reconnect(HOME_URL, reconnect_time=4)
            st = _wait_for_cf_page_state(driver, post_reload_wait_sec)
        except Exception as exc:
            logger.warning(f"重新导航异常(回到点击流程): {type(exc).__name__}: {exc}")
            st = _read_cf_page_state(driver)
        if st.blocked:
            raise JmCloudflareBlocked(
                f"重新导航后进入 CF 终态封锁页(title={st.title!r} page_len={len(st.html)})",
                stage="open_pass_cf",
            )
        return st

    state = _read_cf_page_state(driver)
    if state.blocked:
        raise JmCloudflareBlocked(
            f"进入 CF 终态封锁页(title={state.title!r} page_len={len(state.html)})",
            stage="open_pass_cf",
        )
    if state.passed:
        return state

    clicks = 0
    navs = 0
    used: set[str] = set()  # 已经"拿去敲过门"的 clearance 值,不再重复使用

    # 每步二选一:有未用过的新凭证就去敲门,否则点一次。步数上限纯属防御。
    for _ in range(max_click_attempts + max_clearance_navigations + 2):
        # ① 手上有未用过的 clearance → 立刻带它进首页(契约三)
        if (
            state.clearance
            and state.clearance not in used
            and navs < max_clearance_navigations
        ):
            used.add(state.clearance)
            navs += 1
            state = _renavigate(
                f"拿到未使用过的 cf_clearance(第 {navs}/{max_clearance_navigations} 次),"
                f"页面仍={state.title!r} len={len(state.html)} → 挑战已通过,"
                "带着它主动导航首页补上被 CDP 重连打断的最后一跳..."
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
            logger.warning(
                f"第 {clicks} 次 Turnstile 点击调用异常(继续观察页面): "
                f"{type(exc).__name__}: {exc}"
            )

        # 点击后静默等待,期间不碰 driver(契约二)
        state = _wait_for_cf_page_state(driver, post_click_wait_sec)
        if state.blocked:
            raise JmCloudflareBlocked(
                f"点击后进入 CF 终态封锁页(title={state.title!r} page_len={len(state.html)})",
                stage="open_pass_cf",
            )
        if state.passed:
            logger.info(f"✓ 第 {clicks} 次点击后页面已直接离开 CF 挑战页")
            return state
        if state.clearance and state.clearance not in used:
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

    raise JmCloudflareBlocked(
        f"共 {clicks} 次点击 + {navs} 次带 clearance 导航后仍停在 CF 挑战页"
        f"(title={state.title!r} page_len={len(state.html)} "
        f"cf_clearance_cookie={'有但均未获放行' if state.clearance else '始终未下发'})",
        stage="open_pass_cf",
    )

def _log_click_capability(logger) -> None:
    """开浏览器前自检"能不能真的点下去",把不可点的原因写进日志(v1.7.3)。

    uc_gui_click_captcha() 是靠 pyautogui 在 Xvfb 上做真实鼠标点击的。若 pyautogui 不可用
    (PEP 668 节点装不上 / 缺 tkinter / 没有 DISPLAY),点击会次次抛异常,日志表现是
    "点了 N 次但一次都没过" —— 与"IP 被 CF 循环挑战"长得一模一样,极易误判。
    这里提前把二者区分开:自检失败就是环境问题,与出口 IP 无关。

    ⚠️ 本函数被 _open_browser_pass_cf 调用。2026-08-19 曾因批量替换 _solve_cf_challenge
    时区间取到 _open_browser_pass_cf 为止,把夹在中间的本函数一起删掉 → 真机 NameError。
    py_compile 查不出这类错(NameError 是运行时的),已加 AST 测试兜底。
    """
    display = os.environ.get("DISPLAY") or "(未设置)"
    try:
        import pyautogui  # noqa: PLC0415
        logger.info(
            f"点击能力自检 OK:DISPLAY={display},pyautogui 可用(可真实点击 Turnstile)"
        )
    except Exception as exc:
        logger.error(
            f"点击能力自检失败:DISPLAY={display},pyautogui 不可用"
            f"({type(exc).__name__}: {exc})。uc_gui_click_captcha 靠它在 Xvfb 上做真实鼠标点击,"
            "此时每次点击都会失败 —— 这是**环境问题,与出口 IP 无关**,"
            "别误判成「IP 被 CF 循环挑战」。请确认 python3-tk / python3-xlib 已装(本脚本会自动装)。"
        )


def _open_browser_pass_cf(logger, context, proxy: str | None = None):
    """打开 Xvfb + Chrome UC,导航首页过 CF Turnstile,返回 (driver, vdisplay)。失败 raise。"""
    from xvfbwrapper import Xvfb
    from seleniumbase import Driver

    logger.info("启动 Xvfb 虚拟显示器(无头服务器靠它给 UC 一个真实屏幕)...")
    vdisplay = Xvfb(width=1280, height=800)
    vdisplay.start()
    os.environ["DISPLAY"] = f":{vdisplay.new_display}"
    _log_click_capability(logger)

    driver_kwargs: dict[str, Any] = {"uc": True, "headless": False}
    if proxy:
        driver_kwargs["proxy"] = proxy
        logger.info(f"启动 Chrome UC(走代理 {proxy})...")
    else:
        logger.info("启动 Chrome UC...")
    driver = Driver(**driver_kwargs)
    try:
        logger.info(f"导航首页过 CF: {HOME_URL}")
        driver.uc_open_with_reconnect(HOME_URL, reconnect_time=4)

        logger.info("等待 CF 后台完成初始评估(15 秒)...")
        time.sleep(15)
        state = _solve_cf_challenge(driver, logger)
        logger.info(
            f"✓ CF 通过(页面已离开挑战页,cf_clearance cookie="
            f"{'存在' if state.clearance else '不存在'} title={state.title!r} "
            f"page_len={len(state.html)}),浏览器保持存活"
        )
        try:
            logger.info(f"UA: {driver.execute_script('return navigator.userAgent')[:60]}...")
        except Exception:
            pass
        return driver, vdisplay
    except Exception as exc:
        _try_save_error_screenshot(driver, context, logger)
        _quit_browser(driver, vdisplay)
        if isinstance(exc, JmCloudflareBlocked):
            raise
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


def _try_save_error_screenshot(driver, context, logger) -> None:
    try:
        data_dir = getattr(context, "data_dir", "") or ""
        if data_dir and driver is not None:
            ts = int(time.time())
            path = Path(data_dir) / f"cf_error_{ts}.png"
            driver.save_screenshot(str(path))
            logger.info(f"失败截图已存: {path}")
    except Exception as exc:
        logger.warning(f"保存失败截图未能完成: {exc}")


def _is_cf_challenge_page(html: str, title: str = "") -> bool:
    """判断是否停在 CF 挑战/拦截页(而非真实业务页)。

    ⚠️ 关键:CF 的 ``challenge-platform`` 脚本会注入到**所有**经其代理的页面(含正常真首页),
    绝不能拿它当判据,否则 537KB 真首页也会被误判为挑战页(v1.6.2 踩过这个坑)。
    改用 title 强特征 + 页面体积守卫:真首页通常 >100KB 且 title 是业务标题;
    挑战/拦截页通常 <30KB 且 title 是 CF 文案(Just a moment / Attention Required)。
    """
    low = (html or "").lower()
    t = (title or "").lower()
    n = len(low)
    # 1) title 命中 CF 文案(真实业务页 title 绝不会是这些)
    if any(k in t for k in ("just a moment", "attention required", "access denied", "请稍候", "请稍后")):
        return True
    # 2) 明确封锁文案(强特异,真首页不含)
    if any(k in low for k in (
        "sorry, you have been blocked", "you have been blocked by",
        "error 1020", "cf-error-details",
    )):
        return True
    # 3) 小页面 + 挑战标志(真首页 >100KB;挑战/拦截页通常 <30KB,体积守卫防误伤真首页)
    if n < 30000 and any(k in low for k in (
        "just a moment", "cf-browser-verification", "turnstile",
        "cf_chl_opt", "challenge-platform", "/cdn-cgi/challenge",
    )):
        return True
    return False


def _is_cf_blocked_page(html: str, title: str = "") -> bool:
    """终态封锁页(出口 IP 被挡,等也不会自己跳转):Attention Required / blocked / 1020。
    与 _is_cf_challenge_page 的区别:'Just a moment' 是会跳转的过渡/JS 挑战,不算终态。"""
    low = (html or "").lower()
    t = (title or "").lower()
    return (
        "attention required" in t or "access denied" in t
        or "sorry, you have been blocked" in low
        or "you have been blocked by" in low
        or "error 1020" in low or "cf-error-details" in low
    )


# ============================================================
# 真实点击 helper(尽量 CDP 断开模拟真人;退化为普通点击)
# ============================================================
def _genuine_click(driver, selector: str, label: str, logger) -> bool:
    """优先 uc_click(模拟真人)→ 普通 click → JS click 兜底。返回是否点击成功。

    登录/签到按钮常在 modal 里、可能不可见(modal 未正常弹出),uc_click/普通 click 都要求可见;
    JS click 绕过可见性直接触发元素 click handler → 页面原生 $.post。这是登录/签到步骤(非过 CF),
    请求仍由真浏览器上下文发出(带 cf_clearance+cookie),不需要真人鼠标轨迹。
    """
    from selenium.webdriver.common.by import By
    # 1) SeleniumBase UC 的 uc_click(最接近真人)
    uc_click = getattr(driver, "uc_click", None)
    if callable(uc_click):
        try:
            uc_click(selector)
            logger.info(f"✓ uc_click [{label}] ({selector})")
            return True
        except Exception as exc:
            logger.warning(f"uc_click [{label}] 失败({type(exc).__name__}),尝试普通点击")
    # 2) 普通 WebDriver 点击(需元素可见可交互)
    try:
        el = driver.find_element(By.CSS_SELECTOR, selector)
        try:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
        except Exception:
            pass
        el.click()
        logger.info(f"✓ 普通 click [{label}] ({selector})")
        return True
    except Exception as exc:
        logger.warning(f"普通 click [{label}] 失败({type(exc).__name__}),尝试 JS click 兜底")
    # 3) JS click 兜底:绕过可见性,直接触发元素 click handler → 页面原生 $.post
    try:
        el = driver.find_element(By.CSS_SELECTOR, selector)
        driver.execute_script("arguments[0].click();", el)
        logger.info(f"✓ JS click [{label}] ({selector})(绕过可见性触发 handler)")
        return True
    except Exception as exc:
        logger.error(f"点击 [{label}] ({selector}) 三种方式均失败: {type(exc).__name__}: {exc}")
        return False


def _js_show_modal(driver, selector: str, logger) -> None:
    """用页面自带 jQuery+Bootstrap 显示模态框(仅展示 UI,非敏感请求)。"""
    try:
        driver.execute_script(
            "if(window.jQuery){jQuery(arguments[0]).modal('show');}", selector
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
    """隐藏可能遮挡真实点击的广告/浮层; preserve_selector 指定的目标 modal 不动。"""
    try:
        result = driver.execute_script(_JS_DISMISS_OVERLAYS, preserve_selector)
        hidden = result.get("hidden") if isinstance(result, dict) else result
        if hidden:
            logger.info(f"已清理可能遮挡点击的广告/浮层 hidden={hidden} preserve={preserve_selector}")
    except Exception as exc:
        logger.warning(f"清理广告/浮层异常(继续): {type(exc).__name__}: {exc}")


# ============================================================
# 登录(真浏览器:填表单 + 真实点击触发页面原生 $.post('/login'))
# ============================================================
def _wait_present(driver, selector: str, timeout: int, logger) -> bool:
    """轮询等待某 CSS 选择器出现在 DOM(find_elements 不抛异常)。"""
    from selenium.webdriver.common.by import By
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if driver.find_elements(By.CSS_SELECTOR, selector):
                return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


# 诊断:列出页面关键登录元素 + jQuery/标题等(找不到登录框时输出,便于真机定位)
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
        logger.warning(f"[诊断] jQuery={info.get('jq')} 关键元素数={info.get('cnt')} els={info.get('els')}")
    except Exception as exc:
        logger.warning(f"[诊断] 执行元素探测异常: {exc}")


# JS:定位 .login_submit 所在 form,设其 username/password/remember(不依赖元素可见,最稳)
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


def _genuine_login(driver, username: str, password: str, logger) -> None:
    """真浏览器账密登录:等登录按钮出现 → JS 填表(定位按钮所在 form)→ 真实点击触发页面原生 $.post('/login')。"""
    # 1) 等登录提交按钮出现(过 CF 后真首页可能还没加载完;走慢代理时大页面更易加载不全)
    if not _wait_present(driver, SEL_LOGIN_SUBMIT, 12, logger):
        logger.info("首页暂未见登录按钮,重新导航首页(并重新过一次 CF)后再等...")
        try:
            driver.uc_open_with_reconnect(HOME_URL, reconnect_time=4)
            time.sleep(3.0)
            try:  # 重导航可能再次触发 CF,补一次 Turnstile 点击(无挑战时无副作用)
                driver.uc_gui_click_captcha()
            except Exception:
                pass
        except Exception as exc:
            logger.warning(f"重新导航首页异常(继续): {exc}")
        time.sleep(2.0)
        if not _wait_present(driver, SEL_LOGIN_SUBMIT, 18, logger):
            _log_login_diag(driver, logger)
            # 区分:停在 CF 拦截页(换出口有救,抛 CF blocked 触发回退)vs 真首页没加载出按钮
            try:
                _html = driver.page_source or ""
            except Exception:
                _html = ""
            try:
                _title = driver.title
            except Exception:
                _title = ""
            if _is_cf_challenge_page(_html, _title):
                raise JmCloudflareBlocked(
                    "首页被 Cloudflare 拦截(Attention Required/挑战页)— 此出口 IP 过不了盾",
                    stage="wait_login_form_cf",
                )
            raise JmLoginEndpointError(
                "登录按钮 .login_submit 始终未出现(真首页未加载完 / 选择器变化)", stage="wait_login_form",
            )
    logger.info("登录入口已就绪")

    # 2) 显示登录模态框(让提交按钮可点)+ JS 填表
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

    # 3) 真实点击登录按钮 → 触发页面原生 $.post('/login')
    time.sleep(0.6)
    logger.info("真实点击登录按钮 .login_submit(触发页面原生 $.post('/login'))...")
    if not _genuine_click(driver, SEL_LOGIN_SUBMIT, "登录按钮", logger):
        raise JmLoginEndpointError("点击登录按钮失败", stage="click_login")
    logger.info("已点击登录,等待登录完成(页面成功后会跳转)...")
    time.sleep(5.0)


def _looks_like_error_page(html: str) -> bool:
    """判断是否 JM 服务端错误页(/user/ 5xx:500 空响应 / 极短错误页,浏览器渲染成"当前无法处理此请求")。

    真实 /user/ 业务页 >100KB 且含 data-dailyid / login-bouns / bouns-popup;
    5xx 错误页 body 极短(500 空响应渲染)且无这些业务元素。体积 + 业务元素双守卫,避免误判。
    """
    low = (html or "").lower()
    if any(k in low for k in ("data-dailyid", "login-bouns", "bouns-popup")):
        return False  # 含业务元素 = 正常登录态页,绝不是错误页
    n = len(low)
    if n < 4000:
        return True  # 正常 /user/ 页几十~几百 KB;<4KB 基本是 5xx 空响应/错误页
    if any(k in low for k in (
        "无法处理此请求", "unable to handle", "currently unable",
        "internal server error", "500 internal", "502 bad gateway",
        "503 service", "504 gateway", "gateway time-out",
    )):
        return True
    return False


def _goto_user_and_get_daily_id(driver, logger) -> str:
    """导航 /user/(genuine),确认登录态并取 daily_id。

    raise JmCloudflareBlocked / JmUserPageUnavailable(/user/ 5xx→保底) / JmLoginFailed(真未登录)。
    """
    logger.info(f"导航 {USER_URL}(验证登录态 + 取 daily_id)...")
    try:
        driver.uc_open_with_reconnect(USER_URL, reconnect_time=3)
    except Exception as exc:
        raise JmNetworkError(f"导航 /user/ 失败: {type(exc).__name__}: {exc}") from exc
    time.sleep(2.0)
    html = driver.page_source or ""
    try:
        _t = driver.title
    except Exception:
        _t = ""
    if _is_cf_challenge_page(html, _t):
        raise JmCloudflareBlocked("导航 /user/ 被 CF 拦(出现挑战页)", stage="goto_user")
    m = re.search(r'data-dailyid=["\'](\d+)["\']', html)
    if m:
        logger.info(f"✓ 已登录(/user/ 含 data-dailyid={m.group(1)})")
        return m.group(1)
    # 无 data-dailyid:先区分「/user/ 服务端 5xx 错误页」与「真未登录」
    if _looks_like_error_page(html):
        snippet = re.sub(r"\s+", " ", html[:200])
        logger.warning(f"/user/ 返回服务端错误页(len={len(html)},疑似 JM 5xx),将保底改用首页签到")
        raise JmUserPageUnavailable(
            "/user/ 返回 JM 服务端错误页(5xx,与登录态无关)",
            stage="user_page_5xx", page_len=len(html), page_head=snippet,
        )
    # 页面正常加载但无 data-dailyid → 才是真未登录(账密错/登录没生效)
    logged_markers = ("logout" in html.lower()) or ("userdetails" in html.lower())
    snippet = re.sub(r"\s+", " ", html[:300])
    raise JmLoginFailed(
        "登录后 /user/ 仍非登录态(账密可能错误,或登录未生效)",
        stage="verify_login", logged_markers=logged_markers, page_head=snippet,
    )


# ============================================================
# 签到(真浏览器:真实点击 .login-bouns 触发页面原生 $.post)
# ============================================================
def _read_sign_button_state(driver, logger) -> tuple[bool, str]:
    """读 .login-bouns 按钮状态。返回 (是否已签, 按钮文字)。读 DOM 不发请求。"""
    from selenium.webdriver.common.by import By
    try:
        btn = driver.find_element(By.CSS_SELECTOR, SEL_SIGN_BTN)
        text = (btn.text or "").strip()
        enabled = btn.is_enabled()
        already = (not enabled) or any(k in text for k in ("已簽", "已签", "已經簽", "已经签"))
        logger.info(f".login-bouns 文字={text!r} enabled={enabled} → 已签={already}")
        return already, text
    except Exception as exc:
        logger.warning(f"读取签到按钮状态异常: {type(exc).__name__}: {exc}")
        return False, ""


def _genuine_sign(driver, daily_id: str, logger, recheck_url: str = USER_URL) -> dict[str, Any]:
    """显示签到弹窗 → 若未签则真实点击签到 → 重载 recheck_url(默认 /user/)读结果。

    return: {"category": "signed_now"|"already_signed_today", "detail": ...}
    raise JmSignEndpointError / JmCloudflareBlocked。
    """
    logger.info("显示签到弹窗 #bouns-popup ...")
    _dismiss_overlays(driver, logger)
    _js_show_modal(driver, SEL_SIGN_POPUP, logger)
    time.sleep(2.0)
    _dismiss_overlays(driver, logger, preserve_selector=SEL_SIGN_POPUP)

    already, text = _read_sign_button_state(driver, logger)
    if already:
        return {"category": "already_signed_today", "detail": text or "按钮已禁用/已签到"}

    logger.info("真实点击签到按钮 .login-bouns(触发页面原生 $.post('/ajax/user_daily_sign'))...")
    if not _genuine_click(driver, SEL_SIGN_BTN, "签到按钮", logger):
        raise JmSignEndpointError("点击签到按钮失败", stage="click_sign")
    time.sleep(4.0)

    # 重载确认签到结果(recheck_url:正常 /user/;/user/ 5xx 保底时传首页 /);已签则按钮禁用/文字变「已簽到」
    logger.info(f"重载确认签到结果({recheck_url})...")
    try:
        driver.uc_open_with_reconnect(recheck_url, reconnect_time=3)
        time.sleep(2.0)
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

    # 兜底:页面文本扫已签 marker
    for marker in ("今日已簽到", "已簽到", "今日已签到", "已签到", "已經簽到"):
        if marker in html:
            logger.info(f"✓ 兜底:页面含 '{marker}' = 已签")
            return {"category": "signed_now", "detail": marker}

    raise JmSignEndpointError(
        "点击签到后未检测到已签状态(可能点击未触发或被拦)",
        stage="post_sign_check", btn_text=text2,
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
# 一次完整尝试:开浏览器过 CF → 账密登录 → 签到 → 关浏览器
# 出口策略:配了 proxy 先走 proxy,被 CF 拦/页面加载不出/网络错 → 自动回退本机 VPS IP 直连
# ============================================================
def _get_daily_id_from_home(driver, logger) -> str:
    """/user/ 不可用时的保底:导航首页(/)取 data-dailyid + 验证登录态。

    首页 DOM 同样含 data-dailyid / #bouns-popup / .login-bouns(2026 HAR 证实)。
    拿到 data-dailyid → 返回;没有但含登录态标志(logout/签到按钮) → 返回 ''(签到不强依赖 daily_id,
    历史 v1.1.0 空 body 亦可签,服务器靠 session 自推);都没有 → 才判真未登录 JmLoginFailed。
    """
    logger.info("保底:导航首页(/)取 data-dailyid + 验证登录态(绕开 5xx 的 /user/)...")
    try:
        driver.uc_open_with_reconnect(HOME_URL, reconnect_time=3)
        time.sleep(2.0)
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
    if ("logout" in html.lower()) or ("userdetails" in html.lower()) or ("login-bouns" in html):
        logger.info("✓ 保底:首页含登录态标志(无 dailyid 但有 logout/签到入口),继续签到")
        return ""
    # 首页也非登录态 → 登录是真失败了(账密错/登录没生效),非 /user/ 故障
    raise JmLoginFailed(
        "保底:首页仍非登录态(登录可能真失败,非 /user/ 故障)",
        stage="verify_login_home", logged_markers=False,
    )


def _attempt_via_outlet(config: dict, context: Any, logger, proxy: str | None) -> RunResult:
    """用指定出口(proxy 或 None=本机直连)完整跑一次:过 CF → 登录 → 签到。

    签到复检默认走 /user/;若 /user/ 服务端 5xx(JmUserPageUnavailable),
    自动保底改用首页(/)完成签到(首页同样含签到弹窗/按钮/登录态)。
    """
    username = (config.get("username") or "").strip()
    password = (config.get("password") or "").strip()
    outlet_tag = proxy or "vps-direct"
    driver = None
    vdisplay = None
    try:
        driver, vdisplay = _open_browser_pass_cf(logger, context, proxy)
        _genuine_login(driver, username, password, logger)
        try:
            daily_id = _goto_user_and_get_daily_id(driver, logger)
            result = _genuine_sign(driver, daily_id, logger, recheck_url=USER_URL)
            via = "user_page"
        except JmUserPageUnavailable as exc:
            logger.warning(f"⚠️ /user/ 页面 JM 服务端不可用({exc}) → 保底改用首页签到...")
            daily_id = _get_daily_id_from_home(driver, logger)
            result = _genuine_sign(driver, daily_id, logger, recheck_url=HOME_URL)
            via = "homepage_fallback"
        cat = result.get("category", "signed_now")
        detail = result.get("detail", "")
        prefix = "今日已签到过了" if cat == "already_signed_today" else "签到成功"
        return RunResult(success=True, message=f"{prefix}: {detail}",
                         data={"category": cat, "outlet": outlet_tag, "via": via, **result})
    finally:
        _quit_browser(driver, vdisplay)


def _attempt_once(config: dict, context: Any, logger) -> RunResult:
    """单次尝试。配了 proxy 则先走 proxy,失败(CF 拦/页面加载/网络)自动回退本机 VPS IP 直连。

    回退发生在单次 attempt 内部,不消耗 max_retries。账密错(JmLoginFailed)/签到按钮问题
    (JmSignEndpointError)与出口 IP 无关,直接上抛不回退。
    """
    proxy = (config.get("proxy") or "").strip() or None
    outlets = [proxy, None] if proxy else [None]  # 配了代理:先代理、本机保底;没配:直接本机
    last_exc: Exception | None = None
    for idx, outlet in enumerate(outlets):
        tag = f"代理出口 {outlet}" if outlet else "本机 VPS IP 直连"
        if idx > 0:
            logger.warning(f"⚠️ 上一出口失败,回退到【{tag}】重试本次尝试(不消耗 max_retries)...")
        else:
            logger.info(f"本次尝试出口:【{tag}】")
        try:
            return _attempt_via_outlet(config, context, logger, outlet)
        except JmLoginFailed:
            raise  # 账密错,换出口也救不了
        except (JmCloudflareBlocked, JmLoginEndpointError, JmNetworkError) as exc:
            last_exc = exc
            logger.error(f"出口【{tag}】失败({type(exc).__name__}): {exc}")
            # 仍有下一出口则继续回退;否则循环结束后抛 last_exc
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

    if not username or not password:
        logger.error("username 或 password 字段为空")
        return RunResult(success=False, message="请填写 JM 用户名 + 密码(v1.6.1 改用账密真浏览器登录)")

    trigger_type = str(getattr(context, "trigger_type", "scheduled") or "scheduled")
    if trigger_type == "manual" and delay > 0:
        logger.info(f"trigger_type=manual(用户立即触发)→ 跳过 random_delay({delay}s)立即开始")
        delay = 0
    instance_timeout = int(getattr(context, "timeout_sec", 0) or 0)
    # 单次业务耗时上限(用于把 random_delay cap 在不会被 timeout 强杀的范围内)。
    # 一个出口最坏:CF ≈139s(见 _solve_cf_challenge 预算)+ 登录 ≈25s + 签到 ≈15s ≈ 180s;
    # 配了 proxy 时单次 attempt 内还会回退本机再跑一遍 → ×2 ≈ 360s。取 360 覆盖最坏路径。
    # (v1.7.3 修:原值 180 只够单出口且是旧 CF 预算,配代理时估不足,delay cap 会放得过宽。)
    single_outlet_budget = 180
    outlet_factor = 2 if (config.get("proxy") or "").strip() else 1
    estimated_budget = single_outlet_budget * outlet_factor + (max_retries - 1) * retry_interval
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
        _ensure_dependencies(logger)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        logger.error(f"依赖安装失败(命令执行失败): {exc}")
        return RunResult(success=False, message=f"依赖安装失败(某条安装命令执行失败,详见日志): {exc}")
    except RuntimeError as exc:
        # _ensure_dependencies 主动抛的可操作错误(无包管理器 / 非 root 无 sudo / Xvfb 装不上 / Chrome 下载失败等),
        # 消息本身即处理指引,直接透传给用户(不再套"可能权限不足"这类误导性猜测)。
        logger.error(f"依赖安装失败: {exc}")
        return RunResult(success=False, message=f"依赖安装失败: {exc}")

    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        logger.info(f"========= 第 {attempt}/{max_retries} 次尝试(真浏览器:过 CF → 账密登录 → 签到)=========")
        try:
            return _attempt_once(config, context, logger)
        except JmLoginFailed as exc:
            logger.error(f"登录失败(疑似账密错),无重试: {exc}")
            return RunResult(success=False, message=str(exc), data={"category": "login_failed", **exc.to_data()})
        except (JmCloudflareBlocked, JmLoginEndpointError, JmSignEndpointError,
                JmNetworkError, JmUserPageUnavailable) as exc:
            last_exc = exc
            logger.error(f"第 {attempt} 次失败({type(exc).__name__}): {exc}")
        except Exception as exc:
            last_exc = exc
            logger.exception(f"第 {attempt} 次未知异常 ({type(exc).__name__})")
        if attempt < max_retries:
            logger.info(f"将在 {retry_interval} 秒后整体重试...")
            _chunked_sleep(retry_interval)

    last_diag: dict[str, Any] = {}
    if isinstance(last_exc, JmError):
        last_diag = last_exc.to_data()
    elif last_exc is not None:
        last_diag = {"error_class": type(last_exc).__name__}
    return RunResult(
        success=False,
        message=f"已达到最大重试次数 {max_retries},最后错误: {last_exc}",
        data={
            "category": "exhausted_retries", "max_retries": max_retries,
            "retry_interval_sec": retry_interval,
            "last_error_repr": repr(last_exc) if last_exc else None, **last_diag,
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

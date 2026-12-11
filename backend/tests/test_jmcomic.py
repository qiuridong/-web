"""JMComic 签到脚本 v1.6.x / v1.7.x 关键契约回归测试。

聚焦"全真浏览器"方案在 6-17/18 真机攻坚中逐个修出来的核心点,且尽量不绑死实现细节:
- v1.6.3: CF 页面判定不得误伤真首页(challenge-platform 脚本会注入所有经 CF 的页面)
- v1.6.4: 区分"会跳转的过渡/挑战页"与"终态封锁页"
- v1.6.6: 点击在元素不可见时回退到 JS click 兜底(登录/签到制胜修复)
- v1.7.0: /user/ 服务端 5xx 错误页识别 → 抛 JmUserPageUnavailable(不判账密错)→ 首页保底
- v1.7.2:cf_clearance cookie 存在不等于挑战通过;挑战页仍在时必须重新点击
- v1.7.3:点击 Turnstile 后必须有静默窗口(零 driver 调用);reload 不得夹在点击之间
- 浮层清理保留目标 modal;manifest 可解析且 ≥ 1.7.0
"""
from __future__ import annotations

import importlib.util
import logging
import sys
from types import ModuleType
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
JM_MAIN = ROOT / "scripts" / "jmcomic" / "main.py"
JM_MANIFEST = ROOT / "scripts" / "jmcomic" / "manifest.yaml"


def load_jm_module():
    module_name = "jmcomic_main_under_test"
    spec = importlib.util.spec_from_file_location(module_name, JM_MAIN)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def install_fake_selenium_by(monkeypatch) -> None:
    selenium = ModuleType("selenium")
    webdriver = ModuleType("selenium.webdriver")
    common = ModuleType("selenium.webdriver.common")
    by_mod = ModuleType("selenium.webdriver.common.by")

    class By:
        CSS_SELECTOR = "css selector"

    by_mod.By = By
    monkeypatch.setitem(sys.modules, "selenium", selenium)
    monkeypatch.setitem(sys.modules, "selenium.webdriver", webdriver)
    monkeypatch.setitem(sys.modules, "selenium.webdriver.common", common)
    monkeypatch.setitem(sys.modules, "selenium.webdriver.common.by", by_mod)


# ---- v1.6.3: CF 页面判定不得误伤真首页 ----

def test_is_cf_challenge_page_does_not_misjudge_real_homepage():
    """537KB 真首页即便含 challenge-platform 脚本,title 是业务标题 → 不得判为挑战页。"""
    jm = load_jm_module()
    real = "<html>" + ("x" * 540000) + "challenge-platform/cdn-cgi" + "</html>"
    assert jm._is_cf_challenge_page(real, "最新的English Manga Comics - 禁漫天堂") is False


def test_is_cf_challenge_page_detects_challenge_and_block_pages():
    jm = load_jm_module()
    # 小页面 + 挑战标志
    assert jm._is_cf_challenge_page("<html>cf_chl_opt turnstile</html>", "Just a moment...") is True
    # title 命中(封锁页)
    assert jm._is_cf_challenge_page("<html>x</html>", "Attention Required! | Cloudflare") is True


# ---- v1.6.4: 终态封锁页 vs 可跳转过渡页 ----

def test_is_cf_blocked_page_distinguishes_terminal_block_from_transition():
    jm = load_jm_module()
    assert jm._is_cf_blocked_page("x", "Attention Required! | Cloudflare") is True
    assert jm._is_cf_blocked_page("sorry, you have been blocked by ...", "") is True
    # Just a moment 是会跳转的过渡/JS 挑战,不算终态(给主动 reload 留机会)
    assert jm._is_cf_blocked_page("x", "Just a moment...") is False


# ---- v1.7.2:cookie 仅作诊断,页面状态才是 CF 通过事实源 ----

def test_cf_page_state_does_not_treat_cookie_as_passed_on_challenge_page():
    jm = load_jm_module()
    state = jm._CFPageState(
        html="<html>turnstile Verify you are human</html>",
        title="Just a moment...",
        clearance="cookie-present-but-not-accepted",
    )
    assert state.challenge is True
    assert state.passed is False


def test_solve_cf_challenge_reclicks_when_cookie_exists_but_page_stays_challenge(
    monkeypatch,
):
    """复现 2026-08-18 截图:第一次点击后 cookie 出现,页面仍有 checkbox。

    cookie 不得当成功(v1.7.2 契约:页面才是事实源)——但也不能就地再点:
    新发的 clearance 说明挑战已过,必须先带它导航首页补上被 CDP 重连打断的最后一跳
    (v1.7.4;v1.7.3 在这里一律不导航,真机 run 12 因此白拿 7 张凭证)。
    """
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _seconds: None)

    class Driver:
        def __init__(self):
            self.mode = "challenge-no-cookie"
            self.clicks = 0
            self.opens: list[str] = []

        @property
        def page_source(self):
            if self.mode == "real-home":
                return "<html>" + ("home" * 30000) + "</html>"
            return "<html>turnstile Verify you are human</html>"

        @property
        def title(self):
            return "禁漫天堂" if self.mode == "real-home" else "Just a moment..."

        def get_cookies(self):
            if self.mode == "challenge-no-cookie":
                return []
            return [{"name": "cf_clearance", "value": "present"}]

        def uc_gui_click_captcha(self):
            self.clicks += 1
            if self.clicks == 1:
                # cookie 已写入,但截图/页面仍明确是挑战页。
                self.mode = "challenge-cookie"
            else:
                self.mode = "real-home"

        def uc_open_with_reconnect(self, url, reconnect_time=4):
            self.opens.append(url)

    driver = Driver()
    state = jm._solve_cf_challenge(
        driver,
        logging.getLogger("t"),
        max_click_attempts=3,
        post_click_wait_sec=1,
        post_reload_wait_sec=1,
    )
    assert state.passed is True
    assert state.title == "禁漫天堂"
    assert driver.clicks == 2
    # v1.7.4:第 1 次点击拿到新发 clearance → 必须先带它导航一次,而不是接着点
    assert driver.opens == [jm.HOME_URL]


def _cf_timeline_driver(*, passes_after_click: int):
    """造一个把「点击 / 读页面 / 导航」按发生顺序记进 timeline 的假 driver。

    timeline 用来断言时序契约本身(而不是断言实现细节):点击后第一件事必须是
    一整段静默 sleep,静默期内不许出现任何 read。
    """
    timeline: list = []

    class Driver:
        def __init__(self):
            self.clicks = 0
            self.opens: list[str] = []

        @property
        def _solved(self):
            return self.clicks >= passes_after_click

        @property
        def page_source(self):
            timeline.append(("read", "page_source"))
            if self._solved:
                return "<html>" + ("home" * 30000) + "</html>"
            return "<html>turnstile Verify you are human</html>"

        @property
        def title(self):
            timeline.append(("read", "title"))
            return "禁漫天堂" if self._solved else "Just a moment..."

        def get_cookies(self):
            timeline.append(("read", "cookies"))
            return [{"name": "cf_clearance", "value": "v1"}] if self.clicks else []

        def uc_gui_click_captcha(self):
            self.clicks += 1
            timeline.append(("click", self.clicks))

        def uc_open_with_reconnect(self, url, reconnect_time=4):
            self.opens.append(url)
            timeline.append(("open", url))

    return Driver(), timeline


def test_solve_cf_challenge_keeps_a_silent_window_after_each_click(monkeypatch):
    """v1.7.3 回归护栏:点击 Turnstile 后必须先完整静默等待,期间零 driver 调用。

    v1.7.2 的写法是 t=0 立刻读 + 每 1 秒读 html/title/cookies(同一窗口约 36 次
    CDP 往返、静默 0 秒),UC 模式下每次读属性都重新附着 CDP,正是 CF 的识别特征
    (v1.6.5 已记录「CDP 重连打断 CF 自动跳转」)→ 真机 5 次点击无一被接受。
    """
    jm = load_jm_module()
    driver, timeline = _cf_timeline_driver(passes_after_click=1)
    monkeypatch.setattr(jm.time, "sleep", lambda secs: timeline.append(("sleep", secs)))

    state = jm._solve_cf_challenge(
        driver, logging.getLogger("t"), post_click_wait_sec=12
    )
    assert state.passed is True

    click_positions = [i for i, ev in enumerate(timeline) if ev[0] == "click"]
    assert click_positions, "至少要点击一次"
    for pos in click_positions:
        after = timeline[pos + 1:]
        assert after, "点击后应有后续事件"
        kind, payload = after[0]
        assert kind == "sleep", f"点击后第一件事必须是静默等待,实际是 {after[0]}"
        assert payload >= 9, f"点击后静默窗口被缩短到 {payload}s(v1.6.6 真机配方是 9s)"
        # 静默是一整段 sleep,紧随其后才允许出现第一次 read
        assert after[1][0] == "read", f"静默结束后才读页面,实际 {after[1]}"


def test_solve_cf_challenge_reuses_no_clearance_value_twice(monkeypatch):
    """同一个 clearance 值只许敲门一次 —— 防 v1.7.2 的 reloads=5 空转。

    假 driver 每次点击都返回**同一个**值 v1:第一次见到时该导航一次,之后哪怕
    再点出 v1 也不能再导航(那个值已经证明过进不去门)。
    """
    import pytest
    jm = load_jm_module()
    driver, timeline = _cf_timeline_driver(passes_after_click=10**6)  # 永远过不了
    monkeypatch.setattr(jm.time, "sleep", lambda secs: timeline.append(("sleep", secs)))

    with pytest.raises(jm.JmCloudflareBlocked):
        jm._solve_cf_challenge(
            driver,
            logging.getLogger("t"),
            max_click_attempts=4,
            max_clearance_navigations=3,
            post_click_wait_sec=1,
            post_reload_wait_sec=1,
        )

    assert driver.clicks == 4, "点击预算应当用满"
    # 值一直是 v1 → 只在首次见到时导航一次,不得反复 reload
    assert driver.opens == [jm.HOME_URL], f"同值 clearance 重复导航了: {driver.opens}"


def test_solve_cf_challenge_navigates_home_on_each_freshly_issued_clearance(monkeypatch):
    """真机 run 12 场景:每次点击都下发**新** clearance → 每张都要拿去敲门。

    run 12 里 9 次点击拿到 7 张新凭证,v1.7.3 却一张都没用(0 次导航)。
    这里第 2 张凭证敲门成功,断言:点击后紧接着就是导航,且拿到真首页。
    """
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)
    events: list = []

    class Driver:
        def __init__(self):
            self.clicks = 0
            self.opens: list[str] = []
            self.home = False   # 第 2 次带凭证导航后放行

        @property
        def page_source(self):
            if self.home:
                return "<html>" + ("home" * 30000) + "</html>"
            return "<html>turnstile Verify you are human</html>"

        @property
        def title(self):
            return "禁漫天堂" if self.home else "Just a moment..."

        def get_cookies(self):
            if not self.clicks:
                return []
            # 每次点击都换一个新值(run 12 的真实表现:次次“新增/已变化”)
            return [{"name": "cf_clearance", "value": f"v{self.clicks}"}]

        def uc_gui_click_captcha(self):
            self.clicks += 1
            events.append(("click", self.clicks))

        def uc_open_with_reconnect(self, url, reconnect_time=4):
            self.opens.append(url)
            events.append(("open", len(self.opens)))
            if len(self.opens) == 2:
                self.home = True

    driver = Driver()
    state = jm._solve_cf_challenge(
        driver,
        logging.getLogger("t"),
        max_click_attempts=4,
        max_clearance_navigations=3,
        post_click_wait_sec=1,
        post_reload_wait_sec=1,
    )
    assert state.passed is True
    assert state.title == "禁漫天堂"
    # 关键:每次点击后紧跟一次导航(拿到新凭证就去敲门),而不是连着点
    assert events == [("click", 1), ("open", 1), ("click", 2), ("open", 2)], events
    assert driver.opens == [jm.HOME_URL, jm.HOME_URL]


def test_cf_page_state_treats_blank_navigating_page_as_not_passed():
    """导航途中的空壳页(无 CF marker、title 空)不得判为「CF 通过」(v1.7.3)。

    旧 passed 只判 not challenge,空文档因此当场返回成功、一秒都不等,
    后续登录必然找不到 .login_submit。
    """
    jm = load_jm_module()
    blank = jm._CFPageState(html="<html><head></head><body></body></html>", title="", clearance=None)
    assert blank.challenge is False      # 确实没有挑战特征
    assert blank.transitional is True    # 但小得不像业务页 = 还在跳转
    assert blank.passed is False
    # 真首页照旧算通过
    real = jm._CFPageState(html="<html>" + ("x" * 200000) + "</html>", title="禁漫天堂", clearance="c")
    assert real.passed is True


def test_read_cf_page_state_survives_page_source_exception():
    """UC 断连瞬间读 page_source 会抛异常:必须吞掉当空页处理,而不是炸掉整轮(v1.7.3)。"""
    jm = load_jm_module()

    class FlakyDriver:
        @property
        def page_source(self):
            raise RuntimeError("disconnected from chrome")

        @property
        def title(self):
            return "Just a moment..."

        def get_cookies(self):
            return []

    state = jm._read_cf_page_state(FlakyDriver())
    assert state.html == ""
    assert state.passed is False  # 读不到 ≠ 通过


# ---- v1.6.6: 点击三层兜底(不可见时走 JS click) ----

def test_genuine_click_falls_back_to_js_click_when_not_visible(monkeypatch):
    jm = load_jm_module()
    install_fake_selenium_by(monkeypatch)
    js_clicks: list = []

    class El:
        def click(self):
            raise RuntimeError("element not interactable")

    class Driver:
        def uc_click(self, sel):
            raise RuntimeError("not visible")

        def find_element(self, by, sel):
            return El()

        def execute_script(self, script, *args):
            if "arguments[0].click()" in script:
                js_clicks.append(args)
            return None

    ok = jm._genuine_click(Driver(), ".login_submit", "登录按钮", logging.getLogger("t"))
    assert ok is True
    assert len(js_clicks) == 1  # uc_click + 普通 click 都失败后,JS click 兜底被调用一次


# ---- 浮层清理 + manifest ----

class FakeOverlayDriver:
    def __init__(self):
        self.calls: list = []

    def execute_script(self, script, *args):
        self.calls.append((script, args))
        return {"hidden": 4, "preserve": args[0]}


def test_dismiss_overlays_hides_ad_layers_but_preserves_target_modal():
    jm = load_jm_module()
    driver = FakeOverlayDriver()
    jm._dismiss_overlays(driver, logging.getLogger("t"), preserve_selector="#login-modal")
    assert driver.calls
    script, args = driver.calls[0]
    assert args == ("#login-modal",)
    assert ".float-right-image" in script and ".black-back" in script


# ---- v1.7.0: /user/ 5xx 错误页识别 + 首页保底 ----

def test_looks_like_error_page_detects_5xx():
    """短空响应 / 含服务端错误关键词的页面 → 判为错误页(触发保底)。"""
    jm = load_jm_module()
    # 500 空响应渲染出的极短页(<4KB,无业务元素)
    assert jm._looks_like_error_page("<html><body></body></html>") is True
    assert jm._looks_like_error_page("") is True
    # 大页面(>4KB)但含服务端错误关键词 → 仍判错误页
    assert jm._looks_like_error_page(
        "<html>" + ("x" * 6000) + "Internal Server Error" + "</html>"
    ) is True


def test_looks_like_error_page_accepts_real_user_page():
    """含业务元素(data-dailyid/login-bouns/bouns-popup)或大而无错的正常页 → 不判错误页。"""
    jm = load_jm_module()
    # 含业务元素即便短也不判错误页(业务元素守卫)
    assert jm._looks_like_error_page('<a data-dailyid="69"></a>') is False
    assert jm._looks_like_error_page('<button class="login-bouns">簽到</button>') is False
    # 大页面且无错误关键词 → 正常
    assert jm._looks_like_error_page("<html>" + ("x" * 8000) + "</html>") is False


class _FakeNavDriver:
    """最小 driver:uc_open_with_reconnect + page_source + title,供导航类函数单测。"""
    def __init__(self, html: str, title: str = ""):
        self._html = html
        self._title = title
        self.opened: list = []

    def uc_open_with_reconnect(self, url, reconnect_time=3):
        self.opened.append(url)

    @property
    def page_source(self):
        return self._html

    @property
    def title(self):
        return self._title


def test_goto_user_returns_dailyid_when_logged_in():
    jm = load_jm_module()
    driver = _FakeNavDriver('<html><a data-dailyid="69">x</a></html>', title="禁漫天堂")
    assert jm._goto_user_and_get_daily_id(driver, logging.getLogger("t")) == "69"


def test_goto_user_raises_user_unavailable_on_5xx():
    """/user/ 5xx 错误页 → JmUserPageUnavailable(不得判为 JmLoginFailed 账密错)。"""
    import pytest
    jm = load_jm_module()
    driver = _FakeNavDriver("<html><body>500</body></html>", title="")
    with pytest.raises(jm.JmUserPageUnavailable):
        jm._goto_user_and_get_daily_id(driver, logging.getLogger("t"))


def test_goto_user_raises_login_failed_on_genuine_non_logged_page():
    """页面正常加载(大、无错误关键词)但无 data-dailyid → 才判真未登录(账密错)。"""
    import pytest
    jm = load_jm_module()
    # 大页面、无业务元素、无错误关键词 → 非错误页 → 真未登录
    html = "<html>" + ("y" * 8000) + "</html>"
    driver = _FakeNavDriver(html, title="禁漫天堂")
    with pytest.raises(jm.JmLoginFailed):
        jm._goto_user_and_get_daily_id(driver, logging.getLogger("t"))


def test_get_daily_id_from_home_reads_login_state():
    """保底:首页含 data-dailyid → 返回;含登录态标志无 dailyid → 返回 ''。"""
    jm = load_jm_module()
    log = logging.getLogger("t")
    d1 = _FakeNavDriver('<html><a data-dailyid="88">x</a></html>', title="禁漫天堂")
    assert jm._get_daily_id_from_home(d1, log) == "88"
    d2 = _FakeNavDriver('<html><button class="login-bouns">簽到</button> logout</html>', title="禁漫天堂")
    assert jm._get_daily_id_from_home(d2, log) == ""


def test_jmcomic_manifest_version_at_least_173():
    """manifest 版本 ≥ 1.7.3(CF 点击时序回归修复已发布)。"""
    manifest = yaml.safe_load(JM_MANIFEST.read_text(encoding="utf-8"))
    parts = tuple(int(x) for x in str(manifest["version"]).split("."))
    assert parts >= (1, 7, 3), f"期望 ≥ 1.7.3,实际 {manifest['version']}"


def test_jmcomic_manifest_passes_backend_validation():
    """manifest 必须能过**后端自己的** Manifest 模型校验,而不只是 yaml 可解析。

    2026-08-19 踩坑:`author` 写超 64 字符上限,`yaml.safe_load` 照样通过、本地测试全绿,
    但面板周期扫描时 pydantic 校验失败 → scanner 把脚本判为「磁盘缺失」→ **线上禁用 jmcomic**。
    仅断言 yaml 可解析挡不住这类字段级约束,必须跑真正的校验器。
    """
    from app.plugins.manifest import parse_manifest

    manifest = parse_manifest(JM_MANIFEST)  # 校验失败会抛 ManifestInvalidError
    assert manifest.slug == "jmcomic"
    assert tuple(int(x) for x in str(manifest.version).split(".")) >= (1, 7, 3)


def test_all_seeded_scripts_manifests_pass_backend_validation():
    """主 scripts/ 下每个脚本的 manifest 都要过后端校验(同一个坑别在别的脚本上再踩)。"""
    from app.plugins.manifest import parse_manifest

    manifests = sorted((ROOT / "scripts").glob("*/manifest.yaml"))
    assert manifests, "scripts/ 下应至少有一个脚本"
    for path in manifests:
        parse_manifest(path)  # 任一失败即抛,错误信息含具体文件


def test_jmcomic_manifest_matches_shelf_seed():
    """主 scripts/ 与脚本货架 seed 的 jmcomic 必须逐字节一致(线上三处同版的前提)。"""
    seed_dir = ROOT / "脚本货架" / "backend" / "seed" / "scripts" / "jmcomic"
    for name in ("main.py", "manifest.yaml", "README.md", "requirements.txt"):
        left = (ROOT / "scripts" / "jmcomic" / name).read_bytes()
        right = (seed_dir / name).read_bytes()
        assert left == right, f"{name} 在主 scripts 与货架 seed 之间不一致"


# ---- v1.7.1: 依赖自举在任意 VPS 上稳健(先刷新索引 + 多发行版 + sudo) ----

def test_pkg_update_cmd_apt_refreshes_index():
    """apt 分支:装包前必须先 `apt-get update`(全新机规避 'Unable to locate package')。"""
    jm = load_jm_module()
    cmd = jm._pkg_update_cmd("apt-get", [])
    assert "apt-get" in cmd and "update" in cmd


def test_pkg_install_cmd_apt_is_noninteractive_and_keeps_pkgs():
    """apt 安装命令非交互(DEBIAN_FRONTEND)且原样带上目标包名。"""
    jm = load_jm_module()
    cmd = jm._pkg_install_cmd("apt-get", [], ["xvfb"])
    assert "DEBIAN_FRONTEND=noninteractive" in cmd
    assert "install" in cmd and "-y" in cmd
    assert cmd[-1] == "xvfb"


def test_pkg_install_cmd_non_root_prepends_sudo():
    """非 root(priv=['sudo','-n'])时,系统包命令以 sudo 开头。"""
    jm = load_jm_module()
    cmd = jm._pkg_install_cmd("apt-get", ["sudo", "-n"], ["xvfb"])
    assert cmd[:2] == ["sudo", "-n"]


def test_sys_pkg_map_covers_all_managers_for_xvfb_and_tk():
    """xvfb / tkinter 在所有受支持发行版都有包名映射(任意 VPS 可装)。"""
    jm = load_jm_module()
    for mgr in jm._PKG_MANAGERS:
        assert jm._SYS_PKG_MAP["xvfb"].get(mgr), f"{mgr} 缺 xvfb 包名映射"
        assert jm._SYS_PKG_MAP["tk"].get(mgr), f"{mgr} 缺 tkinter 包名映射"


def test_all_managers_have_update_and_install_cmd():
    """每个受支持包管理器都能生成刷新索引 + 安装命令(不抛 KeyError)。"""
    jm = load_jm_module()
    for mgr in jm._PKG_MANAGERS:
        assert jm._pkg_update_cmd(mgr, []), f"{mgr} 无刷新索引命令"
        install = jm._pkg_install_cmd(mgr, [], ["pkg-a"])
        assert install[-1] == "pkg-a", f"{mgr} 安装命令丢了包名"


def test_priv_prefix_root_is_empty(monkeypatch):
    """root(euid==0)→ 无需提权前缀。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.os, "geteuid", lambda: 0, raising=False)
    assert jm._priv_prefix() == []


def test_priv_prefix_non_root_uses_sudo(monkeypatch):
    """非 root 但有 sudo → ['sudo','-n']。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(jm.shutil, "which", lambda name: "/usr/bin/sudo" if name == "sudo" else None)
    assert jm._priv_prefix() == ["sudo", "-n"]


def test_priv_prefix_non_root_no_sudo_returns_none(monkeypatch):
    """非 root 且无 sudo → None(上层据此明确报错,而非静默失败)。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(jm.shutil, "which", lambda name: None)
    assert jm._priv_prefix() is None


def test_detect_pkg_mgr_picks_first_available(monkeypatch):
    """按 _PKG_MANAGERS 顺序探测;只有 dnf 存在时选 dnf,都没有时 None。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.shutil, "which", lambda name: "/usr/bin/dnf" if name == "dnf" else None)
    assert jm._detect_pkg_mgr() == "dnf"
    monkeypatch.setattr(jm.shutil, "which", lambda name: None)
    assert jm._detect_pkg_mgr() is None


# ---- v1.8.0: 防 Chrome 158 弹窗杀进程 + 崩溃快止 + 代理错误页 + 源站 5xx + 信任分保护 ----

def test_safe_navigate_uses_default_get_for_in_site_navigation():
    """站内导航(use_reconnect=False)必须优先同标签 default_get,不触发 uc_open_with_reconnect。"""
    jm = load_jm_module()
    calls: list[tuple[str, str]] = []

    class RealLikeDriver:
        def default_get(self, url):
            calls.append(("default_get", url))

        def uc_open_with_reconnect(self, url, reconnect_time=3):
            calls.append(("uc_open_with_reconnect", url))

    d = RealLikeDriver()
    jm._safe_navigate(d, jm.HOME_URL, logging.getLogger("t"), use_reconnect=True, reconnect_time=4)
    jm._safe_navigate(d, jm.USER_URL, logging.getLogger("t"), use_reconnect=False, reconnect_time=3)
    assert calls == [
        ("uc_open_with_reconnect", jm.HOME_URL),
        ("default_get", jm.USER_URL),
    ]


def test_browser_error_page_is_not_passed_and_raises_proxy_error():
    """run 521/525 教训:代理失败渲染的 185KB Chrome 错误页绝不能判成 ✓ CF 通过。"""
    import pytest
    jm = load_jm_module()
    err_html = '<html class="neterror"><body id="main-frame-error"><div class="error-code">ERR_SOCKS_CONNECTION_FAILED</div>' + ("x" * 185000) + "</body></html>"
    st = jm._CFPageState(html=err_html, title="18comic.vip", clearance=None, url="chrome-error://chromewebdata/")
    assert st.browser_error == "ERR_SOCKS_CONNECTION_FAILED"
    assert st.passed is False

    class ErrDriver:
        page_source = err_html
        title = "18comic.vip"
        current_url = "chrome-error://chromewebdata/"
        def get_cookies(self): return []

    with pytest.raises(jm.JmProxyError):
        jm._solve_cf_challenge(ErrDriver(), logging.getLogger("t"), proxy="socks5://127.0.0.1:41080")


def test_driver_dead_aborts_immediately_as_browser_crashed(monkeypatch):
    """ChromeDriver 报 Connection refused 时必须立刻抛 JmBrowserCrashed,不得空转点击误报 CF。"""
    import pytest
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)

    class DeadDriver:
        clicks = 0
        @property
        def page_source(self):
            raise ConnectionRefusedError("[Errno 111] Connection refused")
        @property
        def title(self):
            raise ConnectionRefusedError("[Errno 111] Connection refused")
        def get_cookies(self):
            raise ConnectionRefusedError("[Errno 111] Connection refused")
        def uc_gui_click_captcha(self):
            self.clicks += 1

    d = DeadDriver()
    with pytest.raises(jm.JmBrowserCrashed):
        jm._solve_cf_challenge(d, logging.getLogger("t"))
    assert d.clicks == 0


def test_origin_5xx_not_misclassified_as_cf_block():
    """源站 502/503/504 虽含 cf-error-details 模板,不得判为 CF 终态封锁(v1.8.0)。"""
    jm = load_jm_module()
    html_502 = "<html><head><title>18comic.vip | 502: Bad gateway</title></head><body class='cf-error-details'>Error code 502</body></html>"
    assert jm._is_origin_5xx_page(html_502, "18comic.vip | 502: Bad gateway") is True
    assert jm._is_cf_blocked_page(html_502, "18comic.vip | 502: Bad gateway") is False
    assert jm._is_cf_challenge_page(html_502, "18comic.vip | 502: Bad gateway") is False


def test_attempt_once_does_not_fallback_to_direct_after_proxy_passed_cf(monkeypatch):
    """主代理已过 CF 盾后的后续进程/业务异常,不得回退直连去消耗直连 IP 的 CF 信任分。"""
    import pytest
    jm = load_jm_module()
    called_outlets: list[str | None] = []

    def fake_via_outlet(config, context, logger, proxy):
        called_outlets.append(proxy)
        raise jm.JmBrowserCrashed("driver crashed after login", cf_passed=True)

    monkeypatch.setattr(jm, "_attempt_via_outlet", fake_via_outlet)
    with pytest.raises(jm.JmBrowserCrashed):
        jm._attempt_once({"proxy": "socks5://127.0.0.1:41080"}, None, logging.getLogger("t"))
    assert called_outlets == ["socks5://127.0.0.1:41080"]


def test_attempt_once_does_not_fallback_to_direct_by_default_when_proxy_set(monkeypatch):
    """v1.9.0: 配置了 proxy 时默认 fallback_direct=False,代理挂了不盲目回退机房直连烧分。"""
    import pytest
    jm = load_jm_module()
    called_outlets: list[str | None] = []

    def fake_via_outlet(config, context, logger, proxy):
        called_outlets.append(proxy)
        raise jm.JmProxyError("proxy down")

    monkeypatch.setattr(jm, "_attempt_via_outlet", fake_via_outlet)
    with pytest.raises(jm.JmProxyError):
        jm._attempt_once({"proxy": "socks5://127.0.0.1:41080"}, None, logging.getLogger("t"))
    assert called_outlets == ["socks5://127.0.0.1:41080"]


def test_attempt_once_falls_back_to_direct_when_explicitly_enabled(monkeypatch):
    """显式开启 fallback_direct=True 时,主代理不可达正常回退本机直连。"""
    jm = load_jm_module()
    called_outlets: list[str | None] = []

    def fake_via_outlet(config, context, logger, proxy):
        called_outlets.append(proxy)
        if proxy:
            raise jm.JmProxyError("proxy down")
        return jm.RunResult(success=True, message="ok")

    monkeypatch.setattr(jm, "_attempt_via_outlet", fake_via_outlet)
    res = jm._attempt_once(
        {"proxy": "socks5://127.0.0.1:41080", "fallback_direct": True},
        None,
        logging.getLogger("t"),
    )
    assert res.success is True
    assert called_outlets == ["socks5://127.0.0.1:41080", None]


# ---- v1.9.0: Pure CDP 适配 + 登录稳态 + 持久化 Profile + 45KB/多语言 CF + 多出口与熔断 ----

def test_is_cf_challenge_page_catches_45kb_and_localized_titles():
    """run 539 实测 CF 挑战页已涨至 44.7KB,且德国出口可能返德语/繁体 title。"""
    jm = load_jm_module()
    html_45k = "<html><body>" + ("a" * 44700) + "cf_chl_opt turnstile</body></html>"
    assert jm._is_cf_challenge_page(html_45k, "Unknown Title") is True
    assert jm._is_cf_challenge_page("<html>x</html>", "請稍候...") is True
    assert jm._is_cf_challenge_page("<html>x</html>", "Einen Moment bitte...") is True
    # 550KB 真首页仍不受影响
    real_home = "<html>" + ("h" * 540000) + "challenge-platform</html>"
    assert jm._is_cf_challenge_page(real_home, "最新的English Manga Comics - 禁漫天堂") is False


def test_solve_cf_challenge_ignores_stale_profile_clearance_on_entry(monkeypatch):
    """持久化 Profile 残留旧 cf_clearance 且进站仍在挑战页时,不得拿旧值白跑一次重导航。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)

    class StaleCookieDriver:
        def __init__(self):
            self.clicks = 0
            self.opens: list[str] = []
            self.passed = False

        @property
        def page_source(self):
            return ("<html>" + "h" * 60000 + "</html>") if self.passed else "<html>turnstile</html>"

        @property
        def title(self):
            return "禁漫天堂" if self.passed else "Just a moment..."

        def get_cookies(self):
            return [{"name": "cf_clearance", "value": "yesterday-expired"}]

        def uc_gui_click_captcha(self):
            self.clicks += 1
            self.passed = True

        def uc_open_with_reconnect(self, url, reconnect_time=4):
            self.opens.append(url)

    d = StaleCookieDriver()
    st = jm._solve_cf_challenge(d, logging.getLogger("t"), post_click_wait_sec=1)
    assert st.passed is True
    assert d.clicks == 1
    assert d.opens == []


def test_solve_cf_challenge_waits_extra_when_verifying_spinner_with_new_clearance(monkeypatch):
    """拿到新发 clearance 且页面正处于 Verifying you are human 转圈时,先额外静默 6s 看是否自跳。"""
    jm = load_jm_module()
    sleeps: list[float] = []
    monkeypatch.setattr(jm.time, "sleep", lambda s: sleeps.append(s))

    class VerifyingDriver:
        def __init__(self):
            self.reads = 0
            self.clicks = 0
            self.opens: list[str] = []

        @property
        def page_source(self):
            self.reads += 1
            # 第 1 次初始读:未点; 第 2/3 次点完 12s 内:转圈中; 第 4 次额外静默 6s 后:已进真首页
            if self.reads >= 4:
                return "<html>" + ("h" * 60000) + "</html>"
            if self.clicks:
                return "<html>Verifying you are human. This may take a few seconds. turnstile</html>"
            return "<html>turnstile Verify you are human</html>"

        @property
        def title(self):
            return "禁漫天堂" if self.reads >= 4 else "Just a moment..."

        def get_cookies(self):
            return [{"name": "cf_clearance", "value": "fresh-1"}] if self.clicks else []

        def uc_gui_click_captcha(self):
            self.clicks += 1

        def uc_open_with_reconnect(self, url, reconnect_time=4):
            self.opens.append(url)

    d = VerifyingDriver()
    st = jm._solve_cf_challenge(d, logging.getLogger("t"), post_click_wait_sec=12)
    assert st.passed is True
    assert d.clicks == 1
    assert d.opens == []
    assert 6 in sleeps


def test_wait_for_login_completion_detects_cookie_and_explicit_cred_error(monkeypatch):
    """登录轮询:新增 remember cookie 时立刻返回 True;弹窗报密码错误时立刻抛 explicit_cred_error。"""
    import pytest
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)

    class OkLoginDriver:
        def __init__(self):
            self.polls = 0

        def get_cookies(self):
            self.polls += 1
            if self.polls >= 2:
                return [{"name": "AVS", "value": "s1"}, {"name": "remember", "value": "tok180"}]
            return [{"name": "AVS", "value": "s1"}]

        def execute_script(self, script, *args):
            return "" if "alert-danger" in script else False

    assert jm._wait_for_login_completion(
        OkLoginDriver(), {"AVS": "s1"}, logging.getLogger("t"), timeout_sec=10
    ) is True

    class BadCredDriver:
        def get_cookies(self):
            return [{"name": "AVS", "value": "s1"}]

        def execute_script(self, script, *args):
            if "alert-danger" in script:
                return "帳號或密碼錯誤，請重試"
            return False

    with pytest.raises(jm.JmLoginFailed) as ei:
        jm._wait_for_login_completion(
            BadCredDriver(), {"AVS": "s1"}, logging.getLogger("t"), timeout_sec=10
        )
    assert ei.value.diag.get("explicit_cred_error") is True


def test_login_and_verify_retries_in_same_session_without_explicit_cred_error(monkeypatch):
    """历史 7/7 次偶发故障根治:无明确账密错时先在已过 CF 的同一会话重登一次,不重过 CF。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)
    calls = {"login": 0, "user": 0}

    def fake_login(driver, u, p, logger):
        calls["login"] += 1

    def fake_goto_user(driver, logger, **kwargs):
        calls["user"] += 1
        if calls["user"] == 1:
            raise jm.JmLoginFailed("未生效", explicit_cred_error=False)
        return "76"

    monkeypatch.setattr(jm, "_genuine_login", fake_login)
    monkeypatch.setattr(jm, "_goto_user_and_get_daily_id", fake_goto_user)

    class DummyDriver:
        def default_get(self, url):
            pass

    daily_id, via = jm._login_and_verify(DummyDriver(), "u", "p", logging.getLogger("t"))
    assert daily_id == "76" and via == "user_page"
    assert calls == {"login": 2, "user": 2}


def test_multi_proxy_switch_and_zero_clearance_circuit_breaker(monkeypatch):
    """多备用代理按序切换 + 0-clearance 熔断防止重复狂点烧烂 IP。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)
    monkeypatch.setattr(jm, "_ensure_dependencies", lambda *a, **k: None)

    assert jm._parse_proxy_list(" socks5://127.0.0.1:41080 , socks5://127.0.0.1:41081\nsocks5://127.0.0.1:41080 ") == [
        "socks5://127.0.0.1:41080",
        "socks5://127.0.0.1:41081",
    ]

    # 1) 备用出口接力成功
    seen: list[str | None] = []

    def fake_outlet_switch(config, context, logger, proxy):
        seen.append(proxy)
        if proxy == "socks5://127.0.0.1:41080":
            raise jm.JmProxyError("primary down")
        return jm.RunResult(success=True, message="ok")

    monkeypatch.setattr(jm, "_attempt_via_outlet", fake_outlet_switch)
    res = jm._attempt_once(
        {"proxy": "socks5://127.0.0.1:41080,socks5://127.0.0.1:41081"},
        None,
        logging.getLogger("t"),
    )
    assert res.success is True
    assert seen == ["socks5://127.0.0.1:41080", "socks5://127.0.0.1:41081"]

    # 2) 单出口 0-clearance 熔断:max_retries=3 但第 1 轮即触发熔断,绝不跑第 2、3 轮
    calls = 0

    def fake_burned(config, context, logger, proxy):
        nonlocal calls
        calls += 1
        raise jm.JmCloudflareBlocked("blocked", zero_clearance=True)

    monkeypatch.setattr(jm, "_attempt_via_outlet", fake_burned)
    from types import SimpleNamespace
    ctx = SimpleNamespace(
        logger=logging.getLogger("t"), run_id=1, instance_id=1,
        trigger_type="manual", timeout_sec=600, data_dir="",
    )
    out = jm.run(
        {"username": "u", "password": "p", "proxy": "socks5://127.0.0.1:41080", "max_retries": 3},
        ctx,
    )
    assert out.success is False
    assert calls == 1
    assert out.data.get("burned_outlets") == ["socks5://127.0.0.1:41080"]


def test_cdp_adapter_normalizes_cookies_and_executes_parameterized_js():
    """_CdpDriverAdapter 规范化 mycdp Cookie 对象、支持带参数 JS 包装及优雅关库。"""
    jm = load_jm_module()
    from types import SimpleNamespace

    eval_scripts: list[str] = []
    quit_called = []

    class FakeSb:
        driver = SimpleNamespace()
        def get_page_source(self, include_shadow_dom=False): return "<html>ok</html>"
        def get_title(self): return None
        def get_current_url(self): return "https://18comic.vip/"
        def get_all_cookies(self):
            return [SimpleNamespace(name="cf_clearance", value="abc123", domain=".18comic.vip", path="/")]
        def evaluate(self, expr):
            eval_scripts.append(expr)
            return "OK"
        def open(self, url): pass
        def solve_captcha(self): return True
        def quit(self): quit_called.append(True)

    adapter = jm._CdpDriverAdapter(FakeSb(), logging.getLogger("t"))
    assert adapter.is_cdp_mode is True
    assert adapter.title == ""
    assert jm._get_cf_clearance(adapter) == "abc123"
    assert adapter.execute_script("return arguments[0];", "hello") == "OK"
    assert '"hello"' in eval_scripts[-1]
    adapter.quit()
    assert quit_called == [True]


def test_prepare_profile_dir_cleans_stale_locks(tmp_path):
    """持久化 Profile 启动前清理残留锁文件(SingletonLock 等)但保留 Cookies。"""
    jm = load_jm_module()
    from types import SimpleNamespace
    prof = tmp_path / "chrome_profile"
    (prof / "Default").mkdir(parents=True)
    lock = prof / "SingletonLock"
    lock.write_text("stale", encoding="utf-8")
    ck = prof / "Default" / "Cookies"
    ck.write_bytes(b"sqlite-data")

    ctx = SimpleNamespace(data_dir=str(tmp_path))
    got = jm._prepare_profile_dir(ctx, True, logging.getLogger("t"))
    assert got == str(prof)
    assert not lock.exists()
    assert ck.exists()


def test_genuine_click_skips_uc_click_when_element_invisible():
    """不可见按钮(如 modal 内的 .login_submit)直接秒切 JS click,不触发 7 秒 uc_click 等待。"""
    jm = load_jm_module()
    uc_called = []
    js_clicked = []

    class FastDriver:
        def uc_click(self, sel):
            uc_called.append(sel)

        def execute_script(self, script, *args):
            if "getComputedStyle" in script:
                return False
            if "el.click()" in script:
                js_clicked.append(args)
                return True
            return None

    ok = jm._genuine_click(FastDriver(), ".login_submit", "登录按钮", logging.getLogger("t"))
    assert ok is True
    assert uc_called == []
    assert js_clicked == [(".login_submit",)]


# ---- 静态守护:不得调用未定义的模块私有函数(py_compile 查不出这类错) ----

def _collect_defined_names(tree) -> set[str]:
    """收集模块里"任何位置"定义的名字:函数(含嵌套)、类、模块级赋值、import。"""
    import ast

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    names.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, (ast.arg,)):
            names.add(node.arg)
    return names


def test_no_call_to_undefined_private_helper():
    """调用 ``_foo(...)`` 时 ``_foo`` 必须真的有定义。

    2026-08-19 真机 NameError:批量替换 ``_solve_cf_challenge`` 时,替换区间取到
    ``_open_browser_pass_cf`` 为止,把夹在两者之间的 ``_log_click_capability``
    一起删掉了。``py_compile`` 通过(NameError 是运行时的)、单元测试也没覆盖
    需要真浏览器的 ``_open_browser_pass_cf`` → 一路部署到生产才在预检里炸出来。
    这条静态检查专门兜住这类"删掉了还在调用"的错。
    """
    import ast

    for main_py in sorted((ROOT / "scripts").glob("*/main.py")):
        tree = ast.parse(main_py.read_text(encoding="utf-8"))
        defined = _collect_defined_names(tree)
        missing = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id.startswith("_")
                and node.func.id not in defined
            ):
                missing.add(node.func.id)
        assert not missing, f"{main_py.name} 调用了未定义的私有函数: {sorted(missing)}"


# ---- v1.10.0: 根治持久化会话停在首页找不到 .login-bouns 及弹窗动态加载/原生 XHR 保底 ----

def test_v110_reuse_session_navigates_to_user_page_instead_of_staying_on_home(monkeypatch):
    """复现 2026-12-04~12-11 连续 8 天生产故障:首页含 data-dailyid='75' 但无 .login-bouns,必须导航到 /user/。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)

    class SessionReuseDriver:
        def __init__(self):
            self.current_url = jm.HOME_URL
            self.navigated: list[str] = []

        @property
        def page_source(self):
            if "/user" in self.current_url:
                return '<html><body><a data-dailyid="75">簽到</a><div id="bouns-popup"><button class="login-bouns">立即簽到</button></div>' + ("u" * 6000) + "</body></html>"
            # 模拟真实首页:含 data-dailyid="75",但初始 DOM 不含 .login-bouns
            return '<html><body><a data-dailyid="75">每日簽到</a>' + ("h" * 540000) + "</body></html>"

        @property
        def title(self):
            return "禁漫天堂"

        def get_cookies(self):
            return [{"name": "remember", "value": "tok"}, {"name": "cf_clearance", "value": "cf"}]

        def default_get(self, url):
            self.navigated.append(url)
            self.current_url = url

    drv = SessionReuseDriver()
    daily_id = jm._try_reuse_existing_session(drv, logging.getLogger("t"))
    assert daily_id == "75"
    assert jm.USER_URL in drv.navigated
    assert drv.current_url == jm.USER_URL


def test_v110_genuine_sign_preserves_popup_and_supports_native_xhr_fallback(monkeypatch):
    """当首页保底页面无 .login-bouns 时,不误锁 #bouns-popup,先试点击 [data-dailyid],再走真浏览器同源原生 XHR 保底。"""
    jm = load_jm_module()
    monkeypatch.setattr(jm.time, "sleep", lambda _s: None)
    preserve_args: list[object] = []

    orig_dismiss = jm._dismiss_overlays

    def spy_dismiss(driver, logger, preserve_selector=None):
        preserve_args.append(preserve_selector)
        return orig_dismiss(driver, logger, preserve_selector=preserve_selector)

    monkeypatch.setattr(jm, "_dismiss_overlays", spy_dismiss)

    class HomeFallbackDriver:
        current_url = jm.HOME_URL
        title = "禁漫天堂"
        page_source = "<html>" + ("x" * 10000) + "</html>"

        def find_elements(self, _by, _sel):
            return []

        def find_element(self, _by, sel):
            raise LookupError(f"Element not found: {sel}")

        def execute_script(self, script, *args):
            if "new XMLHttpRequest()" in script:
                return {"ok": True, "status": 200, "body": '{"msg":"您已經完成每日簽到,獲得 [JCoin:30]"}'}
            return None

    res = jm._genuine_sign(HomeFallbackDriver(), "75", logging.getLogger("t"), recheck_url=jm.HOME_URL)
    assert res["category"] == "signed_now"
    assert res["via_fallback"] == "native_xhr"
    # 任何一次浮层清理都必须保护 #bouns-popup,不得出现 preserve_selector=None
    assert all(p == jm.SEL_SIGN_POPUP for p in preserve_args)


def test_v110_error_screenshots_rolling_cleanup_and_structured_diag(tmp_path):
    """故障截图自动按上限 15 张滚动清理,且异常 to_data() 自动携带 stage 与 suggestion。"""
    jm = load_jm_module()
    from types import SimpleNamespace

    for i in range(18):
        p = tmp_path / f"cf_error_{1000 + i}.png"
        p.write_bytes(b"png")

    class FakeShotDriver:
        def save_screenshot(self, path):
            Path(path).write_bytes(b"new-png")

    ctx = SimpleNamespace(data_dir=str(tmp_path))
    saved_name = jm._try_save_error_screenshot(FakeShotDriver(), ctx, logging.getLogger("t"), prefix="sign_error")
    assert saved_name is not None and saved_name.startswith("sign_error_")
    remaining = [*tmp_path.glob("cf_error_*.png"), *tmp_path.glob("sign_error_*.png")]
    assert len(remaining) <= jm.SCREENSHOT_MAX_COUNT

    err = jm.JmSignEndpointError("点击签到按钮失败")
    diag = err.to_data()
    assert diag["error_class"] == "JmSignEndpointError"
    assert diag["stage"] == "click_sign"
    assert isinstance(diag["suggestion"], str) and len(diag["suggestion"]) > 5

"""公测版业务流程。复用原脚本的 ADB、全局锁、模拟器生命周期和诊断边界。"""

# Chinese UI/error copy is intentionally preserved verbatim.
# ruff: noqa: RUF001

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from helpers.beta_ui import (
    ACTIVITY,
    PACKAGE,
    VERSION,
    VERSION_CODE,
    BetaError,
    HumanVerificationRequired,
    Surface,
    UiChanged,
    parse_ui,
)
from helpers.emulator_lifecycle import LOCK_PATH, ExclusiveFileLock
from helpers.failure_evidence import FailureEvidence
from helpers.slider_runtime import SliderHandler

BINDING_PATH = "/data/local/tmp/.dmgongheguo-beta-binding-v1.json"
XML_PREFIX = "/data/local/tmp/.dmgongheguo-beta-ui"
SCRIPT_VERSION = "1.3.1"


def account_digest(account: str) -> str:
    return hashlib.sha256(("dmg-beta-account-v1\0" + account).encode()).hexdigest()


def normalized_account(config: dict) -> str:
    account = str(config.get("account") or "").strip().lower()
    if not (re.fullmatch(r"[a-z0-9._-]+@[a-z0-9.-]+", account)
            or re.fullmatch(r"\d{7,15}", account)):
        raise BetaError("公测版需要有效的邮箱或手机号账号")
    return account


def validate_credentials(account: str, password: str):
    if not password or len(password) > 160 or not re.fullmatch(r"[A-Za-z0-9@.\-]+", password):
        raise BetaError("自动登录需要密码；安全输入器目前支持字母、数字以及 @ . -")
    if not re.fullmatch(r"[A-Za-z0-9@.\-]+", account):
        raise BetaError("当前安全输入器不支持该账号中的特殊字符")


def bounded(config: dict, name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(config.get(name, default))
    except (TypeError, ValueError) as exc:
        raise BetaError(f"{name} 必须是整数") from exc
    if not low <= value <= high:
        raise BetaError(f"{name} 超出允许范围")
    return value


def check_environment(adb) -> dict:
    state = adb.run("get-state").stdout.strip()
    boot = adb.run("shell", "getprop", "sys.boot_completed").stdout.strip()
    size = re.findall(r"(?:Physical|Override) size:\s*(\d+x\d+)", adb.run("shell", "wm", "size").stdout)
    density = re.findall(r"(?:Physical|Override) density:\s*(\d+)", adb.run("shell", "wm", "density").stdout)
    api = adb.run("shell", "getprop", "ro.build.version.sdk").stdout.strip()
    package = adb.run("shell", "dumpsys", "package", PACKAGE, timeout=35).stdout
    versions = set(re.findall(r"^\s*versionName=([^\s]+)", package, re.MULTILINE))
    codes = set(re.findall(r"^\s*versionCode=(\d+)", package, re.MULTILINE))
    if versions != {VERSION} or codes != {VERSION_CODE}:
        raise BetaError("未安装已核验的动漫共和国公测版 1.0.8 (109)；不会回退操作正式版")
    if state != "device" or boot != "1" or size[-1:] != ["720x1280"] or density[-1:] != ["320"] or api != "34":
        raise BetaError("公测版环境合同不匹配：需要 emulator-6554、API 34、720×1280@320")
    return {"package": PACKAGE, "version": VERSION, "version_code": int(VERSION_CODE),
            "serial": adb.serial, "size": "720x1280", "density": 320, "api": 34}


class BetaDriver:
    def __init__(self, adb, diagnostics=None, *, timeout: int = 120, slider=None):
        self.adb = adb
        self.diagnostics = diagnostics
        self.timeout = timeout
        self.login_submitted = False
        self.checkin_dispatched = False
        self.slider = slider
        self.captcha_interventions = 0

    def resolve_captcha(self):
        if self.slider is None:
            raise HumanVerificationRequired("公测版要求滑块安全验证；此诊断入口未启用自动求解，旧算术 OCR 不适用")
        self.captcha_interventions += 1
        if self.captcha_interventions > 3:
            raise HumanVerificationRequired("公测版验证弹窗反复出现，已停止；不会重复提交登录或签到")
        self.slider.handle(self)

    def read(self) -> Surface:
        path = f"{XML_PREFIX}.{os.getpid()}.{os.urandom(12).hex()}.xml"
        result = Surface(proof="dump_failed")
        try:
            dumped = self.adb.run("shell", "uiautomator", "dump", path, timeout=25, check=False, sensitive=True)
            confirmed = re.search(r"UI (?:hierchary|hierarchy) dumped to:\s*" + re.escape(path) + r"(?:\s|$)", dumped.stdout)
            if dumped.returncode or not confirmed or "ERROR:" in dumped.stdout + dumped.stderr:
                return result
            private = self.adb.run("shell", "chmod", "600", path, timeout=8, check=False, sensitive=True)
            if private.returncode:
                return Surface(proof="xml_permissions_unconfirmed")
            source = self.adb.run("shell", "cat", path, timeout=15, check=False, sensitive=True)
            if source.returncode:
                return Surface(proof="read_failed")
            result = parse_ui(source.stdout)
            if self.diagnostics:
                self.diagnostics.hierarchy(source.stdout)
                self.diagnostics.observe("semantic", result.summary())
            return result
        except RuntimeError:
            # A transient ADB capture failure provides no authority to tap. Let
            # bounded navigation wait/re-read; never substitute a previous tree.
            return Surface(proof="adb_capture_failed")
        finally:
            try:
                self.adb.run("shell", "rm", "-f", path, timeout=8, check=False, sensitive=True)
            except RuntimeError:
                self.adb.logger.warning("公测版临时语义文件清理未确认")

    def launch(self, *, force: bool = False):
        command = ["shell", "am", "start"]
        if force:
            command.append("-S")
        self.adb.run(*command, "--user", "current", "-n", f"{PACKAGE}/{ACTIVITY}", timeout=30)

    def tap(self, action: str, states: set[str]) -> Surface:
        # Read again immediately before dispatch: no target from an earlier frame.
        current = self.read()
        if current.name not in states or action not in current.actions:
            raise UiChanged(f"公测版控件已变化，未执行操作 action={action} surface={current.name}")
        if time.monotonic() - current.captured_at > 3:
            raise UiChanged("公测版语义证据过期，未执行点击")
        if action == "submit_signin":
            if self.checkin_dispatched:
                raise BetaError("本轮已发出签到动作，禁止重复点击")
            self.checkin_dispatched = True
            if self.diagnostics:
                self.diagnostics.click_state = "dispatch_started"
                self.diagnostics.stage("checkin_dispatch")
        if action == "submit_login":
            if self.login_submitted:
                raise BetaError("本轮已提交登录，禁止重复提交")
            self.login_submitted = True
        self.adb.tap(*current.actions[action].center)
        if action == "submit_signin" and self.diagnostics:
            self.diagnostics.click_state = "command_returned"
            self.diagnostics.stage("checkin_verify")
        return current

    def navigate(self, destination: str) -> Surface:
        if destination not in {"my", "task", "login"}:
            raise ValueError("unsupported destination")
        expected = {
            "my": {"my_logged_in", "my_logged_out"},
            "task": {"task", "task_ready", "task_signed"},
            "login": {"login_form"},
        }[destination]
        deadline = time.monotonic() + self.timeout
        transitions = 0
        last = Surface()
        logged = ""
        while time.monotonic() < deadline:
            last = self.read()
            if last.name != logged:
                self.adb.logger.info("公测版导航 destination=%s surface=%s proof=%s", destination, last.name, last.proof)
                logged = last.name
            if last.name in expected:
                return last
            if last.name == "captcha":
                self.resolve_captcha()
                continue
            if transitions >= 10:
                raise BetaError("公测版导航超过安全重试上限")
            action = None
            if last.name == "welcome":
                action = "start"
            elif last.name == "announcement":
                action = "close_announcement"
            elif last.name == "login_required" and destination == "login":
                action = "confirm_login"
            elif last.name == "my_logged_out" and destination == "login":
                action = "open_login"
            elif last.name == "login_form":
                # Only the known auth form may be left with BACK; never unknown UI.
                self.adb.key("4")
                transitions += 1
                time.sleep(1)
                continue
            elif last.name in {"sign_ready", "sign_signed", "sign_dialog"}:
                action = "close_signin"
            elif last.name in {"root", "my_logged_in", "my_logged_out", "task", "task_ready", "task_signed"}:
                action = "nav_任务" if destination == "task" else "nav_我的"
            if action:
                if transitions >= 10:
                    raise BetaError("公测版导航超过安全重试上限")
                if action in last.actions:
                    try:
                        self.tap(action, {last.name})
                    except UiChanged:
                        # A delayed announcement / temporary null root appeared
                        # between the two reads. No tap occurred: replan from fresh UI.
                        time.sleep(1)
                        continue
                    transitions += 1
            time.sleep(1)
        raise BetaError(f"公测版导航超时 destination={destination} surface={last.name} proof={last.proof}")

    def login(self, account: str, password: str) -> Surface:
        validate_credentials(account, password)
        self.navigate("login")
        if self.diagnostics:
            self.diagnostics.credentials(True)
        for action, value in (("input_account", account), ("input_password", password)):
            self.tap(action, {"login_form"})
            self.adb.select_all()
            self.adb.type_text(value)
        keyboard = self.adb.run("shell", "dumpsys", "input_method", timeout=15, sensitive=True).stdout
        if re.search(r"(?:mInputShown|isInputViewShown)=true", keyboard):
            self.adb.key("4")
        self.tap("submit_login", {"login_form"})
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            current = self.read()
            if current.name == "captcha":
                self.resolve_captcha()
                deadline = max(deadline, time.monotonic() + 25)
                continue
            if current.name in {"root", "my_logged_in", "task", "task_ready", "task_signed"}:
                profile = self.navigate("my")
                if profile.name == "my_logged_in" and profile.identity:
                    if self.diagnostics:
                        self.diagnostics.credentials(False)
                    return profile
                raise BetaError("公测版登录未取得可核验身份，未执行签到")
            time.sleep(1)
        raise BetaError("公测版登录未确认成功；不会再次提交或执行签到")

    def checkin(self) -> dict:
        self.navigate("task")
        deadline = time.monotonic() + 45
        signed_count = 0
        ready_since = None
        opened = False
        while time.monotonic() < deadline:
            current = self.read()
            if current.name == "captcha":
                self.resolve_captcha()
                ready_since = None
                signed_count = 0
                deadline = max(deadline, time.monotonic() + 20)
                continue
            if current.name in {"task_signed", "sign_signed"}:
                signed_count += 1
                if signed_count >= 2:
                    return {"checked_in": True, "already_checked_in": True, "checkin_proof": current.proof}
            else:
                signed_count = 0
            if current.name == "task_ready" and not opened:
                self.tap("open_signin", {"task_ready"})
                opened = True
            elif current.name == "sign_ready":
                ready_since = ready_since if ready_since is not None else time.monotonic()
                if time.monotonic() - ready_since >= 5:
                    self.tap("submit_signin", {"sign_ready"})
                    return self.wait_checkin()
            else:
                ready_since = None
            if current.name in {"login_required", "login_form", "my_logged_out"}:
                raise BetaError("公测版签到前会话失效或要求验证，未发出签到动作")
            time.sleep(1)
        raise BetaError("公测版缺少稳定的今日签到状态，未点击签到；金币余额/历史勾选不是证明")

    def wait_checkin(self) -> dict:
        deadline = time.monotonic() + 60
        signed_count = 0
        while time.monotonic() < deadline:
            current = self.read()
            if current.name == "captcha":
                self.resolve_captcha()
                signed_count = 0
                deadline = max(deadline, time.monotonic() + 20)
                continue
            signed_count = signed_count + 1 if current.name in {"task_signed", "sign_signed"} else 0
            if signed_count >= 2:
                return {"checked_in": True, "already_checked_in": False, "checkin_proof": current.proof}
            if current.name in {"login_form", "login_required", "my_logged_out"}:
                break
            time.sleep(1)
        raise BetaError("公测版签到动作已发出，但未确认今日已签；不重复点击、不点击翻倍广告")


def read_binding(adb) -> dict | None:
    # A separate file/package/schema prevents reuse of the legacy nickname bitmap.
    link = adb.run("shell", "test", "-L", BINDING_PATH, check=False, sensitive=True)
    if link.returncode == 0:
        raise BetaError("公测版账户绑定路径不能是符号链接")
    result = adb.run("shell", "cat", BINDING_PATH, check=False, sensitive=True)
    if result.returncode:
        if "no such file" in (result.stderr + result.stdout).lower():
            return None
        raise BetaError("读取公测版账户绑定失败")
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise BetaError("公测版账户绑定损坏，拒绝覆盖") from exc
    if not isinstance(value, dict):
        raise BetaError("公测版账户绑定格式错误")
    return value


def validate_binding(binding: dict, avd: str):
    if binding.get("schema") != 1 or binding.get("package") != PACKAGE or binding.get("avd_name") != avd:
        raise BetaError("公测版账户绑定与 App/AVD 不一致，未清理数据或签到")
    for key in ("account_sha256", "identity_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(binding.get(key, ""))):
            raise BetaError("公测版绑定缺少身份哈希")


def verify_identity(binding: dict, profile: Surface):
    if profile.name != "my_logged_in" or not profile.identity or profile.identity != binding.get("identity_sha256"):
        raise BetaError("公测版当前身份与绑定不一致；未执行签到或清理数据")


def write_binding(adb, folder: Path, binding: dict):
    folder.mkdir(parents=True, exist_ok=True)
    remote = BINDING_PATH + "." + os.urandom(12).hex() + ".tmp"
    descriptor, local = tempfile.mkstemp(prefix="beta-binding-", suffix=".json", dir=folder)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(binding, stream)
        adb.run("push", local, remote, sensitive=True)
        adb.run("shell", "chmod", "600", remote, sensitive=True)
        if adb.run("shell", "test", "-L", BINDING_PATH, check=False, sensitive=True).returncode == 0:
            raise BetaError("公测版绑定路径变成符号链接，拒绝覆盖")
        adb.run("shell", "mv", remote, BINDING_PATH, sensitive=True)
        if read_binding(adb) != binding:
            raise BetaError("公测版绑定写入后复核失败")
    finally:
        Path(local).unlink(missing_ok=True)
        try:
            adb.run("shell", "rm", "-f", remote, check=False, sensitive=True)
        except RuntimeError:
            adb.logger.warning("公测版绑定临时文件清理未确认")


def run_beta(config, context, *, adb_factory, result_type, lifecycle_factory, signal_guard):
    logger = context.logger
    if context.run_id == 0 and context.instance_id == 0:
        return result_type(True, "dry-run OK", {"app_variant": "beta"})
    lifecycle = None
    diagnostics = FailureEvidence(context, logger, package=PACKAGE, version=SCRIPT_VERSION, redaction_profile="beta")
    adb = None
    result = None
    slider = None
    try:
        account = normalized_account(config)
        delay = bounded(config, "random_delay_sec", 0, 0, 1800)
        trigger_type = str(getattr(context, "trigger_type", "scheduled") or "scheduled")
        if trigger_type == "manual" and delay > 0:
            logger.info("trigger_type=manual，跳过随机延迟(%ss)", delay)
            delay = 0
        if delay:
            import random

            remaining = random.randint(0, delay)
            while remaining > 0:
                step = min(30, remaining)
                time.sleep(step)
                remaining -= step
        adb_path = str(config.get("adb_path") or "/opt/android-sdk/platform-tools/adb")
        adb = adb_factory(adb_path, str(config.get("adb_serial") or "emulator-6554"), logger)
        adb.evidence = diagnostics
        # No legacy OCR installation: the beta UI is semantic, and its challenge is a slider.
        configured_python = config.get("ocr_python")
        existing_python = Path(context.data_dir) / ".ocr-venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        diagnostics.python = Path(configured_python) if configured_python else (existing_python if existing_python.is_file() else Path(sys.executable))
        lifecycle, lock_timeout = lifecycle_factory(config, adb_path, adb.serial, logger)
        slider = SliderHandler(config, context)
        driver = BetaDriver(adb, diagnostics, timeout=bounded(config, "app_ready_timeout_sec", 240, 30, 480), slider=slider)
        recovery_budget = [1]

        def navigation(action, binding=None):
            try:
                return action()
            except HumanVerificationRequired:
                raise
            except BetaError as exc:
                if recovery_budget[0] <= 0:
                    raise
                diagnostics.capture("recovery", exc, adb=adb)
                recovery_budget[0] -= 1
                driver.launch(force=True)
                if binding is not None:
                    verify_identity(binding, driver.navigate("my"))
                return action()

        with signal_guard(), ExclusiveFileLock(LOCK_PATH, lock_timeout, logger):
            ready = False
            try:
                diagnostics.cleanup()
                diagnostics.stage("emulator_start")
                lifecycle.ensure_ready()
                ready = True
                diagnostics.stage("environment_check")
                environment = check_environment(adb)
                binding = read_binding(adb)
                if binding is not None:
                    validate_binding(binding, lifecycle.avd_name)
                diagnostics.stage("app_start")
                # Native beta startup is cheap: refresh in-memory day/session state
                # even when reusing a running local AVD. This does not clear app data.
                driver.launch(force=True)
                profile = navigation(lambda: driver.navigate("my"))
                rebound = bool(binding and binding["account_sha256"] != account_digest(account))
                if rebound:
                    if not config.get("auto_rebind_account", True) or not config.get("password"):
                        raise BetaError("公测版账号变化；需要允许换绑并配置密码")
                    validate_credentials(account, str(config["password"]))
                    if profile.name == "my_logged_in":
                        verify_identity(binding, profile)
                    adb.run("shell", "am", "force-stop", PACKAGE, sensitive=True)
                    cleared = adb.run("shell", "pm", "clear", "--user", "current", PACKAGE, timeout=45, sensitive=True)
                    if cleared.stdout.strip() != "Success":
                        raise BetaError("公测版换绑清理未确认，已停止")
                    adb.run("shell", "rm", "-f", BINDING_PATH, sensitive=True)
                    binding = None
                    driver.launch(force=True)
                    profile = driver.navigate("my")
                    if profile.name != "my_logged_out":
                        raise BetaError("公测版换绑后未确认未登录状态")
                already_logged_in = profile.name == "my_logged_in"
                if already_logged_in:
                    if binding is None:
                        raise BetaError("公测版已登录但无独立账户绑定；不会套用正式版绑定或替未知账户签到")
                    verify_identity(binding, profile)
                else:
                    diagnostics.stage("login")
                    profile = driver.login(account, str(config.get("password") or ""))
                    binding = {"schema": 1, "package": PACKAGE, "avd_name": lifecycle.avd_name,
                               "account_sha256": account_digest(account), "identity_sha256": profile.identity}
                    write_binding(adb, Path(context.data_dir), binding)
                diagnostics.stage("task_navigation")
                navigation(lambda: driver.navigate("task"), binding)
                diagnostics.stage("checkin_prepare")
                checked = driver.checkin()
                result = result_type(True, "动漫共和国公测版今日已签到" if checked["already_checked_in"] else "动漫共和国公测版签到成功", {
                    "action": "daily_checkin", "app_variant": "beta", "environment": environment,
                    "account_binding_verified": True, "account_rebound": rebound,
                    "already_logged_in": already_logged_in, "slider": slider.report(), **checked,
                })
            except BaseException as exc:
                diagnostics.capture("failure", exc, adb=adb if ready else None, fast=isinstance(exc, (SystemExit, KeyboardInterrupt)))
                raise
            finally:
                if ready or lifecycle.started_by_run:
                    lifecycle.stop()
        result.data["emulator"] = lifecycle.report()
        if diagnostics.bundles:
            result.data["diagnostics"] = diagnostics.bundles
        return result
    except Exception as exc:
        diagnostics.capture("failure", exc)
        logger.error("公测版执行停止 error_class=%s", type(exc).__name__)
        # Unknown exceptions/ADB output must not leak credential-bearing UI strings.
        message = str(exc) if isinstance(exc, BetaError) else f"公测版执行失败：{type(exc).__name__}"
        return result_type(False, message, {
            "action": "daily_checkin", "app_variant": "beta", "error_class": type(exc).__name__,
            "needs_user_action": isinstance(exc, HumanVerificationRequired),
            "slider": slider.report() if slider else {},
            "checkin_click_state": diagnostics.click_state, "diagnostics": diagnostics.bundles,
            "emulator": lifecycle.report() if lifecycle else {},
        })

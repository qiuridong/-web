"""Beta UI: captured native fixtures + explicitly synthetic authenticated states."""

from __future__ import annotations

import logging
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tests.test_dmgongheguo import load_main

load_main()  # Adds the script root to sys.path, just like the sandbox loader.
from helpers import beta_app as app  # noqa: E402
from helpers import beta_ui as ui  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures/dmgongheguo_beta"


def fixture(name):
    return (FIXTURES / name).read_text("utf-8")


def parsed_root(name):
    root = ET.fromstring(fixture(name))
    return root, {child: parent for parent in root.iter() for child in parent}


@pytest.mark.parametrize("name,surface,action", [
    ("welcome.xml", "welcome", "start"),
    ("announcement.xml", "announcement", "close_announcement"),
    ("my-logged-out.xml", "my_logged_out", "open_login"),
    ("login-empty.xml", "login_form", "input_account"),
    ("task-pending.xml", "task_ready", "open_signin"),
    ("login-required.xml", "login_required", "confirm_login"),
])
def test_captured_beta_surfaces(name, surface, action):
    result = ui.parse_ui(fixture(name))
    assert result.name == surface
    assert action in result.actions
    assert "submit_signin" not in result.actions


def test_blank_login_submit_is_disabled_and_does_not_use_parent_click():
    result = ui.parse_ui(fixture("login-empty.xml"))
    assert "submit_login" not in result.actions
    assert result.actions["input_account"].center == (360, 445)
    assert result.actions["input_password"].center == (328, 557)


def synthetic_profile(name="Example nickname"):
    root, parents = parsed_root("my-logged-out.xml")
    label = next(n for n in root.iter("node") if n.get("text") == "未登录")
    label.set("text", name)
    # Source-confirmed logged-in profile header disables the open-login container.
    ancestor = parents[label]
    while ancestor.get("clickable") != "true":
        ancestor = parents[ancestor]
    ancestor.set("clickable", "false")
    return ET.tostring(root, encoding="unicode")


def test_profile_identity_hash_is_new_and_private():
    first = ui.parse_ui(synthetic_profile("Example nickname"))
    other = ui.parse_ui(synthetic_profile("Another nickname"))
    assert first.name == "my_logged_in"
    assert first.identity != other.identity
    assert first.identity == ui.identity_hash("Example nickname")
    assert "nickname" not in str(first.summary())
    assert "open_login" not in first.actions


def synthetic_signed_today():
    root, parents = parsed_root("task-pending.xml")
    today = next(n for n in root.iter("node") if n.get("text") == "今天")
    cell = parents[today]
    cell.set("clickable", "false")
    next(n for n in cell.iter("node") if n.get("text", "").startswith("+")).set("text", "已签")
    return ET.tostring(root, encoding="unicode")


def test_only_today_cell_can_prove_signed():
    assert ui.parse_ui(synthetic_signed_today()).name == "task_signed"
    root, parents = parsed_root("task-pending.xml")
    day = next(n for n in root.iter("node") if n.get("text") == "第2天")
    cell = parents[day]
    next(n for n in cell.iter("node") if n.get("text", "").startswith("+")).set("text", "已签")
    result = ui.parse_ui(ET.tostring(root, encoding="unicode"))
    assert result.name == "task_ready"
    assert result.proof == "beta_today_cell_open_dialog"


def test_balance_and_disabled_today_alone_never_prove_signed():
    root, parents = parsed_root("task-pending.xml")
    today = next(n for n in root.iter("node") if n.get("text") == "今天")
    parents[today].set("clickable", "false")
    assert ui.parse_ui(ET.tostring(root, encoding="unicode")).name == "task"
    today.set("text", "第1天")
    assert ui.parse_ui(ET.tostring(root, encoding="unicode")).name == "task"


def synthetic_dialog(state="ready"):
    # Labels are from APK 1.0.8's SignInDialog, not a claimed live signed screenshot.
    root = ET.Element("hierarchy")
    frame = ET.SubElement(root, "node", {"package": ui.PACKAGE, "bounds": "[0,0][720,1280]"})
    def node(parent, text, box, **kwargs):
        return ET.SubElement(parent, "node", {"package": ui.PACKAGE, "text": text, "bounds": box, "enabled": "true", **kwargs})
    node(frame, "每日签到赚金币", "[150,180][550,230]")
    node(frame, "累计签到", "[150,300][300,350]")
    node(frame, "已签到", "[100,400][140,440]")  # Historical calendar icon must not succeed.
    button = node(frame, "", "[100,900][620,996]", clickable="true")
    if state == "ready":
        node(button, "签到领金币", "[250,920][470,965]")
    elif state == "signed":
        button.set("enabled", "false")
        node(button, "今日已签到", "[250,920][470,965]")
    else:
        button.set("enabled", "false")
        node(button, "正在签到中", "[250,920][470,965]")
    return ET.tostring(root, encoding="unicode")


@pytest.mark.parametrize("state,expected", [("ready", "sign_ready"), ("signed", "sign_signed"), ("pending", "sign_dialog")])
def test_synthetic_dialog_contract(state, expected):
    assert ui.parse_ui(synthetic_dialog(state)).name == expected


def test_slider_not_misclassified_as_old_math_captcha():
    source = f'<hierarchy><node package="{ui.PACKAGE}" text="安全验证"><node package="{ui.PACKAGE}" content-desc="滑块拼图" /></node></hierarchy>'
    assert ui.parse_ui(source).name == "captcha"


@pytest.mark.parametrize("source", ["", "<broken>", "x" * (512 * 1024 + 1)], ids=["empty", "malformed", "oversized"])
def test_bad_xml_is_fail_closed(source):
    assert ui.parse_ui(source).name == "unknown"


def test_beta_never_accepts_legacy_or_foreign_package():
    source = fixture("task-pending.xml").replace(ui.PACKAGE, "com.shizi.tool.p3")
    assert ui.parse_ui(source).proof == "wrong_package"


class Adb:
    logger = logging.getLogger("beta-test")
    serial = "emulator-6554"

    def __init__(self):
        self.taps = []
        self.keys = []
        self.calls = []
        self.texts = []

    def tap(self, x, y):
        self.taps.append((x, y))

    def key(self, code):
        self.keys.append(code)

    def select_all(self):
        pass

    def type_text(self, value):
        self.texts.append(value)

    def run(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, "", "")


def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(app.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(app.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


def test_read_uses_unique_confirmed_xml_and_cleans_each_one():
    class DumpAdb(Adb):
        def run(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            if args[:3] == ("shell", "uiautomator", "dump"):
                return subprocess.CompletedProcess(args, 0, f"UI hierchary dumped to: {args[-1]}\n", "")
            return subprocess.CompletedProcess(args, 0, fixture("my-logged-out.xml") if args[1] == "cat" else "", "")
    adb = DumpAdb()
    driver = app.BetaDriver(adb)
    assert driver.read().name == driver.read().name == "my_logged_out"
    paths = [a[-1] for a, _ in adb.calls if a[:3] == ("shell", "uiautomator", "dump")]
    assert len(set(paths)) == 2
    assert all(("shell", "rm", "-f", path) in [a for a, _ in adb.calls] for path in paths)


def test_null_root_exit_zero_never_reads_old_file():
    adb = Adb()
    assert app.BetaDriver(adb).read().name == "unknown"
    assert not any(args[:2] == ("shell", "cat") for args, _ in adb.calls)


def test_adb_capture_timeout_cannot_reuse_old_targets(monkeypatch):
    adb = Adb()
    calls = []
    def run(*args, **kwargs):
        calls.append(args)
        if args[:3] == ("shell", "uiautomator", "dump"):
            raise RuntimeError("ADB timeout")
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(adb, "run", run)
    result = app.BetaDriver(adb).read()
    assert result.name == "unknown" and result.proof == "adb_capture_failed"
    assert not any(args[:2] == ("shell", "cat") for args in calls)
    assert calls[-1][:3] == ("shell", "rm", "-f")


def test_tap_rechecks_role_and_surface_before_dispatch(monkeypatch):
    adb = Adb()
    driver = app.BetaDriver(adb)
    monkeypatch.setattr(driver, "read", lambda: ui.parse_ui(fixture("login-empty.xml")))
    with pytest.raises(ui.BetaError):
        driver.tap("submit_signin", {"sign_ready"})
    assert adb.taps == []


def test_navigation_replans_if_preclick_read_changes(monkeypatch):
    clock(monkeypatch)
    adb = Adb()
    driver = app.BetaDriver(adb, timeout=10)
    root = ui.parse_ui(fixture("task-pending.xml"))
    target = ui.parse_ui(fixture("my-logged-out.xml"))
    frames = iter([root, ui.Surface(proof="dump_failed"), root, root, target])
    monkeypatch.setattr(driver, "read", lambda: next(frames))
    assert driver.navigate("my").name == "my_logged_out"
    assert adb.taps == [root.actions["nav_我的"].center]


def test_signin_dispatch_is_recorded_before_adb_failure(monkeypatch):
    from types import SimpleNamespace
    evidence = SimpleNamespace(click_state="not_attempted", stage=lambda _: None)
    adb = Adb()
    driver = app.BetaDriver(adb, evidence)
    monkeypatch.setattr(driver, "read", lambda: ui.parse_ui(synthetic_dialog()))
    def fail(*_):
        raise RuntimeError("transport lost")
    monkeypatch.setattr(adb, "tap", fail)
    with pytest.raises(RuntimeError):
        driver.tap("submit_signin", {"sign_ready"})
    assert driver.checkin_dispatched
    assert evidence.click_state == "dispatch_started"
    with pytest.raises(ui.BetaError):
        driver.tap("submit_signin", {"sign_ready"})


@pytest.mark.parametrize("success", [True, False])
def test_daily_checkin_exactly_once_and_requires_stable_post_state(monkeypatch, success):
    clock(monkeypatch)
    adb = Adb()
    driver = app.BetaDriver(adb)
    monkeypatch.setattr(driver, "navigate", lambda _: ui.parse_ui(fixture("task-pending.xml")))
    def read():
        if len(adb.taps) == 0:
            return ui.parse_ui(fixture("task-pending.xml"))
        if len(adb.taps) == 1:
            return ui.parse_ui(synthetic_dialog("ready"))
        return ui.parse_ui(synthetic_dialog("signed" if success else "pending"))
    monkeypatch.setattr(driver, "read", read)
    if success:
        result = driver.checkin()
        assert result["already_checked_in"] is False
        assert result["checkin_proof"] == "beta_dialog_today_signed"
    else:
        with pytest.raises(ui.BetaError, match="不重复"):
            driver.checkin()
    assert adb.taps == [(97, 347), (360, 948)]


def test_today_already_signed_is_idempotent(monkeypatch):
    clock(monkeypatch)
    adb = Adb()
    driver = app.BetaDriver(adb)
    monkeypatch.setattr(driver, "navigate", lambda _: None)
    monkeypatch.setattr(driver, "read", lambda: ui.parse_ui(synthetic_signed_today()))
    assert driver.checkin()["already_checked_in"] is True
    assert adb.taps == []


def test_binding_cannot_migrate_legacy_or_wrong_avd():
    binding = {"schema": 1, "package": "com.shizi.tool.p3", "avd_name": "poc34",
               "account_sha256": "a" * 64, "identity_sha256": "b" * 64}
    with pytest.raises(ui.BetaError):
        app.validate_binding(binding, "poc34")
    binding["package"] = ui.PACKAGE
    with pytest.raises(ui.BetaError):
        app.validate_binding(binding, "other-avd")


def test_beta_is_default_and_legacy_requires_explicit_choice(monkeypatch):
    from types import SimpleNamespace
    main = load_main()
    monkeypatch.setattr(app, "run_beta", lambda *_, **__: "beta")
    monkeypatch.setattr(main, "_run_legacy", lambda *_: "legacy")
    context = SimpleNamespace()
    assert main.run({}, context) == "beta"
    assert main.run({"app_variant": "legacy"}, context) == "legacy"
    assert main.run({"app_variant": "invalid"}, context).success is False


def test_login_submits_once_then_reports_new_slider_challenge(monkeypatch):
    clock(monkeypatch)
    adb = Adb()
    driver = app.BetaDriver(adb)
    monkeypatch.setattr(driver, "navigate", lambda _: ui.Surface("login_form"))
    root, parents = parsed_root("login-empty.xml")
    label = next(n for n in root.iter("node") if n.get("text") == "登录")
    parents[label].set("enabled", "true")
    filled = ET.tostring(root, encoding="unicode")
    monkeypatch.setattr(driver, "read", lambda: ui.Surface("captcha", "beta_slider_challenge")
                        if driver.login_submitted else ui.parse_ui(filled))
    with pytest.raises(ui.HumanVerificationRequired):
        driver.login("fixture@example.com", "Fixture-1")
    assert adb.texts == ["fixture@example.com", "Fixture-1"]
    assert driver.login_submitted
    assert len(adb.taps) == 3
    assert not driver.checkin_dispatched


@pytest.fixture
def beta_runtime(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    main = load_main()
    adb = Adb()
    events = []
    writes = []
    digest = app.account_digest("fixture@example.com")
    identity = ui.identity_hash("Test identity")
    state = SimpleNamespace(logged_in=True, binding={
        "schema": 1, "package": ui.PACKAGE, "avd_name": "poc34",
        "account_sha256": digest, "identity_sha256": identity,
    }, login_error=None, checkin_error=None)

    class Lifecycle:
        avd_name = "poc34"
        started_by_run = False
        def ensure_ready(self):
            events.append("ready")
        def stop(self):
            events.append("stopped")
        def report(self):
            return {"stopped": "stopped" in events}

    class Evidence:
        click_state = "not_attempted"
        def __init__(self, *_, **kwargs):
            assert kwargs["package"] == ui.PACKAGE
            assert kwargs["redaction_profile"] == "beta"
            self.bundles = []
        def cleanup(self):
            pass
        def stage(self, name):
            pass
        def capture(self, *_, **__):
            events.append("capture")

    class Driver:
        def __init__(self, *_args, **_kwargs):
            pass
        def launch(self, **kwargs):
            events.append("launch")
        def navigate(self, target):
            if target == "my":
                return ui.Surface("my_logged_in" if state.logged_in else "my_logged_out", identity=identity)
            return ui.Surface("task_ready")
        def login(self, account, password):
            events.append("login")
            if state.login_error:
                raise state.login_error
            state.logged_in = True
            return ui.Surface("my_logged_in", identity=identity)
        def checkin(self):
            events.append("checkin")
            if state.checkin_error:
                raise state.checkin_error
            return {"checked_in": True, "already_checked_in": False, "checkin_proof": "beta_dialog_today_signed"}

    monkeypatch.setattr(app, "BetaDriver", Driver)
    monkeypatch.setattr(app, "FailureEvidence", Evidence)
    monkeypatch.setattr(app, "ExclusiveFileLock", lambda *_: nullcontext())
    monkeypatch.setattr(app, "check_environment", lambda _: {"package": ui.PACKAGE, "version": "1.0.8"})
    monkeypatch.setattr(app, "read_binding", lambda _: state.binding)
    monkeypatch.setattr(app, "write_binding", lambda _adb, _folder, binding: writes.append(binding))
    def run(**extra):
        config = {"account": "fixture@example.com", "password": "Fixture-1", **extra}
        context = SimpleNamespace(logger=adb.logger, run_id=1, instance_id=1, data_dir=tmp_path)
        return app.run_beta(config, context, adb_factory=lambda *_: adb, result_type=main.RunResult,
                            lifecycle_factory=lambda *_: (Lifecycle(), 0), signal_guard=nullcontext)
    return SimpleNamespace(run=run, state=state, events=events, writes=writes, adb=adb)


def test_bound_beta_session_reuses_login_and_stops_emulator(beta_runtime):
    runtime = beta_runtime
    result = runtime.run()
    assert result.success
    assert result.data["app_variant"] == "beta"
    assert result.data["already_logged_in"]
    assert "login" not in runtime.events
    assert runtime.events[-1] == "stopped"
    assert runtime.writes == []


def test_new_beta_login_writes_only_separate_hashed_binding(beta_runtime):
    runtime = beta_runtime
    runtime.state.logged_in = False
    runtime.state.binding = None
    result = runtime.run()
    assert result.success and not result.data["already_logged_in"]
    assert len(runtime.writes) == 1
    assert runtime.writes[0]["package"] == ui.PACKAGE
    assert "fixture@example.com" not in str(runtime.writes)
    assert "Fixture-1" not in str(runtime.writes)
    assert app.BINDING_PATH != load_main().ACCOUNT_BINDING_PATH


def test_unbound_existing_beta_session_is_not_silently_adopted(beta_runtime):
    runtime = beta_runtime
    runtime.state.binding = None
    assert not runtime.run().success
    assert "checkin" not in runtime.events
    assert not runtime.writes
    assert runtime.events.count("stopped") == 1
    assert runtime.events.index("capture") < runtime.events.index("stopped")


def test_identity_mismatch_prevents_account_reset(beta_runtime):
    runtime = beta_runtime
    runtime.state.binding["account_sha256"] = "f" * 64
    runtime.state.binding["identity_sha256"] = "e" * 64
    assert not runtime.run().success
    assert not runtime.adb.calls
    assert "checkin" not in runtime.events


def test_invalid_replacement_password_prevents_destructive_reset(beta_runtime):
    runtime = beta_runtime
    runtime.state.binding["account_sha256"] = "f" * 64
    assert not runtime.run(password="unsupported!").success
    assert not runtime.adb.calls


def test_valid_account_rebind_only_clears_beta_not_legacy(beta_runtime, monkeypatch):
    runtime = beta_runtime
    runtime.state.binding["account_sha256"] = "f" * 64
    original = runtime.adb.run
    def run(*args, **kwargs):
        result = original(*args, **kwargs)
        if args[:3] == ("shell", "pm", "clear"):
            runtime.state.logged_in = False
            result.stdout = "Success\n"
        return result
    monkeypatch.setattr(runtime.adb, "run", run)
    result = runtime.run()
    assert result.success and result.data["account_rebound"]
    assert ("shell", "pm", "clear", "--user", "current", ui.PACKAGE) in [a for a, _ in runtime.adb.calls]
    assert "com.shizi.tool.p3" not in str(runtime.adb.calls)
    assert load_main().ACCOUNT_BINDING_PATH not in str(runtime.adb.calls)
    assert len(runtime.writes) == 1


@pytest.mark.parametrize("version,code,valid", [
    ("1.0.8", "109", True),
    ("1.0.0.8", "9", False),
    ("1.0.80", "109", False),
    ("1.0.8", "110", False),
    ("1.0.9", "110", False),
])
def test_beta_version_contract_is_exact(version, code, valid):
    class EnvAdb(Adb):
        def run(self, *args, **kwargs):
            values = {("get-state",): "device", ("shell", "getprop", "sys.boot_completed"): "1",
                      ("shell", "getprop", "ro.build.version.sdk"): "34",
                      ("shell", "wm", "size"): "Physical size: 720x1280",
                      ("shell", "wm", "density"): "Physical density: 320",
                      ("shell", "dumpsys", "package", ui.PACKAGE): f" versionName={version}\n versionCode={code} minSdk=27\n"}
            return subprocess.CompletedProcess(args, 0, values[args], "")
    if valid:
        assert app.check_environment(EnvAdb())["version_code"] == 109
    else:
        with pytest.raises(ui.BetaError, match="不会回退"):
            app.check_environment(EnvAdb())


def test_slider_error_is_actionable_and_always_stops(beta_runtime):
    runtime = beta_runtime
    runtime.state.logged_in = False
    runtime.state.login_error = ui.HumanVerificationRequired("manual verification needed")
    result = runtime.run()
    assert not result.success and result.data["needs_user_action"]
    assert "checkin" not in runtime.events
    assert runtime.events.count("stopped") == 1
    assert runtime.events.index("capture") < runtime.events.index("stopped")


def test_unknown_error_is_redacted_and_interrupt_still_cleans_up(beta_runtime, caplog):
    runtime = beta_runtime
    runtime.state.checkin_error = ValueError("SECRET-PASSWORD")
    result = runtime.run()
    assert not result.success
    assert "SECRET-PASSWORD" not in result.message + caplog.text
    runtime.events.clear()
    runtime.state.checkin_error = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        runtime.run()
    assert runtime.events[-1] == "stopped"


def test_beta_evidence_masks_new_profile_and_password_extent(tmp_path):
    import json
    import os
    from types import SimpleNamespace

    from helpers.failure_evidence import FailureEvidence

    from tests.test_dmg_failure_evidence import png_fixture

    image_python = os.environ.get("DMG_EVIDENCE_PYTHON")
    if not image_python:
        pytest.skip("set DMG_EVIDENCE_PYTHON to the existing Pillow runtime")
    evidence = FailureEvidence(SimpleNamespace(data_dir=tmp_path), logging.getLogger("beta-redaction"),
                               package=ui.PACKAGE, version="1.3.0", redaction_profile="beta")
    evidence.python = Path(image_python)
    evidence.frame(png_fixture())
    evidence.hierarchy(synthetic_profile("SecretNickname"))
    evidence.capture("failure", ui.BetaError("private error"))
    folder = Path(evidence.bundles[0]["path"])
    summary = json.loads((folder / "summary.json").read_text("utf-8"))
    assert summary["frames"][0]["redaction"] == "beta_status_profile_inputs_v1"
    assert b"SecretNickname" not in (folder / "last-confirmed-tree.xml").read_bytes()
    code = "from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.getpixel((250,254))==(0,0,0); assert im.getpixel((300,600))==(0,0,0); assert im.getpixel((630,1245))==(255,255,255); assert not im.info"
    result = subprocess.run([image_python, "-c", code, str(folder / "frame-0.png")], capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr

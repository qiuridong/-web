"""Native slider geometry, cancellation, bounded gestures and flow integration."""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_dmg_beta import Adb, clock, parsed_root, synthetic_dialog
from tests.test_dmgongheguo import load_main

load_main()
from helpers import beta_app as app  # noqa: E402
from helpers import beta_ui as ui  # noqa: E402
from helpers import slider_runtime as runtime  # noqa: E402


def geometry(offset=0):
    return ui.SliderGeometry(ui.Target((62, 410, 658, 708)), ui.Target((62 + offset, 500, 136 + offset, 574)),
                             ui.Target((82 + offset, 750, 104 + offset, 770)), ui.Target((62, 724, 658, 796)))


def slider_xml(phase="向右拖动滑块完成拼图", *, offset=0, containers=True):
    # Explicitly synthetic native hierarchy, based on APK layout, not a capture.
    import xml.etree.ElementTree as ET
    root = ET.Element("hierarchy")
    def node(parent, rect, **attrs):
        return ET.SubElement(parent, "node", {"package": ui.PACKAGE, "bounds": f"[{rect[0]},{rect[1]}][{rect[2]},{rect[3]}]",
                                              "enabled": "true", **attrs})
    frame = node(root, (0, 0, 720, 1280))
    node(frame, (280, 360, 440, 400), text="安全验证")
    g = geometry(offset)
    picture = node(frame, g.background.bounds) if containers else frame
    node(picture, g.piece.bounds, **{"content-desc": "滑块拼图"})
    track = node(frame, g.track.bounds) if containers else frame
    node(track, (180, 740, 540, 780), text=phase)
    node(track, g.thumb.bounds, **{"content-desc": "CaptchaIcon"})
    return ET.tostring(root, encoding="unicode")


@pytest.mark.parametrize("label,phase", [("向右拖动滑块完成拼图", "ready"), ("释放完成验证", "dragging"),
                                          ("验证中", "verifying"), ("验证失败", "failed"), ("验证通过", "verified")])
def test_native_geometry_and_phase(label, phase):
    result = ui.parse_ui(slider_xml(label))
    assert result.name == "captcha" and result.captcha_state == phase
    assert result.captcha_geometry == geometry()
    assert result.actions == {}


def test_missing_geometry_does_not_guess_old_coordinates():
    result = ui.parse_ui(slider_xml(containers=False))
    assert result.name == "captcha" and result.captcha_geometry is None
    assert not geometry(100).valid(initial=True)
    assert geometry(100).valid()


class VisionStub:
    def __init__(self):
        self.calls = []
        self.fail = None
        self.changed = False
    def prepare(self):
        pass
    def call(self, op, *_args):
        self.calls.append(op)
        if op == self.fail:
            raise runtime.stopped("low_confidence_or_ambiguous")
        if op == "inspect":
            return {"ok": True, "fingerprint": ("b" if self.changed and len(self.calls) == 2 else "a") * 64}
        return {"ok": True, "offset": 340, "confidence": .96, "margin": .25, "method": "test_only"}


class GestureDriver:
    def __init__(self):
        self.events = []
        self.down = False
        self.offset = 0
        self.failure_event = None
        self.freeze = False
        self.read_fail_after_moves = False
        self.adb = SimpleNamespace(logger=logging.getLogger("slider-test"), run=self.run, screenshot=self.screenshot)
    def run(self, *args, **kwargs):
        assert args[:4] == ("shell", "input", "touchscreen", "motionevent")
        event, x, y = args[4], int(args[5]), int(args[6])
        self.events.append((event, x, y))
        if event == self.failure_event:
            raise RuntimeError("private transport output")
        if event == "DOWN":
            self.down, self.start_x = True, x
        elif event == "MOVE" and not self.freeze:
            assert self.down
            self.offset = max(0, x - self.start_x - 16)  # Measured Compose touch slop.
        elif event in {"UP", "CANCEL"}:
            self.down = False
    def screenshot(self, *, record):
        assert record is False
        return b"in-memory-test-image"
    def read(self):
        if self.read_fail_after_moves and self.offset:
            return ui.Surface()
        return ui.Surface("captcha", captcha_state="dragging" if self.down else "ready", captcha_geometry=geometry(self.offset))


def handler():
    worker = VisionStub()
    return runtime.SliderHandler({}, SimpleNamespace(), worker=worker), worker


def test_continuous_touch_corrects_measured_slop_and_releases_once(monkeypatch):
    clock(monkeypatch)
    solver, worker = handler()
    driver = GestureDriver()
    solver.attempt(driver)
    assert driver.offset == 340
    assert [event for event, *_ in driver.events] == ["DOWN", "MOVE", "MOVE", "UP"]
    assert solver.submissions == 1
    assert worker.calls == ["inspect", "inspect", "solve", "stable"]
    assert solver.outcome == "submitted_unconfirmed"


@pytest.mark.parametrize("phase", ["solve", "stable"])
def test_low_confidence_or_stale_frame_cancels_never_releases(monkeypatch, phase):
    clock(monkeypatch)
    solver, worker = handler()
    worker.fail = phase
    driver = GestureDriver()
    with pytest.raises(ui.HumanVerificationRequired):
        solver.attempt(driver)
    assert driver.events[-1][0] == "CANCEL" and not driver.down
    assert not any(event == "UP" for event, *_ in driver.events)
    assert solver.submissions == 0


@pytest.mark.parametrize("event", ["DOWN", "MOVE", "UP"])
def test_transport_error_always_attempts_cancel_and_counts_uncertain_up(monkeypatch, event):
    clock(monkeypatch)
    solver, _ = handler()
    driver = GestureDriver()
    driver.failure_event = event
    with pytest.raises(RuntimeError):
        solver.attempt(driver)
    assert driver.events[-1][0] == "CANCEL"
    assert solver.submissions == (1 if event == "UP" else 0)


def test_mismatch_before_down_does_not_touch_device(monkeypatch):
    clock(monkeypatch)
    solver, worker = handler()
    worker.changed = True
    driver = GestureDriver()
    with pytest.raises(ui.HumanVerificationRequired, match="before_drag"):
        solver.attempt(driver)
    assert driver.events == []


def test_same_image_never_retried_even_after_cancel(monkeypatch):
    clock(monkeypatch)
    solver, worker = handler()
    worker.fail = "solve"
    first = GestureDriver()
    with pytest.raises(ui.HumanVerificationRequired):
        solver.attempt(first)
    second = GestureDriver()
    with pytest.raises(ui.HumanVerificationRequired, match="same_challenge"):
        solver.attempt(second)
    assert second.events == []


def test_geometry_lost_while_holding_is_cancelled(monkeypatch):
    clock(monkeypatch)
    solver, _ = handler()
    driver = GestureDriver()
    driver.read_fail_after_moves = True
    with pytest.raises(ui.HumanVerificationRequired):
        solver.attempt(driver)
    assert driver.events[-1][0] == "CANCEL"


def test_flattened_compose_measures_then_tracks_live_piece(monkeypatch):
    clock(monkeypatch)
    solver, worker = handler()
    worker.locate = lambda _png, _anchors: geometry()
    driver = GestureDriver()
    monkeypatch.setattr(driver, "read", lambda: ui.parse_ui(slider_xml(
        "释放完成验证" if driver.down else "向右拖动滑块完成拼图", offset=driver.offset, containers=False)))
    solver.attempt(driver)
    assert driver.offset == 340 and driver.events[-1][0] == "UP"


def test_fixed_budget_and_disabled_solver_do_not_touch(monkeypatch):
    clock(monkeypatch)
    solver, _ = handler()
    driver = GestureDriver()
    solver.gestures = 2
    with pytest.raises(ui.HumanVerificationRequired, match="limit"):
        solver.attempt(driver)
    solver.enabled = False
    with pytest.raises(ui.HumanVerificationRequired, match="disabled"):
        solver.handle(driver)
    assert driver.events == []


def test_dialog_disappearing_is_not_claimed_as_success(monkeypatch):
    clock(monkeypatch)
    solver, _ = handler()
    driver = GestureDriver()
    monkeypatch.setattr(driver, "read", lambda: ui.Surface("login_form"))
    solver.handle(driver)
    assert solver.outcome == "dialog_closed_unconfirmed"
    assert solver.submissions == 0


def test_explicit_verified_label_is_preserved_when_dialog_closes(monkeypatch):
    clock(monkeypatch)
    solver, _ = handler()
    driver = GestureDriver()
    frames = iter([ui.Surface("captcha", captcha_state="verified"), ui.Surface("login_form")])
    monkeypatch.setattr(driver, "read", lambda: next(frames))
    solver.handle(driver)
    assert solver.outcome == "verified" and driver.events == []


def test_interrupt_during_analysis_cancels_held_touch(monkeypatch):
    clock(monkeypatch)
    solver, worker = handler()
    original = worker.call
    def interrupted(op, *args):
        if op == "solve":
            raise KeyboardInterrupt()
        return original(op, *args)
    worker.call = interrupted
    driver = GestureDriver()
    with pytest.raises(KeyboardInterrupt):
        solver.handle(driver)
    assert driver.events[-1][0] == "CANCEL" and not driver.down
    assert solver.submissions == 0


def test_private_solver_screenshot_bypasses_failure_cache(monkeypatch):
    main = load_main()
    recorded = []
    monkeypatch.setattr(main.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 0, b"\x89PNGsample", b""))
    adb = main.AdbClient("adb", "emulator-6554", logging.getLogger("private-image"))
    adb.evidence = SimpleNamespace(frame=recorded.append)
    assert adb.screenshot(record=False) == b"\x89PNGsample"
    assert recorded == []
    adb.screenshot()
    assert len(recorded) == 1


def test_login_continues_after_slider_without_resubmission(monkeypatch):
    import xml.etree.ElementTree as ET
    clock(monkeypatch)
    adb = Adb()
    complete = [False]
    slider = SimpleNamespace(handle=lambda _: complete.__setitem__(0, True))
    driver = app.BetaDriver(adb, slider=slider)
    profile = ui.Surface("my_logged_in", identity=ui.identity_hash("synthetic"))
    monkeypatch.setattr(driver, "navigate", lambda dest: profile if dest == "my" else ui.Surface("login_form"))
    root, parents = parsed_root("login-empty.xml")
    label = next(n for n in root.iter("node") if n.get("text") == "登录")
    parents[label].set("enabled", "true")
    form = ui.parse_ui(ET.tostring(root, encoding="unicode"))
    monkeypatch.setattr(driver, "read", lambda: profile if complete[0] else ui.Surface("captcha") if driver.login_submitted else form)
    assert driver.login("fixture@example.com", "Fixture-1") == profile
    assert len(adb.taps) == 3 and not driver.checkin_dispatched


def test_checkin_challenge_never_clicks_signin_twice(monkeypatch):
    clock(monkeypatch)
    adb = Adb()
    completed = [False]
    slider = SimpleNamespace(handle=lambda _: completed.__setitem__(0, True))
    driver = app.BetaDriver(adb, slider=slider)
    monkeypatch.setattr(driver, "navigate", lambda _: None)
    def read():
        if driver.checkin_dispatched:
            return ui.parse_ui(synthetic_dialog("signed")) if completed[0] else ui.Surface("captcha")
        return ui.parse_ui(synthetic_dialog("ready"))
    monkeypatch.setattr(driver, "read", read)
    assert driver.checkin()["checked_in"]
    assert len(adb.taps) == 1 and driver.captcha_interventions == 1


def test_explicit_runtime_failure_does_not_silently_install_or_use_ocr(monkeypatch, tmp_path):
    worker = runtime.SliderWorker({"slider_python": "not-present"}, SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(worker, "healthy", lambda _: False)
    with pytest.raises(ui.HumanVerificationRequired, match="slider_python_unavailable"):
        worker.prepare()
    assert list(tmp_path.iterdir()) == []


def test_new_runtime_install_never_clears_or_installs_old_ocr(monkeypatch, tmp_path):
    uv = tmp_path / "uv"
    uv.touch()
    legacy = tmp_path / ".ocr-venv" / "model.onnx"
    legacy.parent.mkdir()
    legacy.write_bytes(b"preserve-existing-model")
    context = SimpleNamespace(data_dir=tmp_path, logger=logging.getLogger("runtime-test"))
    worker = runtime.SliderWorker({"uv_path": str(uv)}, context)
    ready, commands = [False], []
    expected_python = runtime.venv_python(tmp_path / ".slider-venv")
    monkeypatch.setattr(worker, "healthy", lambda p: p == expected_python and ready[0])
    def run(command, **_kwargs):
        commands.append(command)
        if command[1:3] == ["pip", "install"]:
            ready[0] = True
        return subprocess.CompletedProcess(command, 0, b"", b"")
    monkeypatch.setattr(runtime.subprocess, "run", run)
    worker.prepare()
    assert worker.python == expected_python
    assert commands[0][-1] == str(tmp_path / ".slider-venv")
    assert not any("ddddocr" in arg or ".ocr-venv" in arg or arg == "--clear" for cmd in commands for arg in cmd)
    assert legacy.read_bytes() == b"preserve-existing-model"


def test_worker_timeout_and_error_output_do_not_leak_inputs(monkeypatch, tmp_path):
    worker = runtime.SliderWorker({}, SimpleNamespace(data_dir=tmp_path))
    worker.python = Path("fixture-python")
    def run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("SECRET", 20)
    monkeypatch.setattr(runtime.subprocess, "run", run)
    with pytest.raises(ui.HumanVerificationRequired) as error:
        worker.call("inspect", b"SECRET", geometry())
    assert "SECRET" not in str(error.value)
    monkeypatch.setattr(runtime.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 0, json.dumps({"ok": False, "reason": "secret with spaces"}).encode(), b""))
    with pytest.raises(ui.HumanVerificationRequired, match="solver_failed"):
        worker.call("inspect", b"SECRET", geometry())

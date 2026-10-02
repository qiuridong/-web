"""Bounded native slider gestures and a lazy, separate local vision runtime."""

# Chinese user-facing diagnostics are intentionally preserved.
# ruff: noqa: RUF001

from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from helpers.beta_ui import HumanVerificationRequired, SliderGeometry, Target

DEPENDENCIES = ("numpy>=1.26,<3", "opencv-python-headless==4.11.0.86", "Pillow>=10,<13")
MAX_GESTURES = 2
KNOWN_EXIT_SURFACES = {"login_form", "root", "my_logged_in", "my_logged_out", "task", "task_ready",
                       "task_signed", "sign_dialog", "sign_ready", "sign_signed", "login_required"}


def stopped(reason: str) -> HumanVerificationRequired:
    if not isinstance(reason, str) or not re.fullmatch(r"[a-z_]{1,64}", reason):
        reason = "solver_failed"
    return HumanVerificationRequired(f"滑块自动求解未完成（{reason}）；未猜测答案、未重复提交登录，请在本地完成验证后重试")


def venv_python(folder: Path) -> Path:
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


class SliderWorker:
    def __init__(self, config, context):
        self.config, self.context = config, context
        self.script = Path(__file__).with_name("slider_solver.py")
        self.python: Path | None = None

    def healthy(self, python: Path) -> bool:
        if not python.is_file():
            return False
        try:
            completed = subprocess.run([str(python), str(self.script), "--self-check"],
                                       stdin=subprocess.DEVNULL, capture_output=True, timeout=25, check=False)
            value = json.loads(completed.stdout) if completed.returncode == 0 else None
            return isinstance(value, dict) and value.get("ok") is True
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return False

    def prepare(self):
        if self.python:
            return
        configured = str(self.config.get("slider_python") or "").strip()
        if configured:
            candidate = Path(configured)
            if not self.healthy(candidate):
                raise stopped("slider_python_unavailable")
            self.python = candidate
            return
        folder = Path(self.context.data_dir) / ".slider-venv"
        # Reuse installed image libraries, never load the old arithmetic model.
        candidates = [venv_python(folder), Path(sys.executable),
                      venv_python(Path(self.context.data_dir) / ".ocr-venv")]
        if self.config.get("ocr_python"):
            candidates.append(Path(self.config["ocr_python"]))
        for candidate in candidates:
            if self.healthy(candidate):
                self.python = candidate
                return
        if not self.config.get("auto_install_slider", True):
            raise stopped("slider_runtime_missing")
        uv = next((str(p) for p in (self.config.get("uv_path"), shutil.which("uv"), "/root/.local/bin/uv")
                   if p and Path(p).is_file()), None)
        if not uv:
            raise stopped("slider_uv_missing")
        python = venv_python(folder)
        self.context.logger.info("首次滑块验证：准备独立图像环境，不安装或删除旧算术 OCR")
        folder.parent.mkdir(parents=True, exist_ok=True)
        commands = []
        if not python.is_file():
            # Never clear an existing environment; a broken partial venv is reported.
            commands.append([uv, "venv", "--python", "3.12", str(folder)])
        commands.append([uv, "pip", "install", "--python", str(python), *DEPENDENCIES])
        try:
            for command in commands:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=600, check=False)
                if result.returncode:
                    raise stopped("slider_runtime_install_failed")
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise stopped("slider_runtime_install_failed") from exc
        if not self.healthy(python):
            raise stopped("slider_runtime_unhealthy")
        self.python = python

    def call(self, op: str, before: bytes, initial: SliderGeometry,
             after: bytes | None = None, moved: SliderGeometry | None = None) -> dict:
        self.prepare()
        request = {"op": op, "before": base64.b64encode(before).decode("ascii"), "initial": initial.payload()}
        if after is not None and moved is not None:
            request.update(after=base64.b64encode(after).decode("ascii"), moved=moved.payload())
        return self.exchange(request)

    def locate(self, before: bytes, anchors: dict[str, Target]) -> SliderGeometry:
        self.prepare()
        request = {"op": "locate", "before": base64.b64encode(before).decode("ascii"),
                   "anchors": {k: list(v.bounds) for k, v in anchors.items()}}
        value = self.exchange(request)
        try:
            boxes = value["geometry"]
            geometry = SliderGeometry(*(Target(tuple(boxes[k])) for k in ("background", "piece", "thumb", "track")))
            if not geometry.valid(initial=True):
                raise stopped("visual_geometry_invalid")
            return geometry
        except (KeyError, TypeError, ValueError) as exc:
            raise stopped("visual_geometry_invalid") from exc

    def exchange(self, request: dict) -> dict:
        raw = json.dumps(request, separators=(",", ":")).encode("ascii")
        if len(raw) > 12 * 1024 * 1024:
            raise stopped("image_too_large")
        try:
            result = subprocess.run([str(self.python), str(self.script)], input=raw,
                                    capture_output=True, timeout=20, check=False)
            if result.returncode or len(result.stdout) > 4096:
                raise stopped("solver_process_failed")
            value = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise stopped("solver_process_failed") from exc
        if not isinstance(value, dict) or value.get("ok") is not True:
            raise stopped(value.get("reason", "solver_failed") if isinstance(value, dict) else "solver_failed")
        return value


class SliderHandler:
    def __init__(self, config, context, *, worker=None):
        self.enabled = bool(config.get("auto_solve_slider", True))
        self.worker = worker or SliderWorker(config, context)
        self.gestures = 0
        self.submissions = 0
        self.fingerprints: set[str] = set()
        self.outcome = "not_required"

    def report(self) -> dict:
        return {"enabled": self.enabled, "gestures": self.gestures, "submissions": self.submissions,
                "verification": self.outcome}

    def fresh(self, driver, phase, reference=None):
        surface = driver.read()
        geometry = surface.captcha_geometry
        anchors = surface.captcha_anchors
        if surface.name == "captcha" and surface.captcha_state == phase and geometry is None and anchors:
            if reference is not None:
                geometry = SliderGeometry(reference.background, anchors["piece"], anchors["thumb"], reference.track)
                # The caption and icon must stay on the measured slider row.
                if abs(anchors["caption"].center[1] - reference.track.center[1]) > 4:
                    raise stopped("layout_changed")
            elif phase == "ready":
                geometry = self.worker.locate(driver.adb.screenshot(record=False), anchors)
            surface.captcha_geometry = geometry
        if (surface.name != "captcha" or surface.captcha_state != phase or geometry is None
                or not geometry.valid(initial=phase == "ready") or time.monotonic() - surface.captured_at > 3):
            raise stopped("captcha_geometry_or_state_changed")
        return surface

    @staticmethod
    def motion(adb, event, x, y):
        adb.run("shell", "input", "touchscreen", "motionevent", event, str(int(x)), str(int(y)),
                timeout=8, sensitive=True)

    @staticmethod
    def matching_layout(initial, moved):
        if (initial.background != moved.background or initial.track != moved.track
                or initial.piece.bounds[1::2] != moved.piece.bounds[1::2]
                or initial.piece.bounds[2] - initial.piece.bounds[0] != moved.piece.bounds[2] - moved.piece.bounds[0]):
            raise stopped("layout_changed")

    def attempt(self, driver):
        if self.gestures >= MAX_GESTURES:
            raise stopped("slider_attempt_limit")
        self.worker.prepare()  # Do not hold a touch while installing dependencies.
        first = self.fresh(driver, "ready")
        initial = first.captcha_geometry
        before = driver.adb.screenshot(record=False)
        key = self.worker.call("inspect", before, initial).get("fingerprint")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise stopped("solver_protocol_error")
        if key in self.fingerprints:
            raise stopped("same_challenge_not_retried")
        second = self.fresh(driver, "ready", initial)
        if second.captcha_geometry != initial:
            raise stopped("layout_changed")
        fresh_png = driver.adb.screenshot(record=False)
        fresh_key = self.worker.call("inspect", fresh_png, initial).get("fingerprint")
        if fresh_key != key or time.monotonic() - second.captured_at > 5:
            raise stopped("challenge_changed_before_drag")
        self.fingerprints.add(key)
        self.gestures += 1
        self.outcome = "calibrating"
        x, y = initial.thumb.center
        start_x = x
        width = initial.piece.bounds[2] - initial.piece.bounds[0]
        holding = False
        began = time.monotonic()
        try:
            # Mark active BEFORE dispatch: even an ambiguous ADB timeout needs CANCEL.
            holding = True
            self.motion(driver.adb, "DOWN", x, y)
            x += width + 28
            if x >= initial.track.bounds[2] - 4:
                raise stopped("calibration_outside_track")
            self.motion(driver.adb, "MOVE", x, y)
            time.sleep(.2)
            moved = self.fresh(driver, "dragging", initial).captcha_geometry
            self.matching_layout(initial, moved)
            displacement = moved.piece.bounds[0] - initial.piece.bounds[0]
            # Android touch slop is measured, not guessed as an extra answer offset.
            if displacement < width + 4:
                adjustment = width + 8 - displacement
                if not 0 < adjustment <= 40 or x + adjustment >= initial.track.bounds[2] - 4:
                    raise stopped("drag_not_tracking")
                x += adjustment
                self.motion(driver.adb, "MOVE", x, y)
                time.sleep(.15)
                moved = self.fresh(driver, "dragging", initial).captcha_geometry
                self.matching_layout(initial, moved)
            after = driver.adb.screenshot(record=False)
            solution = self.worker.call("solve", before, initial, after, moved)
            offset = solution.get("offset")
            if (type(offset) is not int or not width + 8 <= offset < initial.background.bounds[2] - initial.background.bounds[0] - width - 2
                    or not all(isinstance(solution.get(k), (int, float)) and math.isfinite(solution[k]) for k in ("confidence", "margin"))
                    or solution["confidence"] < .78 or solution["margin"] < .10):
                raise stopped("solver_protocol_error")
            target_left = initial.background.bounds[0] + offset
            for _ in range(3):
                correction = target_left - moved.piece.bounds[0]
                if abs(correction) <= 1:
                    break
                x += correction
                if not start_x <= x < initial.track.bounds[2] - 4 or time.monotonic() - began > 55:
                    raise stopped("drag_bounds_or_deadline")
                self.motion(driver.adb, "MOVE", x, y)
                time.sleep(.15)
                moved = self.fresh(driver, "dragging", initial).captcha_geometry
                self.matching_layout(initial, moved)
            if abs(target_left - moved.piece.bounds[0]) > 1:
                raise stopped("drag_alignment_unconfirmed")
            final = self.fresh(driver, "dragging", initial)
            self.matching_layout(initial, final.captcha_geometry)
            if abs(target_left - final.captcha_geometry.piece.bounds[0]) > 1:
                raise stopped("drag_alignment_changed")
            self.worker.call("stable", before, initial, driver.adb.screenshot(record=False), final.captcha_geometry)
            if time.monotonic() - began > 55 or time.monotonic() - final.captured_at > 5:
                raise stopped("drag_evidence_expired")
            driver.adb.logger.info("滑块本地匹配 method=%s confidence=%.3f margin=%.3f submission=%s",
                                   solution.get("method", "local"), solution["confidence"], solution["margin"], self.submissions + 1)
            self.submissions += 1  # Count even an uncertain UP; never re-release it.
            self.outcome = "submitted_unconfirmed"
            self.motion(driver.adb, "UP", x, y)
            holding = False
        finally:
            if holding:
                self.outcome = "cancelled_unconfirmed"
                try:
                    self.motion(driver.adb, "CANCEL", x, y)
                    self.outcome = "cancelled"
                except Exception:
                    driver.adb.logger.warning("滑块触摸取消未确认；本轮不会继续提交")

    def handle(self, driver):
        if not self.enabled:
            raise stopped("auto_solver_disabled")
        try:
            # At most two distinct challenges in a run; no refresh tapping, no
            # same-picture guesses, no resubmitting the user's login form.
            while True:
                current = driver.read()
                if current.name == "captcha" and current.captcha_state == "ready":
                    self.attempt(driver)
                elif current.name == "captcha" and current.captcha_state == "verified":
                    self.outcome = "verified"
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline:
                    current = driver.read()
                    if current.name in KNOWN_EXIT_SURFACES:
                        if self.outcome != "verified":
                            self.outcome = "dialog_closed_unconfirmed"
                        return  # Caller still has to verify identity / today's sign-in.
                    if current.name == "captcha":
                        if current.captcha_state == "verified":
                            self.outcome = "verified"
                        elif current.captcha_state == "failed":
                            self.outcome = "rejected"
                        elif current.captcha_state == "ready":
                            break  # Only a NEW image can consume the remaining attempt.
                    time.sleep(.4)
                else:
                    raise stopped("verification_result_timeout")
        except HumanVerificationRequired:
            raise
        except Exception as exc:
            raise stopped("slider_transport_or_runtime_failed") from exc

"""Bounded, private failure bundles; no raw UI text, credentials or logcat on disk."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 1
KEEP_SECONDS = 7 * 86400
KEEP_COUNT = 20
KEEP_BYTES = 50 * 1024 * 1024
BUNDLE_BYTES = 8 * 1024 * 1024
MAX_PNG_BYTES = 4 * 1024 * 1024
OWNED = b"dmgongheguo-failure-evidence-v1\n"
BUNDLE_NAME = re.compile(r"event-\d{8}T\d{6}Z-run-\d+-(?:failure|recovery)-[0-9a-f]{8}")
FILE_NAME = re.compile(r"(?:\.owned-v1|summary\.json|timeline\.json|last-confirmed-tree\.xml|frame-[0-2]\.png)")
SAFE_TEXT = {"签到", "金币", "关闭", "不再显示", "登录/注册", "手机登录", "邮箱登录"}
SAFE_TEXT.update(f"{tab}\nTab {n} of 4" for n, tab in enumerate(("发现", "频道", "任务", "我的"), 1))
SAFE_TEXT.update({"首页", "新片", "任务", "我的", "未登录", "任务中心", "每日签到", "今天", "已签",
                  "今日已签到", "每日签到赚金币", "签到领金币", "系统公告", "我知道了", "立即开启",
                  "安全验证", "滑块拼图", "向右拖动滑块完成拼图", "需要登录", "确认", "取消", "登录"})
SAFE_FIELDS = {"surface", "confidence", "scores", "selected_tab", "proof", "node_count", "target_package_seen", "login_mode"}


def safe_tree(raw: str) -> bytes:
    """Rebuild an allowlisted hierarchy, dropping all unknown attributes/text."""
    if len(raw.encode("utf-8")) > 512 * 1024:
        raise ValueError("tree_too_large")
    source = ET.fromstring(raw)
    target = ET.Element("hierarchy", {"redacted": "true", "source": "last_confirmed_dump"})
    for node in list(source.iter("node"))[:500]:
        attrs = {}
        for name in ("text", "content-desc"):
            value = node.get(name, "")
            attrs[name] = value if value in SAFE_TEXT else ("[REDACTED]" if value else "")
        bounds = node.get("bounds", "")
        if re.fullmatch(r"\[\d{1,4},\d{1,4}\]\[\d{1,4},\d{1,4}\]", bounds):
            attrs["bounds"] = bounds
        for name in ("clickable", "selected", "enabled", "focused", "password"):
            if node.get(name) in {"true", "false"}:
                attrs[name] = node.get(name)
        ET.SubElement(target, "node", attrs)
    return ET.tostring(target, encoding="utf-8", xml_declaration=True)


def render_frames(payload: dict) -> dict:
    # Only the existing independent OCR Python needs Pillow, not the sandbox Python.
    from PIL import Image, ImageDraw

    output = []
    for encoded in payload["frames"][:3]:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_PNG_BYTES:
            raise ValueError("frame_too_large")
        with Image.open(io.BytesIO(raw)) as source:
            if source.size != (720, 1280):
                raise ValueError("unexpected_resolution")
            frame = source.convert("RGB")
        draw = ImageDraw.Draw(frame)
        # Status/notification bar, profile identity, and known login inputs.
        profile = payload.get("redaction_profile", "legacy")
        if profile not in {"legacy", "beta"}:
            raise ValueError("unknown_redaction_profile")
        boxes = ((0, 0, 719, 360), (0, 380, 719, 900)) if profile == "beta" else (
            (0, 0, 719, 89), (0, 130, 719, 235), (0, 350, 719, 575)
        )
        for box in boxes:
            draw.rectangle(box, fill="black")
        buffer = io.BytesIO()
        frame.save(buffer, format="PNG")  # Re-encode: do not copy PNG metadata.
        output.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
    return {"frames": output}


class FailureEvidence:
    def __init__(self, context, logger, *, package: str, version: str, redaction_profile: str = "legacy"):
        data_dir = getattr(context, "data_dir", None)
        self.root = Path(data_dir) / "failure-evidence" if data_dir else None
        self.logger = logger
        self.package = package
        self.version = version
        if redaction_profile not in {"legacy", "beta"}:
            raise ValueError("unknown_redaction_profile")
        self.redaction_profile = redaction_profile
        self.run_id = self._number(getattr(context, "run_id", 0))
        self.instance_id = self._number(getattr(context, "instance_id", 0))
        self.python = None
        self.phase = "setup"
        self.credentials_active = False
        self.click_state = "not_attempted"
        self.events = deque(maxlen=100)
        self.frames = deque(maxlen=3)
        self.tree = None
        self.bundles = []
        self.attempted = set()

    @staticmethod
    def _number(value):
        return int(value) if str(value).isdigit() else 0

    def record(self, kind: str, **values):
        self.events.append({"time_utc": datetime.now(timezone.utc).isoformat(), "kind": kind, "phase": self.phase, **values})

    def stage(self, phase: str):
        self.phase = phase
        self.record("phase")

    def frame(self, png: bytes):
        if not self.credentials_active and len(png) <= MAX_PNG_BYTES:
            if self.frames and self.frames[-1][2] == png:
                self.frames.pop()
            self.frames.append((time.time(), self.phase, png))

    def observe(self, kind: str, result: dict):
        self.record(kind, **{k: v for k, v in result.items() if k in SAFE_FIELDS})

    def hierarchy(self, raw: str):
        try:
            self.tree = (time.time(), safe_tree(raw))
        except (ET.ParseError, ValueError):
            self.record("tree_redaction_failed")

    def credentials(self, active: bool):
        self.credentials_active = active
        self.frames.clear()
        self.stage("credential_entry" if active else "login_verified")

    def _write(self, folder, name, data):
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(folder / name, flags, 0o600), "wb") as stream:
            stream.write(data)

    def _owned_files(self, folder):
        if not BUNDLE_NAME.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
            return None
        files = list(folder.iterdir())
        if len(files) > 7 or any(not FILE_NAME.fullmatch(p.name) or not stat.S_ISREG(p.lstat().st_mode) for p in files):
            return None
        marker = folder / ".owned-v1"
        if not marker.exists() or marker.stat().st_size != len(OWNED) or marker.read_bytes() != OWNED:
            return None
        return files

    def cleanup(self):
        """Only delete flat, marked bundles owned by this collector; never recurse."""
        removed = 0
        try:
            if self.root is None or self.root.is_symlink() or not self.root.is_dir():
                return 0
            entries = []
            for folder in self.root.iterdir():
                files = self._owned_files(folder)
                if files is not None:
                    entries.append((folder.stat().st_mtime, folder, files, sum(p.stat().st_size for p in files)))
            entries.sort(key=lambda row: (row[0], row[1].name), reverse=True)
            kept = total = 0
            for modified, folder, files, size in entries:
                if time.time() - modified > KEEP_SECONDS or kept >= KEEP_COUNT or total + size > KEEP_BYTES:
                    for file in files:
                        file.unlink()
                    folder.rmdir()
                    removed += 1
                else:
                    kept += 1
                    total += size
        except OSError as exc:
            self.logger.warning("证据清理未完成 error_class=%s", type(exc).__name__)
        if removed:
            self.logger.info("失败证据已回收 bundles=%d retention_days=7 max_bundles=20 max_mib=50", removed)
        return removed

    @contextmanager
    def guard(self, adb):
        try:
            yield
        except BaseException as exc:
            self.capture("failure", exc, adb=adb, fast=isinstance(exc, (SystemExit, KeyboardInterrupt)))
            raise

    def capture(self, kind, exc, *, adb=None, fast=False):
        if kind in self.attempted:
            return
        self.attempted.add(kind)  # One recovery + one terminal bundle at most.
        deadline = time.monotonic() + (0.8 if fast else 12)
        try:
            self._capture(kind, exc, adb=adb, fast=fast, deadline=deadline)
        except Exception as error:
            # Never replace the business failure, expose an exception body, or block shutdown.
            self.logger.warning("失败证据保存未完成 error_class=%s", type(error).__name__)

    def _capture(self, kind, exc, *, adb, fast, deadline):
        if self.root is None:
            raise ValueError("missing_data_dir")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise ValueError("invalid_evidence_root")
        if os.name != "nt":
            self.root.chmod(0o700)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        folder = self.root / f"event-{stamp}-run-{self.run_id}-{kind}-{os.urandom(4).hex()}"
        folder.mkdir(mode=0o700)
        self._write(folder, ".owned-v1", OWNED)
        summary = {"schema": SCHEMA, "script_version": self.version, "run_id": self.run_id,
                   "instance_id": self.instance_id, "kind": kind, "phase": self.phase,
                   "error_class": type(exc).__name__, "checkin_click_state": self.click_state,
                   "time_utc": datetime.now(timezone.utc).isoformat(), "fast_exit": fast,
                   "images_suppressed_for_credentials": self.credentials_active,
                   "collection_errors": [], "frames": [], "tree": None}
        source = Path(__file__).resolve().parents[1] / "main.py"
        summary["script_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        # Whitelisted Python function names + line numbers only, no locals/source/exception text.
        trace = exc.__traceback__
        summary["trace"] = []
        while trace and len(summary["trace"]) < 20:
            summary["trace"].append({"function": trace.tb_frame.f_code.co_name, "line": trace.tb_lineno})
            trace = trace.tb_next

        def collect(label, action):
            try:
                return action(max(0.05, min(2, deadline - time.monotonic())))
            except Exception as error:
                summary["collection_errors"].append({"part": label, "error_class": type(error).__name__})
                return None

        if not fast:
            disk = collect("disk", lambda _: shutil.disk_usage(self.root))
            if disk is not None:
                summary["host_disk_free_bytes"] = disk.free
            if Path("/proc/meminfo").is_file():
                memory = collect("memory", lambda _: Path("/proc/meminfo").read_text())
                if memory:
                    summary["host_memory_kib"] = {k: int(v) for k, v in re.findall(r"^(MemAvailable|SwapFree|SwapTotal):\s+(\d+) kB", memory, re.MULTILINE)}
        if adb is not None and not fast:
            if not self.credentials_active:
                collect("fresh_frame", lambda timeout: self.frame(adb.screenshot(timeout=timeout)))
            for part, command in (("window", ("dumpsys", "window", "displays")),
                                  ("input", ("dumpsys", "input")),
                                  ("logcat", ("logcat", "-d", "-t", "300", "-v", "brief"))):
                if deadline - time.monotonic() < 2:
                    break
                result = collect(
                    part,
                    lambda timeout, cmd=command: adb.run(
                        "shell", *cmd, timeout=timeout, check=False, sensitive=True
                    ),
                )
                if result is None:
                    continue
                raw = result.stdout
                if part == "window":
                    focus = next((line for line in raw.splitlines() if "mCurrentFocus=" in line), "")
                    summary[part] = {"returncode": result.returncode, "focus_record_present": bool(focus),
                                     "target_focused": self.package in focus, "focus_null": "=null" in focus}
                elif part == "input":
                    summary[part] = {"returncode": result.returncode,
                                    "dispatch_enabled": bool(re.search(r"DispatchEnabled:\s*true", raw)),
                                    "dispatch_frozen": bool(re.search(r"DispatchFrozen:\s*true", raw)),
                                    "target_present": self.package in raw}
                else:
                    summary[part] = {"returncode": result.returncode, "scope": "device_recent_300_lines_not_run_scoped",
                                    "counts": {token: raw.count(token) for token in ("ANR in", "FATAL EXCEPTION", "ColorBuffer", "OutOfMemoryError", "null root node")}}
        self._write(folder, "timeline.json", json.dumps(list(self.events), ensure_ascii=False, indent=2).encode())
        if self.tree is not None:
            captured, xml = self.tree
            self._write(folder, "last-confirmed-tree.xml", xml)
            summary["tree"] = {"source": "cached_last_confirmed_dump_not_failure_time_dump", "age_sec": round(time.time() - captured, 3)}
        unique = []
        hashes = set()
        for captured, phase, png in reversed(self.frames):
            digest = hashlib.sha256(png).digest()
            if digest not in hashes:
                unique.append((captured, phase, png))
                hashes.add(digest)
        if unique and self.python and not fast and deadline - time.monotonic() > 0.2:
            def render(timeout):
                return subprocess.run([str(self.python), str(Path(__file__).resolve()), "--render"],
                                      input=json.dumps({"frames": [base64.b64encode(row[2]).decode("ascii") for row in unique],
                                                        "redaction_profile": self.redaction_profile}),
                                      capture_output=True, text=True, timeout=timeout, check=True)
            rendered = collect("image_redaction", render)
            if rendered:
                size = sum(p.stat().st_size for p in folder.iterdir())
                for index, encoded in enumerate(json.loads(rendered.stdout)["frames"]):
                    png = base64.b64decode(encoded, validate=True)
                    if size + len(png) > BUNDLE_BYTES - 128 * 1024:
                        summary["collection_errors"].append({"part": "frames", "error_class": "BundleSizeLimit"})
                        break
                    name = f"frame-{index}.png"
                    self._write(folder, name, png)
                    size += len(png)
                    summary["frames"].append({"file": name, "age_sec": round(time.time() - unique[index][0], 3), "phase": unique[index][1], "redaction": "beta_status_profile_inputs_v1" if self.redaction_profile == "beta" else "status_profile_inputs_v1"})
        summary["frame_policy"] = "no_images_during_credentials_or_fast_exit; no_raw_fallback"
        self._write(folder, "summary.json", json.dumps(summary, ensure_ascii=False, indent=2).encode())
        self.bundles.append({"kind": kind, "path": str(folder), "phase": self.phase, "frames": len(summary["frames"])})
        self.logger.warning("失败现场已留存 kind=%s run_id=%s phase=%s frames=%d path=%s", kind, self.run_id, self.phase, len(summary["frames"]), folder)
        self.cleanup()


if __name__ == "__main__" and sys.argv[1:] == ["--render"]:
    print(json.dumps(render_frames(json.load(sys.stdin))))

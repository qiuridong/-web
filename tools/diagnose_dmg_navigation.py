"""Reproduce Android navigation only; never log in, rebind, or check in.

Run with the existing OCR Python on the UK node. Evidence is owner-only,
screenshots mask the status/account area, and XML text is allowlisted.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import logging
import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--script-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--settle-seconds", type=int, default=0, choices=range(0, 61))
    parser.add_argument("--exercise-recovery", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(args.script_dir))
    spec = importlib.util.spec_from_file_location("dmg_navigation_probe", args.script_dir / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    (args.output / "metadata.json").write_text(json.dumps({
        "script_sha256": hashlib.sha256((args.script_dir / "main.py").read_bytes()).hexdigest(),
        "python": sys.version,
        "rounds": args.rounds,
        "checkin_allowed": False,
    }, indent=2), encoding="utf-8")
    logger = logging.getLogger("dmg-navigation-diagnostic")
    logger.setLevel(logging.INFO)
    for handler in (logging.StreamHandler(), logging.FileHandler(args.output / "probe.log", encoding="utf-8")):
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    results = []

    with module._sigterm_cleanup_guard(), module.ExclusiveFileLock(module.LOCK_PATH, 0, logger):
        for number in range(1, args.rounds + 1):
            folder = args.output / f"round-{number:02d}"
            folder.mkdir()
            events = (folder / "events.jsonl").open("x", encoding="utf-8")

            def record(kind, **values):
                row = {"time": time.time(), "kind": kind, **values}
                events.write(json.dumps(row, ensure_ascii=False) + "\n")
                events.flush()

            class ProbeAdb(module.AdbClient):
                counter = 0
                xml_counter = 0

                def screenshot(self):
                    png = super().screenshot()
                    self.counter += 1
                    with Image.open(io.BytesIO(png)) as source:
                        masked = source.convert("RGB")
                    draw = ImageDraw.Draw(masked)
                    draw.rectangle((0, 0, 719, 89), fill="black")
                    draw.rectangle((0, 130, 719, 230), fill="black")
                    masked.save(folder / f"frame-{self.counter:03d}.png")
                    record("screenshot", frame=self.counter)
                    return png

                def run(self, *command, **kwargs):
                    result = super().run(*command, **kwargs)
                    if "uiautomator" in command:
                        record("dump", command=list(command), rc=result.returncode,
                               stdout=result.stdout[:250], stderr=result.stderr[:250])
                    if len(command) >= 3 and command[:2] == ("shell", "cat") and str(command[2]).endswith(".xml"):
                        self.xml_counter += 1
                        if result.returncode == 0:
                            try:
                                root = ET.fromstring(result.stdout)
                                for node in root.iter("node"):
                                    for attr in ("text", "content-desc"):
                                        value = node.get(attr, "")
                                        allowed = value in {"签到", "金币", "关闭", "不再显示", "登录/注册"}
                                        allowed |= value.startswith(tuple(t + "\nTab " for t in ("发现", "频道", "任务", "我的")))
                                        if value and not allowed:
                                            node.set(attr, "[REDACTED]")
                                ET.ElementTree(root).write(folder / f"tree-{self.xml_counter:03d}.xml", encoding="utf-8")
                            except ET.ParseError:
                                pass
                        record("hierarchy", index=self.xml_counter, rc=result.returncode,
                               semantic=module._task_surface_from_accessibility(result.stdout))
                    return result

                def focus(self):
                    for name, command in (("input", ("shell", "dumpsys", "input")), ("window", ("shell", "dumpsys", "window", "displays"))):
                        result = super().run(*command, timeout=15, check=False)
                        raw_lines = result.stdout.splitlines()
                        keep = set()
                        for index, line in enumerate(raw_lines):
                            if any(token in line for token in ("FocusedWindows:", "FocusedApplications:", "Viewports:")):
                                keep.update(range(index, min(index + 3, len(raw_lines))))
                            if any(token in line for token in ("mCurrentFocus", "mFocusedApp", "DispatchFrozen:")):
                                keep.add(index)
                        lines = [raw_lines[index].strip() for index in sorted(keep)]
                        record(name, lines=lines)

                def tap(self, x, y):
                    if (x, y) not in {(630, 1210), (450, 1210), (587, 1018)}:
                        raise RuntimeError(f"Probe stops before non-navigation tap: {(x, y)}")
                    self.focus()
                    record("tap", x=x, y=y)
                    super().tap(x, y)

                def key(self, keycode):
                    if keycode != "4":
                        raise RuntimeError("Probe allows navigation BACK only")
                    record("key", keycode=keycode)
                    super().key(keycode)

                def type_text(self, value):
                    raise RuntimeError("Credential entry is disabled in navigation probe")

            adb = ProbeAdb("/opt/android-sdk/platform-tools/adb", module.LOCKED_SERIAL, logger)
            lifecycle, _ = module._build_lifecycle({}, adb.adb_path, adb.serial, logger)
            result = {"round": number, "navigation_ok": False, "checkin_executed": False}
            try:
                if lifecycle._device_state() != "absent":
                    raise RuntimeError("Probe requires an idle/stopped emulator")
                lifecycle.ensure_ready()
                module._check_environment(adb)
                with module.OcrWorker(Path(sys.executable), args.script_dir / "helpers/captcha_solver.py", args.script_dir / "assets") as worker:
                    module._launch_app(adb)
                    module._dismiss_announcements(adb, worker)
                    surface, _, png = module._navigate_my(adb, worker)
                    if surface != "my_logged_in":
                        raise RuntimeError("Not logged in: stop without credentials")
                    binding = module._read_account_binding(adb)
                    if not binding:
                        raise RuntimeError("Missing account binding: stop")
                    module._verify_profile_signature(binding, module._profile_signature(worker, png))
                    if args.exercise_recovery:
                        first = [True]
                        budget = [1]

                        def task_action():
                            if first[0]:
                                first[0] = False
                                record("injected_preclick_navigation_failure")
                                raise module.ScriptError("diagnostic injected navigation timeout")
                            return module._navigate_task(adb, worker)

                        def recover():
                            module._launch_app(adb, force=True)
                            module._dismiss_announcements(adb, worker)
                            state, _, profile = module._navigate_my(adb, worker)
                            if state != "my_logged_in":
                                raise RuntimeError("Recovery lost login; stop without credentials")
                            module._verify_profile_signature(binding, module._profile_signature(worker, profile))

                        surface, evidence, _ = module._navigation_with_recovery(adb, task_action, recover, budget)
                        result["injected_recovery_completed"] = budget == [0]
                    else:
                        surface, evidence, _ = module._navigate_task(adb, worker)
                    result.update(navigation_ok=True, task_surface=surface, evidence=evidence)
                    # Stop here: never call _perform_daily_checkin or main.run.
                    result["semantic"] = module._read_task_accessibility(adb)
                    if args.exercise_recovery:
                        state, semantic = module._wait_task_semantic_surface(adb)
                        result["stable_semantic"] = {"surface": state, **semantic}
                        if state == "task_signed":
                            observed = module._wait_checkin_outcome(adb, worker)
                            result["readonly_postcondition_verified"] = observed.get("checked_in") is True
                    settle_deadline = time.monotonic() + args.settle_seconds
                    result["settling"] = []
                    while time.monotonic() < settle_deadline:
                        frame = adb.screenshot()
                        visual = worker.request("ui", frame)
                        semantic = module._read_task_accessibility(adb)
                        sample = {"visual": visual, "semantic": semantic}
                        result["settling"].append(sample)
                        record("settling", **sample)
                        time.sleep(2)
            except Exception as exc:
                result.update(error_class=type(exc).__name__, error=str(exc))
                logger.exception("Navigation diagnostic round %s failed", number)
            finally:
                if lifecycle.started_by_run:
                    try:
                        adb.screenshot()
                        adb.focus()
                        fresh_path = "/data/local/tmp/.dmg-diagnostic-fresh.xml"
                        dumped = adb.run("shell", "uiautomator", "dump", fresh_path, timeout=25, check=False, sensitive=True)
                        if dumped.returncode == 0:
                            adb.run("shell", "cat", fresh_path, timeout=15, check=False, sensitive=True)
                    except Exception as exc:
                        record("final_capture_error", error=type(exc).__name__)
                    lifecycle.stop()
                result["emulator"] = lifecycle.report()
                results.append(result)
                (args.output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
                events.close()
                print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

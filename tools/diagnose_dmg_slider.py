"""Inspect an ALREADY OPEN local beta slider; --solve explicitly permits a drag.

No login fields, navigation taps, check-in taps, account binding or remote nodes.
Solving can naturally let the app continue the login previously started by its
operator. This tool leaves the operator's emulator running and never saves PNG/XML.
"""

# ruff: noqa: RUF001

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/dmgongheguo"
sys.path.insert(0, str(SCRIPT))
spec = importlib.util.spec_from_file_location("dmg_local_slider_probe", SCRIPT / "main.py")
main = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = main
spec.loader.exec_module(main)
from helpers.beta_app import SCRIPT_VERSION, BetaDriver, check_environment  # noqa: E402
from helpers.beta_ui import BetaError  # noqa: E402
from helpers.slider_runtime import SliderHandler  # noqa: E402


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True)
    parser.add_argument("--python", help="Existing Python with OpenCV, NumPy and Pillow; no automatic installs")
    parser.add_argument("--output", type=Path, required=True, help="New local directory for non-sensitive result.json")
    parser.add_argument("--solve", action="store_true", help="Allow a bounded slider gesture on the currently open dialog")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output directory already exists; choose a new path")
    args.output.mkdir(parents=True, mode=0o700)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logger = logging.getLogger("dmg-local-slider")
    context = SimpleNamespace(logger=logger, data_dir=args.output)
    config = {"auto_install_slider": False, "slider_python": args.python or ""}
    slider = SliderHandler(config, context)
    adb = main.AdbClient(args.adb, "emulator-6554", logger)

    class NoBusinessActions(BetaDriver):
        def tap(self, *_args, **_kwargs):
            raise BetaError("Local slider tool cannot tap business controls")
        def launch(self, **_kwargs):
            raise BetaError("Open the challenge manually; this tool never relaunches the app")

    driver = NoBusinessActions(adb, slider=slider)
    result = {"script_version": SCRIPT_VERSION, "solve_requested": args.solve,
              "credentials_entered": False, "checkin_clicked": False, "bindings_written": False,
              "production_touched": False, "live_captcha_verified": False}
    try:
        with main.ExclusiveFileLock(main.LOCK_PATH, 0, logger):
            result["environment"] = check_environment(adb)
            current = driver.read()
            result["initial_surface"] = current.summary()
            if current.name != "captcha":
                raise BetaError("请先在本地公测 App 手动打开滑块弹窗；本工具不输入或提交账号密码")
            if args.solve:
                slider.handle(driver)
                result["final_surface"] = driver.read().summary()
                result["live_captcha_verified"] = slider.outcome == "verified"
            else:
                slider.worker.prepare()
                current = slider.fresh(driver, "ready")
                result["measured_geometry"] = current.captcha_geometry.payload()
            result["ok"] = True
    except Exception as exc:
        result["ok"] = False
        result["error_class"] = type(exc).__name__
        result["message"] = str(exc) if isinstance(exc, BetaError) else "Local probe failed; raw output suppressed"
    finally:
        result["slider"] = slider.report()
        result["source_sha256"] = {name: hashlib.sha256((SCRIPT / "helpers" / name).read_bytes()).hexdigest()
                                   for name in ("beta_ui.py", "beta_app.py", "slider_runtime.py", "slider_solver.py")}
        output = args.output / "result.json"
        descriptor = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(run())

"""Verify XML housekeeping on the guest without launching or operating the App."""

import argparse
import importlib.util
import json
import logging
import os
import sys
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--script-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    sys.path.insert(0, str(args.script_dir))
    spec = importlib.util.spec_from_file_location("cleanup_verify", args.script_dir / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("cleanup-verify")
    adb = module.AdbClient("/opt/android-sdk/platform-tools/adb", module.LOCKED_SERIAL, logger)
    lifecycle, _ = module._build_lifecycle({}, adb.adb_path, adb.serial, logger)
    token = os.urandom(12).hex()
    old, fresh, link, directory = [f"{module.TASK_UI_HIERARCHY_PATH}.{9000000 + i}.{token}.xml" for i in range(1, 5)]
    unrelated = f"{module.TASK_UI_HIERARCHY_PATH}.cleanup-fixture-{token}.keep"
    results = {"app_launched": False, "checkin_executed": False}
    created_files = []
    created_directory = False

    def exists(flag, path):
        return adb.run("shell", "test", flag, path, check=False, sensitive=True).returncode == 0

    with module._sigterm_cleanup_guard(), module.ExclusiveFileLock(module.LOCK_PATH, 0, logger):
        try:
            assert lifecycle._device_state() == "absent", "emulator must be idle"
            lifecycle.ensure_ready()
            module._check_environment(adb)
            before = adb.run("shell", "cat", module.ACCOUNT_BINDING_PATH, sensitive=True).stdout
            for path in (old, fresh, link, directory, unrelated):
                assert not exists("-e", path) and not exists("-L", path)
            with tempfile.TemporaryDirectory(prefix="dmg-cleanup-verify-") as temp:
                fixture = Path(temp) / "fixture.xml"
                fixture.write_text("<fixture/>\n", encoding="utf-8")
                for path in (old, fresh, unrelated):
                    adb.run("push", str(fixture), path, sensitive=True)
                    created_files.append(path)
            adb.run("shell", "touch", "-t", "202001010000", old, unrelated, sensitive=True)
            adb.run("shell", "ln", "-s", unrelated, link, sensitive=True)
            created_files.append(link)
            adb.run("shell", "mkdir", directory, sensitive=True)
            created_directory = True
            adb.run("shell", "touch", "-t", "202001010000", directory, sensitive=True)
            results["first"] = module._cleanup_stale_task_xml(adb)
            results["old_removed"] = not exists("-e", old)
            results["fresh_kept"] = exists("-f", fresh)
            results["symlink_kept"] = exists("-L", link)
            results["directory_kept"] = exists("-d", directory)
            results["unrelated_kept"] = exists("-f", unrelated)
            results["binding_unchanged"] = before == adb.run("shell", "cat", module.ACCOUNT_BINDING_PATH, sensitive=True).stdout
            results["second"] = module._cleanup_stale_task_xml(adb)
            assert all(results[key] for key in ("old_removed", "fresh_kept", "symlink_kept", "directory_kept", "unrelated_kept", "binding_unchanged"))
            assert results["first"]["removed"] >= 1
            assert results["second"]["removed"] == 0
        finally:
            if lifecycle.started_by_run:
                try:
                    # Exact, newly-created fixture paths only; never recurse.
                    if created_files:
                        adb.run("shell", "rm", "-f", *created_files, check=False, sensitive=True)
                    if created_directory:
                        adb.run("shell", "rmdir", directory, check=False, sensitive=True)
                finally:
                    lifecycle.stop()
            results["emulator"] = lifecycle.report()
            args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()

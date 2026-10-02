"""Offline Linux smoke test for evidence only. Never connects to ADB or runs the app."""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from PIL import Image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--script-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(args.script_dir.resolve()))
    from helpers import failure_evidence as module

    logger = logging.getLogger("synthetic-evidence-probe")
    logger.addHandler(logging.StreamHandler())

    def collector(directory):
        item = module.FailureEvidence(SimpleNamespace(data_dir=directory, run_id=0, instance_id=0),
                                      logger, package="com.shizi.tool.p3", version="1.2.13")
        item.python = Path(sys.executable)
        return item

    checks = {}
    buffer = io.BytesIO()
    Image.new("RGB", (720, 1280), "white").save(buffer, format="PNG")
    evidence = collector(args.output / "synthetic-fixture")
    evidence.stage("checkin_verify_fixture")
    evidence.frame(buffer.getvalue())
    evidence.hierarchy('<hierarchy><node text="secret@example.com" content-desc="金币" password="true" bounds="[1,2][3,4]"/></hierarchy>')
    evidence.capture("failure", RuntimeError("PASSWORD MUST NOT BE STORED"))
    folder = Path(evidence.bundles[-1]["path"])
    summary = json.loads((folder / "summary.json").read_text())
    assert len(summary["frames"]) == 1, summary
    with Image.open(folder / "frame-0.png") as frame:
        assert frame.getpixel((250, 520)) == (0, 0, 0)
        assert frame.getpixel((360, 247)) == (255, 255, 255)
        assert frame.getpixel((450, 1210)) == (255, 255, 255)
    for file in folder.iterdir():
        assert file.stat().st_mode & 0o777 == 0o600
        assert b"secret@example.com" not in file.read_bytes()
        assert b"PASSWORD" not in file.read_bytes()
    assert folder.stat().st_mode & 0o777 == 0o700
    assert evidence.root.stat().st_mode & 0o777 == 0o700
    checks["masked_image_tree_permissions_correlation"] = True
    checks["source_sha256"] = summary["script_sha256"]

    with tempfile.TemporaryDirectory(dir=args.output, prefix="retention-fixtures-") as temporary:
        base = Path(temporary)

        def owned(item, index, *, size=0, age=0):
            target = item.root / f"event-20260907T000000Z-run-{index}-failure-00000000"
            target.mkdir(parents=True)
            (target / ".owned-v1").write_bytes(module.OWNED)
            (target / "summary.json").write_bytes(b"x" * size)
            os.utime(target, (time.time() - age, time.time() - age))
            return target

        item = collector(base / "age-count")
        for index in range(24):
            owned(item, index, age=8 * 86400 if index == 0 else index)
        assert item.cleanup() == 4
        assert len(list(item.root.iterdir())) == 20
        checks["seven_day_twenty_bundle_retention"] = True

        item = collector(base / "size")
        owned(item, 1, size=26 * 1024 * 1024, age=10)
        newest = owned(item, 2, size=26 * 1024 * 1024, age=1)
        assert item.cleanup() == 1 and newest.exists()
        checks["fifty_mib_retention"] = True

        item = collector(base / "links")
        link_folder = owned(item, 1)
        sentinel = base / "account-sentinel"
        sentinel.write_text("PRESERVE")
        (link_folder / "frame-0.png").symlink_to(sentinel)
        os.utime(link_folder, (time.time() - 8 * 86400, time.time() - 8 * 86400))
        assert item.cleanup() == 0 and sentinel.read_text() == "PRESERVE"
        checks["linux_symlink_preserved"] = True

        item = collector(base / "credentials")
        item.frame(buffer.getvalue())
        item.credentials(True)
        item.frame(buffer.getvalue())
        item.capture("failure", RuntimeError())
        assert not list(item.root.rglob("*.png"))
        checks["credentials_no_images"] = True

        item = collector(base / "fast-exit")
        item.frame(buffer.getvalue())
        try:
            with item.guard(object()):
                raise SystemExit(143)
        except SystemExit as exc:
            assert exc.code == 143
        assert item.bundles and not list(item.root.rglob("*.png"))
        checks["signal_cached_metadata_only"] = True

    result = {"ok": True, "kind": "synthetic_offline_probe", "adb_calls": 0, "emulator_started": False,
              "business_run_created": False, "checkin_executed": False, "checks": checks}
    (args.output / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()

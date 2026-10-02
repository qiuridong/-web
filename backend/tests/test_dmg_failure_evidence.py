"""Failure bundles are bounded, private and never change business/cleanup outcomes."""

import importlib.util
import json
import logging
import os
import struct
import subprocess
import sys
import time
import zlib
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_dmg_navigation_evidence import load_main

IMAGE_PYTHON = os.environ.get("DMG_EVIDENCE_PYTHON", sys.executable)


def png_fixture():
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 720, 1280, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"private\x00secret@example.com")
            + chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff\xff\xff" * 720) * 1280))
            + chunk(b"IEND", b""))


@pytest.fixture
def evidence(tmp_path):
    main = load_main()
    value = main.FailureEvidence(SimpleNamespace(data_dir=tmp_path, run_id=156, instance_id=5),
                                 logging.getLogger("evidence-test"), package=main.PACKAGE, version="1.2.13")
    value.python = Path(IMAGE_PYTHON)
    return value


def read_summary(evidence):
    return json.loads((Path(evidence.bundles[-1]["path"]) / "summary.json").read_text("utf-8"))


@pytest.mark.skipif("DMG_EVIDENCE_PYTHON" not in os.environ and importlib.util.find_spec("PIL") is None,
                    reason="Image test needs DMG_EVIDENCE_PYTHON pointing to the existing Pillow runtime")
def test_bundle_correlation_redaction_and_permissions(evidence):
    evidence.stage("checkin_verify")
    evidence.click_state = "command_returned"
    evidence.frame(png_fixture())
    evidence.hierarchy('<hierarchy><node text="secret@example.com" content-desc="金币" resource-id="TOKEN" bounds="[1,2][3,4]" password="true"/></hierarchy>')
    evidence.observe("visual", {"surface": "unknown", "password": "PASSWORD"})
    evidence.capture("failure", RuntimeError("PASSWORD"))
    folder = Path(evidence.bundles[0]["path"])
    summary = read_summary(evidence)
    assert summary["run_id"] == 156 and summary["instance_id"] == 5
    assert summary["checkin_click_state"] == "command_returned"
    assert len(summary["script_sha256"]) == 64
    assert summary["tree"]["source"].startswith("cached_last_confirmed")
    assert len(summary["frames"]) == 1, summary
    for path in folder.iterdir():
        assert b"secret@example.com" not in path.read_bytes()
        assert b"PASSWORD" not in path.read_bytes()
        assert b"TOKEN" not in path.read_bytes()
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
    if os.name != "nt":
        assert folder.stat().st_mode & 0o777 == 0o700
    probe = subprocess.run([IMAGE_PYTHON, "-c", "from PIL import Image; import sys; im=Image.open(sys.argv[1]); assert im.getpixel((10,10)) == (0,0,0); assert im.getpixel((400,180)) == (0,0,0); assert im.getpixel((250,520)) == (0,0,0); assert im.getpixel((360,247)) == (255,255,255); assert im.getpixel((450,1210)) == (255,255,255); assert not im.info", str(folder / "frame-0.png")], capture_output=True, timeout=10)
    assert probe.returncode == 0, probe.stderr


def test_credential_frames_are_cleared_and_never_saved(evidence):
    evidence.frame(png_fixture())
    evidence.credentials(True)
    evidence.frame(png_fixture())
    assert not evidence.frames
    evidence.capture("failure", RuntimeError("fixture"))
    assert read_summary(evidence)["images_suppressed_for_credentials"]
    assert not list(evidence.root.rglob("*.png"))
    evidence.credentials(False)
    evidence.frame(png_fixture())
    assert len(evidence.frames) == 1


def test_render_failure_has_no_raw_fallback(evidence):
    evidence.python = Path("missing-image-python")
    evidence.frame(png_fixture())
    evidence.capture("failure", RuntimeError("original"))
    summary = read_summary(evidence)
    assert not summary["frames"]
    assert summary["collection_errors"][0]["part"] == "image_redaction"
    assert not list(evidence.root.rglob("*.png"))


def test_oversize_frame_and_invalid_tree_are_not_retained(evidence):
    evidence.frame(b"x" * (4 * 1024 * 1024 + 1))
    evidence.hierarchy("broken XML")
    assert not evidence.frames and evidence.tree is None
    assert evidence.events[-1]["kind"] == "tree_redaction_failed"


def test_no_bundle_is_created_when_guard_succeeds(evidence):
    with evidence.guard(object()):
        evidence.frame(png_fixture())
        evidence.record("success_fixture")
    assert not evidence.root.exists()


def test_fast_signal_exit_uses_no_adb_or_image_process(evidence, monkeypatch):
    module = sys.modules[type(evidence).__module__]
    monkeypatch.setattr(module.subprocess, "run", lambda *_a, **_k: pytest.fail("no subprocess on fast exit"))
    evidence.frame(png_fixture())
    with pytest.raises(SystemExit) as raised, evidence.guard(object()):
        raise SystemExit(143)
    assert raised.value.code == 143
    assert read_summary(evidence)["fast_exit"]
    assert read_summary(evidence)["frames"] == []


def test_ring_and_capture_count_are_bounded(evidence):
    for index in range(150):
        evidence.record("fixture", number=index)
        evidence.frame(str(index).encode())
    assert len(evidence.events) == 100
    assert len(evidence.frames) == 3
    evidence.frames.clear()
    for _ in range(3):
        evidence.capture("recovery", RuntimeError())
        evidence.capture("failure", RuntimeError())
    assert len(evidence.bundles) == 2
    assert evidence.events[0]["number"] == 50


def test_only_allowlisted_runtime_summary_is_persisted(evidence):
    class Adb:
        def screenshot(self, **_kwargs):
            raise TimeoutError("PASSWORD")

        def run(self, *_args, **kwargs):
            assert 0 < kwargs["timeout"] <= 2
            return subprocess.CompletedProcess([], 0, "mCurrentFocus=Window{com.shizi.tool.p3/MainActivity}\nDispatchEnabled: true\nDispatchFrozen: false\nPASSWORD FATAL EXCEPTION TOKEN", "PASSWORD")

    evidence.capture("failure", RuntimeError(), adb=Adb())
    summary = read_summary(evidence)
    assert summary["window"]["target_focused"]
    assert summary["input"]["dispatch_enabled"]
    assert not summary["input"]["dispatch_frozen"]
    assert summary["logcat"]["counts"]["FATAL EXCEPTION"] == 1
    assert "PASSWORD" not in json.dumps(summary)


def make_owned(evidence, index, *, size=0, age=0):
    module = sys.modules[type(evidence).__module__]
    folder = evidence.root / f"event-20260907T000000Z-run-{index}-failure-00000000"
    folder.mkdir(parents=True)
    (folder / ".owned-v1").write_bytes(module.OWNED)
    (folder / "summary.json").write_bytes(b"x" * size)
    os.utime(folder, (time.time() - age, time.time() - age))
    return folder


def test_cleanup_age_count_and_no_success_artifacts(evidence):
    assert evidence.cleanup() == 0 and not evidence.root.exists()
    old = make_owned(evidence, 1, age=8 * 86400)
    for index in range(2, 25):
        make_owned(evidence, index, age=100 - index)
    assert evidence.cleanup() == 4
    assert not old.exists()
    assert len(list(evidence.root.iterdir())) == 20
    assert evidence.cleanup() == 0


def test_cleanup_total_byte_limit(evidence, monkeypatch):
    module = sys.modules[type(evidence).__module__]
    monkeypatch.setattr(module, "KEEP_BYTES", 200)
    old = make_owned(evidence, 1, size=100, age=5)
    new = make_owned(evidence, 2, size=100, age=1)
    assert evidence.cleanup() == 1
    assert not old.exists() and new.exists()


@pytest.mark.parametrize("unowned", ["unknown_file", "child_dir", "wrong_marker", "symlink"])
def test_cleanup_never_deletes_unowned_or_linked_content(evidence, unowned):
    folder = make_owned(evidence, 1, age=8 * 86400)
    sentinel = evidence.root.parent / "account-binding.json"
    sentinel.write_text("PRESERVE", encoding="utf-8")
    if unowned == "unknown_file":
        (folder / "manual-note.txt").write_text("PRESERVE", encoding="utf-8")
    elif unowned == "child_dir":
        (folder / "nested").mkdir()
    elif unowned == "wrong_marker":
        (folder / ".owned-v1").write_text("different", encoding="utf-8")
    else:
        try:
            (folder / "frame-0.png").symlink_to(sentinel)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("Windows session lacks symlink privilege; exercised on Linux")
            raise
    os.utime(folder, (time.time() - 8 * 86400, time.time() - 8 * 86400))
    assert evidence.cleanup() == 0
    assert folder.exists() and sentinel.read_text("utf-8") == "PRESERVE"


def test_disk_failure_does_not_replace_original(evidence, monkeypatch):
    monkeypatch.setattr(evidence, "_write", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(RuntimeError, match="original"), evidence.guard(None):
        raise RuntimeError("original")
    assert not evidence.bundles


def test_bad_context_never_creates_fallback_directory():
    main = load_main()
    evidence = main.FailureEvidence(SimpleNamespace(), logging.getLogger("fixture"), package=main.PACKAGE, version="1.2.13")
    evidence.capture("failure", RuntimeError())
    assert not evidence.bundles and evidence.root is None


def test_failure_captured_before_worker_exit_and_emulator_stop(tmp_path, monkeypatch):
    main = load_main()
    events = []

    @contextmanager
    def locked(*_args):
        yield

    class Lifecycle:
        avd_name = "poc34"
        started_by_run = True

        def ensure_ready(self):
            pass

        def stop(self):
            assert list((tmp_path / "failure-evidence").glob("*/summary.json"))
            events.append("stop")

        def report(self):
            return {"stopped": True}

    class Worker:
        def __init__(self, *_args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            assert list((tmp_path / "failure-evidence").glob("*/summary.json"))
            events.append("worker_close")

    monkeypatch.setattr(main, "ensure_ocr_runtime", lambda *_: (Path(IMAGE_PYTHON), Path("solver"), Path("assets")))
    monkeypatch.setattr(main, "_build_lifecycle", lambda *_: (Lifecycle(), 0))
    monkeypatch.setattr(main, "ExclusiveFileLock", locked)
    monkeypatch.setattr(main, "_check_environment", lambda _: {})
    monkeypatch.setattr(main, "_cleanup_stale_task_xml", lambda _: {})
    monkeypatch.setattr(main, "_read_account_binding", lambda _: None)
    monkeypatch.setattr(main, "OcrWorker", Worker)
    monkeypatch.setattr(main, "_launch_app", lambda _: (_ for _ in ()).throw(main.ScriptError("original failure")))
    monkeypatch.setattr(main.AdbClient, "screenshot", lambda *_a, **_k: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr(main.AdbClient, "run", lambda *_a, **_k: subprocess.CompletedProcess([], 0, "", ""))
    result = main._run_legacy({"account": "fixture@example.com"}, SimpleNamespace(data_dir=tmp_path, run_id=156, instance_id=5, logger=logging.getLogger("fixture")))
    assert not result.success and result.message == "original failure"
    assert events == ["worker_close", "stop"]
    assert len(result.data["diagnostics"]) == 1


def test_recovery_keeps_first_failure_before_restart(evidence):
    main = load_main()
    adb = SimpleNamespace(evidence=evidence, logger=evidence.logger,
                          run=lambda *_a, **_k: subprocess.CompletedProcess([], 0, "", ""))
    calls = []

    def action():
        calls.append("action")
        if len(calls) == 1:
            raise main.ScriptError("fixture navigation")
        return "success"

    def recover():
        assert len(evidence.bundles) == 1

    assert main._navigation_with_recovery(adb, action, recover, [1]) == "success"
    assert read_summary(evidence)["kind"] == "recovery"

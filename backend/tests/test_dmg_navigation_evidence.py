"""Navigation evidence must be current, actionable and free of stale dumps."""

import importlib.util
import logging
import subprocess
import sys
from pathlib import Path

import pytest


def load_main():
    root = Path(__file__).resolve().parents[2] / "scripts/dmgongheguo"
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("dmg_evidence_test", root / "main.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


STALE_CHANNEL = '''<hierarchy><node package="com.shizi.tool.p3"
 class="android.widget.Button" content-desc="频道&#10;Tab 2 of 4"
 selected="true" clickable="true" enabled="true"
 bounds="[180,1167][360,1269]" /></hierarchy>'''


@pytest.mark.parametrize("message", [
    "ERROR: could not get idle state.",
    "ERROR: null root node returned by UiTestAutomationBridge.",
    "",
])
def test_zero_exit_dump_error_never_reads_previous_channel(message):
    main = load_main()

    class Adb:
        logger = logging.getLogger("test-navigation")

        def __init__(self):
            self.reads = 0

        def run(self, *args, **kwargs):
            if "uiautomator" in args:
                return subprocess.CompletedProcess(args, 0, "", message)
            if args[:2] == ("shell", "cat"):
                self.reads += 1
                return subprocess.CompletedProcess(args, 0, STALE_CHANNEL, "")
            return subprocess.CompletedProcess(args, 0, "", "")

    adb = Adb()
    result = main._read_task_accessibility(adb)
    assert result["surface"] == "unknown"
    assert result["selected_tab"] == ""
    assert result["proof"] == "dump_unconfirmed"
    assert adb.reads == 0


def test_dump_path_is_unique_and_removed_after_each_probe():
    main = load_main()

    class Adb:
        logger = logging.getLogger("test-navigation")

        def __init__(self):
            self.paths = []
            self.removed = []

        def run(self, *args, **kwargs):
            if "uiautomator" in args:
                path = args[-1]
                self.paths.append(path)
                return subprocess.CompletedProcess(args, 0, f"UI hierchary dumped to: {path}\n", "")
            if args[:2] == ("shell", "cat"):
                assert args[2] == self.paths[-1]
                return subprocess.CompletedProcess(args, 0, STALE_CHANNEL, "")
            if args[:3] == ("shell", "rm", "-f"):
                self.removed.append(args[-1])
            return subprocess.CompletedProcess(args, 0, "", "")

    adb = Adb()
    for _ in range(2):
        assert main._read_task_accessibility(adb)["selected_tab"] == "channel"
    assert len(set(adb.paths)) == 2
    assert adb.removed == adb.paths


def test_dump_timeout_returns_evidence_without_losing_navigation_budget():
    main = load_main()

    class Adb:
        logger = logging.getLogger("test-navigation")

        def run(self, *args, **kwargs):
            if "uiautomator" in args:
                raise main.AdbError("ADB 执行失败: TimeoutExpired")
            return subprocess.CompletedProcess(args, 0, "", "")

    result = main._read_task_accessibility(Adb())
    assert result["surface"] == "unknown"
    assert result["selected_tab"] == ""
    assert result["proof"] == "dump_adb_error"


def test_task_loading_with_six_null_dumps_does_not_reclick_stale_channel(monkeypatch):
    """Replay run 138's surface sequence with the observed exit=0/null-root defect."""
    main = load_main()
    clock = [0.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(main.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    class Adb:
        logger = logging.getLogger("test-navigation")

        def __init__(self):
            self.dumps = 0
            self.taps = []

        def screenshot(self):
            return b"my" if not self.taps else b"loading-task"

        def tap(self, x, y):
            self.taps.append((x, y))

        def run(self, *args, **kwargs):
            if "uiautomator" in args:
                self.dumps += 1
                if self.dumps <= 6:
                    return subprocess.CompletedProcess(args, 0, "", "ERROR: null root node returned by UiTestAutomationBridge.")
                return subprocess.CompletedProcess(args, 0, f"UI hierchary dumped to: {args[-1]}\n", "")
            if args[:2] == ("shell", "cat"):
                # The legacy fixed path still contains a channel snapshot on failure.
                xml = STALE_CHANNEL if self.dumps <= 6 else '''<hierarchy>
                    <node content-desc="签到" class="android.widget.Button" clickable="true"
                    bounds="[274,162][446,330]" />
                    <node content-desc="任务&#10;Tab 3 of 4" selected="true"
                    bounds="[360,1167][540,1269]" /></hierarchy>'''
                return subprocess.CompletedProcess(args, 0, xml, "")
            return subprocess.CompletedProcess(args, 0, "", "")

    class Worker:
        def request(self, mode, png):
            return {"surface": "my_logged_in" if png == b"my" else "unknown"}

    adb = Adb()
    surface, evidence, _ = main._navigate_task(adb, Worker())
    assert surface == "task_ready"
    assert evidence["semantic_proof"] == "accessibility_signin_button"
    assert adb.dumps == 7
    assert adb.taps == [(450, 1210)]

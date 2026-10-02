"""Only expired, owned, regular XML files are eligible for startup cleanup."""

import logging
import subprocess

import pytest

from tests.test_dmg_navigation_evidence import load_main

NOW = 1_788_662_400
PREFIX = "/data/local/tmp/.dmgongheguo-task-ui.xml"


def name(index=1):
    return f"{PREFIX}.{index}.{index:024x}.xml"


def test_candidates_keep_fresh_boundary_future_unrelated_and_traversal_files():
    main = load_main()
    cutoff = NOW - 86400
    lines = [str(NOW)]
    entries = [
        (cutoff - 1, name()),
        (cutoff - 10, PREFIX),
        (cutoff, name(2)),
        (NOW - 1, name(3)),
        (NOW + 1, name(4)),
        (1, "/data/local/tmp/.dmgongheguo-account-binding-v1.json"),
        (1, "/data/local/tmp/.dmg-diagnostic-fresh.xml"),
        (1, PREFIX + ".bak"),
        (1, PREFIX + ".1.;echo bad.xml"),
        (1, "/data/local/tmp/../" + name().split("/")[-1]),
        (1, "/sdcard/" + name().split("/")[-1]),
        (1, name() + "/nested.xml"),
        (-1, name(5)),
    ]
    lines.extend(f"{mtime}|{path}" for mtime, path in entries)
    actual_cutoff, candidates = main._stale_task_xml_candidates("\n".join(lines))
    assert actual_cutoff == cutoff
    assert candidates == [PREFIX, name()]


@pytest.mark.parametrize("inventory", ["", "not-a-time\n", "0\n", "-42\n"])
def test_invalid_guest_clock_fails_closed(inventory):
    main = load_main()
    with pytest.raises(ValueError):
        main._stale_task_xml_candidates(inventory)


def test_cleanup_rechecks_type_symlink_age_and_limits_each_batch():
    main = load_main()

    class Adb:
        logger = logging.getLogger("cleanup-test")

        def __init__(self):
            self.commands = []

        def run(self, *args, **kwargs):
            assert args[0] == "shell" and kwargs["sensitive"] is True
            self.commands.append(args[1])
            if len(self.commands) == 1:
                inventory = str(NOW) + "\n" + "\n".join(
                    f"{NOW - 90000 + i}|{name(i)}" for i in range(1, 104)
                )
                return subprocess.CompletedProcess(args, 0, inventory, "")
            return subprocess.CompletedProcess(args, 0, "\n".join(
                f"removed|{name(i)}" for i in range(1, 101)
            ), "")

    adb = Adb()
    result = main._cleanup_stale_task_xml(adb)
    assert result == {"status": "ok", "removed": 100, "skipped": 0, "failed": 0, "deferred": 3}
    scan, deletion = adb.commands
    for command in [scan, deletion]:
        assert '[ -f "$path" ] && [ ! -L "$path" ]' in command
    assert f'-lt {NOW - 86400}' in deletion
    assert name(100) in deletion and name(101) not in deletion
    assert "rm -f" in deletion and "rm -r" not in deletion


def test_empty_inventory_skips_delete():
    main = load_main()

    class Adb:
        logger = logging.getLogger("cleanup-test")

        def run(self, *args, **kwargs):
            assert "date +%s" in args[1]
            return subprocess.CompletedProcess(args, 0, str(NOW) + "\n", "")

    assert main._cleanup_stale_task_xml(Adb())["removed"] == 0


@pytest.mark.parametrize("mode", ["exit", "exception", "clock"])
def test_scan_failure_is_visible_and_never_deletes(mode, caplog):
    main = load_main()

    class Adb:
        logger = logging.getLogger("cleanup-test")

        def run(self, *args, **kwargs):
            assert "rm -f" not in args[1]
            if mode == "exception":
                raise main.AdbError("disconnected")
            return subprocess.CompletedProcess(args, 1 if mode == "exit" else 0, "bad", "")

    assert main._cleanup_stale_task_xml(Adb())["status"] == "scan_failed"
    assert "下次运行重试" in caplog.text


def test_partial_deletion_reports_actual_outcomes(caplog):
    main = load_main()

    class Adb:
        logger = logging.getLogger("cleanup-test")

        def run(self, *args, **kwargs):
            if "date +%s" in args[1]:
                return subprocess.CompletedProcess(args, 0, f"{NOW}\n1|{name(1)}\n1|{name(2)}\n1|{name(3)}", "")
            return subprocess.CompletedProcess(args, 0, f"removed|{name(1)}\nskipped|{name(2)}\nfailed|{name(3)}", "")

    assert main._cleanup_stale_task_xml(Adb()) == {
        "status": "partial", "removed": 1, "skipped": 1, "failed": 1, "deferred": 0,
    }
    assert "failed=1" in caplog.text


def test_current_xml_delete_failure_is_logged(caplog):
    main = load_main()

    class Adb:
        logger = logging.getLogger("cleanup-test")

        def run(self, *args, **kwargs):
            return subprocess.CompletedProcess(args, 1, "", "")

    assert main._read_task_accessibility(Adb())["proof"] == "dump_failed"
    assert "本次临时 XML 删除失败" in caplog.text


def test_cleanup_runs_once_under_lock_after_contract_before_app(monkeypatch):
    from contextlib import contextmanager
    from pathlib import Path
    from types import SimpleNamespace

    main = load_main()
    events = []

    @contextmanager
    def locked(*_args):
        events.append("lock")
        try:
            yield
        finally:
            events.append("unlock")

    class Lifecycle:
        avd_name = "poc34"
        started_by_run = True

        def ensure_ready(self):
            events.append("ready")

        def stop(self):
            events.append("stop")

        def report(self):
            return {"stopped": "stop" in events}

    def stop_before_app(*_args):
        raise main.ScriptError("fixture stops before business actions")

    monkeypatch.setattr(main, "ensure_ocr_runtime", lambda *_: (Path("py"), Path("solver"), Path("assets")))
    monkeypatch.setattr(main, "_build_lifecycle", lambda *_: (Lifecycle(), 0))
    monkeypatch.setattr(main, "ExclusiveFileLock", locked)
    monkeypatch.setattr(main, "_check_environment", lambda _: events.append("contract"))
    monkeypatch.setattr(main, "_cleanup_stale_task_xml", lambda _: events.append("cleanup"))
    monkeypatch.setattr(main, "_expected_binding", stop_before_app)
    result = main._run_legacy({"account": "fixture@example.com"}, SimpleNamespace(
        run_id=1, instance_id=5, logger=logging.getLogger("cleanup-test"),
    ))
    assert result.success is False
    assert result.message == "fixture stops before business actions"
    assert events == ["lock", "ready", "contract", "cleanup", "stop", "unlock"]

"""Original-package 1.0.0.8 compatibility; the independent beta is not supported."""

import logging
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tests.test_dmgongheguo import load_main


class EnvironmentAdb:
    def __init__(self, package):
        self.package = package

    def run(self, *args, **kwargs):
        values = {
            ("get-state",): "device",
            ("shell", "getprop", "sys.boot_completed"): "1",
            ("shell", "wm", "size"): "Physical size: 720x1280",
            ("shell", "wm", "density"): "Physical density: 320",
            ("shell", "getprop", "ro.build.version.sdk"): "34",
            ("shell", "dumpsys", "package", "com.shizi.tool.p3"): self.package,
        }
        return subprocess.CompletedProcess(args, 0, values[args], "")


@pytest.mark.parametrize("version", ["1.0.0.7", "1.0.0.8"])
def test_environment_accepts_verified_releases_and_reports_actual_version(version):
    main = load_main()
    result = main._check_environment(EnvironmentAdb(f"    versionName={version}\n"))
    assert result["version"] == version
    assert result["api"] == 34


@pytest.mark.parametrize("package", [
    "    versionName=1.0.0.70\n",
    "    versionName=1.0.0.80\n",
    "    versionName=1.0.0.8-beta\n",
    "    versionName=1.0.8\n",  # Independent beta; not the stable 1.0.0.8.
    "    versionName=1.0.0.9\n",
    "Unable to find package: com.shizi.tool.p3\n",
    "    versionName=1.0.0.7\n    versionName=1.0.0.8\n",
    "log: previously installed versionName=1.0.0.8\n",
])
def test_environment_rejects_unknown_or_ambiguous_release(package):
    main = load_main()
    with pytest.raises(main.ScriptError, match="version="):
        main._check_environment(EnvironmentAdb(package))


def test_same_version_repeated_in_package_dump_is_unambiguous():
    main = load_main()
    result = main._check_environment(EnvironmentAdb(
        "    versionName=1.0.0.8\n    versionName=1.0.0.8\n"
    ))
    assert result["version"] == "1.0.0.8"


class NavigationAdb:
    logger = logging.getLogger("dmg-update")

    def __init__(self):
        self.taps = []
        self.keys = []

    def screenshot(self):
        return b"new-layout"

    def tap(self, x, y):
        self.taps.append((x, y))

    def key(self, keycode):
        self.keys.append(keycode)


class UnknownLayoutWorker:
    def request(self, *_):
        return {"surface": "unknown", "confidence": 0.0}


def advance_clock(main, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(main.time, "sleep", lambda delta: now.__setitem__(0, now[0] + delta))


@pytest.mark.parametrize("state,proof", [
    ("task_ready", "accessibility_signin_button"),
    ("task_signed", "accessibility_coin_balance"),
])
def test_new_task_layout_can_recover_without_a_preceding_nav_tap(monkeypatch, state, proof):
    main = load_main()
    advance_clock(main, monkeypatch)
    monkeypatch.setattr(main, "_read_task_accessibility", lambda _: {
        "surface": state, "proof": proof, "selected_tab": "task",
    })
    adb = NavigationAdb()
    surface, evidence, _ = main._navigate_task(adb, UnknownLayoutWorker())
    assert surface == state
    assert evidence["semantic_proof"] == proof
    assert adb.taps == []  # Navigation inspection is never a check-in action.


@pytest.mark.parametrize("tab", ["discover", "channel", "my"])
def test_initial_unknown_root_navigates_only_after_fresh_semantic_confirmation(monkeypatch, tab):
    main = load_main()
    advance_clock(main, monkeypatch)
    states = iter([
        {"surface": "unknown", "selected_tab": tab, "proof": "ambiguous_task_header"},
        {"surface": "task_ready", "selected_tab": "task", "proof": "accessibility_signin_button"},
    ])
    monkeypatch.setattr(main, "_read_task_accessibility", lambda _: next(states))
    adb = NavigationAdb()
    assert main._navigate_task(adb, UnknownLayoutWorker())[0] == "task_ready"
    assert adb.taps == [(450, 1210)]


@pytest.mark.parametrize("semantic", [
    {"surface": "unknown", "proof": "dump_failed", "selected_tab": ""},
    {"surface": "unknown", "proof": "ambiguous_task_header", "selected_tab": "task"},
    {"surface": "unknown", "proof": "invalid_xml"},
])
def test_unknown_layout_without_today_state_still_fails_closed(monkeypatch, semantic):
    main = load_main()
    advance_clock(main, monkeypatch)
    monkeypatch.setattr(main, "_read_task_accessibility", lambda _: semantic)
    adb = NavigationAdb()
    with pytest.raises(main.ScriptError, match="last=unknown"):
        main._navigate_task(adb, UnknownLayoutWorker())
    assert adb.taps == []


def interstitial_xml():
    return (Path(__file__).parent / "fixtures/dmgongheguo_ui/stable-1.0.0.8-interstitial.xml").read_text("utf-8")


def test_real_stable_interstitial_exposes_only_verified_close_target():
    main = load_main()
    assert main._task_surface_from_accessibility(interstitial_xml()) == {
        "surface": "interstitial_ad",
        "proof": "accessibility_interstitial_close",
        "selected_tab": "",
    }


def test_real_beizi_interstitial_requires_its_close_icon():
    main = load_main()
    path = Path(__file__).parent / "fixtures/dmgongheguo_ui/stable-1.0.0.8-beizi.xml"
    root = ET.fromstring(path.read_text("utf-8"))
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "interstitial_ad"
    for node in root.iter("node"):
        if node.get("resource-id", "").endswith("/beizi_interstitial_ad_close_iv"):
            node.set("resource-id", "other")
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "unknown"


def test_arbitrary_close_button_or_other_package_is_not_a_supported_ad():
    main = load_main()
    root = ET.fromstring(interstitial_xml())
    for node in root.iter("node"):
        node.set("package", "other.app")
    result = main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))
    assert result["surface"] == "unknown"
    assert result["proof"] == "ambiguous_task_header"


@pytest.mark.parametrize("attribute,value", [
    ("bounds", "[0,0][720,1280]"),
    ("bounds", "[700,253][780,303]"),
    ("bounds", "malformed"),
    ("enabled", "false"),
    ("clickable", "false"),
    ("package", "other.app"),
])
def test_ad_close_requires_enabled_bounded_target_in_our_package(attribute, value):
    main = load_main()
    root = ET.fromstring(interstitial_xml())
    close = next(n for n in root.iter("node") if n.get("resource-id", "").endswith("/tobid_interstitial_skip_ll"))
    close.set(attribute, value)
    result = main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))
    assert result["surface"] == "unknown"
    assert result["proof"] == "interstitial_close_unavailable"
    assert "close_point" not in result


@pytest.mark.parametrize("text", ["下载", "跳过 3 秒", "[REDACTED]", ""])
def test_ad_close_requires_exact_close_label(text):
    main = load_main()
    root = ET.fromstring(interstitial_xml())
    label = next(n for n in root.iter("node") if n.get("resource-id", "").endswith("/tobid_interstitial_skip_text"))
    label.set("text", text)
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "unknown"


def test_ambiguous_close_containers_do_not_pick_an_arbitrary_target():
    main = load_main()
    root = ET.fromstring(interstitial_xml())
    close = next(n for n in root.iter("node") if n.get("resource-id", "").endswith("/tobid_interstitial_skip_ll"))
    root.append(ET.fromstring(ET.tostring(close)))
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "unknown"


def test_ad_obscures_underlying_task_state_even_when_close_is_unavailable():
    main = load_main()
    root = ET.fromstring(interstitial_xml())
    ET.SubElement(root, "node", {"content-desc": "金币", "bounds": "[333,267][387,305]"})
    ET.SubElement(root, "node", {"content-desc": "40", "bounds": "[327,185][393,267]"})
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "interstitial_ad"
    for node in root.iter("node"):
        if node.get("resource-id", "").endswith("/tobid_interstitial_skip_ll"):
            node.set("enabled", "false")
    assert main._task_surface_from_accessibility(ET.tostring(root, encoding="unicode"))["surface"] == "unknown"


def test_verified_close_is_bounded_and_never_clicks_download(monkeypatch):
    main = load_main()
    advance_clock(main, monkeypatch)
    semantic = main._task_surface_from_accessibility(interstitial_xml())
    adb = NavigationAdb()
    budget = [3]
    for _ in range(3):
        assert main._close_verified_interstitial(adb, semantic, budget)
    with pytest.raises(main.ScriptError, match="安全上限"):
        main._close_verified_interstitial(adb, semantic, budget)
    assert adb.keys == ["4"] * 3
    assert adb.taps == []


@pytest.mark.parametrize("phase", ["startup", "my", "task", "login_outcome", "checkin_outcome", "task_state"])
def test_interstitial_recovery_rechecks_destination_without_business_click(monkeypatch, phase):
    main = load_main()
    advance_clock(main, monkeypatch)
    semantic = main._task_surface_from_accessibility(interstitial_xml())
    adb = NavigationAdb()

    class Worker:
        def request(self, *_):
            return {"surface": "my_logged_in" if adb.keys and phase in {"startup", "my", "login_outcome"} else "unknown"}

    def read(_):
        return {"surface": "task_signed", "proof": "accessibility_coin_balance", "selected_tab": "task"} if adb.keys else semantic

    monkeypatch.setattr(main, "_read_task_accessibility", read)
    if phase == "startup":
        main._dismiss_announcements(adb, Worker())
    elif phase == "my":
        assert main._navigate_my(adb, Worker())[0] == "my_logged_in"
    elif phase == "task":
        assert main._navigate_task(adb, Worker())[0] == "task_signed"
    elif phase == "login_outcome":
        assert main._wait_login_outcome(adb, Worker())[0] == "my_logged_in"
    elif phase == "task_state":
        assert main._wait_task_semantic_surface(adb)[0] == "task_signed"
    else:
        assert main._wait_checkin_outcome(adb, Worker())["checked_in"] is True
    assert adb.keys == ["4"]
    assert adb.taps == []

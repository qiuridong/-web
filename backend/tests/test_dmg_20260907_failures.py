"""Regressions for Sep 7: mode-toggle races and post-click visual-only waiting."""

import logging

import pytest

from tests.test_dmg_navigation_evidence import load_main


def fake_clock(main, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(main.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


def test_email_mode_waits_for_target_not_just_visible_form(monkeypatch):
    main = load_main()
    now = fake_clock(main, monkeypatch)

    class Adb:
        logger = logging.getLogger("sep7")
        switched = None

        def __init__(self):
            self.taps = []

        def tap(self, x, y):
            self.taps.append((x, y))
            if (x, y) == (150, 746):
                self.switched = now[0]

        def screenshot(self):
            return b"form"

    adb = Adb()

    class Worker:
        def request(self, *_args):
            mode = "email" if adb.switched is not None and now[0] - adb.switched >= 6 else "phone"
            return {"surface": "login_form", "login_mode": mode}

    main._ensure_email_form(adb, Worker())
    assert adb.taps == [(235, 210), (150, 746)]


def test_unknown_login_mode_does_not_toggle_blindly(monkeypatch):
    main = load_main()
    fake_clock(main, monkeypatch)

    class Adb:
        logger = logging.getLogger("sep7")

        def __init__(self):
            self.taps = []

        def tap(self, x, y):
            self.taps.append((x, y))

        def screenshot(self):
            return b"form"

    class Worker:
        def request(self, *_args):
            return {"surface": "login_form", "login_mode": "unknown"}

    adb = Adb()
    with pytest.raises(main.ScriptError):
        main._ensure_email_form(adb, Worker())
    assert adb.taps == [(235, 210)]


@pytest.mark.parametrize("post_state", ["task_signed", "unknown"])
def test_post_click_uses_fresh_semantics_even_if_visual_stays_unknown(monkeypatch, post_state):
    main = load_main()
    fake_clock(main, monkeypatch)

    class Adb:
        logger = logging.getLogger("sep7")

        def __init__(self):
            self.taps = []

        def tap(self, x, y):
            self.taps.append((x, y))

        def screenshot(self):
            return b"unrecognized-task"

    class Worker:
        def request(self, *_args):
            return {"surface": "unknown", "confidence": 0.0}

    monkeypatch.setattr(main, "_navigate_task", lambda *_: ("task_ready", {}, b"task"))
    monkeypatch.setattr(main, "_wait_task_semantic_surface", lambda *_: ("task_ready", {"proof": "accessibility_signin_button"}))
    monkeypatch.setattr(main, "_read_task_accessibility", lambda *_: {
        "surface": post_state, "selected_tab": "task",
        "proof": "accessibility_coin_balance" if post_state == "task_signed" else "ambiguous_task_header",
    })
    adb = Adb()
    if post_state == "task_signed":
        result = main._perform_daily_checkin(adb, Worker())
        assert result["checked_in"] is True
        assert result["checkin_proof"] == "accessibility_coin_balance"
    else:
        with pytest.raises(main.ScriptError):
            main._perform_daily_checkin(adb, Worker())
    assert adb.taps == [(360, 247)]


def test_transient_ready_header_is_rechecked_before_signin(monkeypatch):
    main = load_main()
    now = fake_clock(main, monkeypatch)

    class Adb:
        logger = logging.getLogger("sep7")

    def semantic(_adb):
        state = "task_ready" if now[0] < 4 else "task_signed"
        return {"surface": state, "selected_tab": "task", "proof": state}

    monkeypatch.setattr(main, "_read_task_accessibility", semantic)
    surface, _ = main._wait_task_semantic_surface(Adb())
    assert surface == "task_signed"


def test_preclick_navigation_recovery_is_shared_and_bounded_once():
    from types import SimpleNamespace

    main = load_main()
    adb = SimpleNamespace(logger=logging.getLogger("sep7"))
    budget = [1]
    actions = []
    recoveries = []

    def flaky():
        actions.append(1)
        if len(actions) == 1:
            raise main.ScriptError("navigation unknown")
        return "ready"

    assert main._navigation_with_recovery(adb, flaky, lambda: recoveries.append(1), budget) == "ready"
    assert budget == [0] and len(recoveries) == 1

    def failure():
        raise main.ScriptError("still unknown")

    with pytest.raises(main.ScriptError, match="still unknown"):
        main._navigation_with_recovery(adb, failure, lambda: recoveries.append(1), budget)
    assert len(recoveries) == 1

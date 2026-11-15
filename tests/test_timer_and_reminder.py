"""
Tests for Native Reminders, Relative Time Parsing, and Ultra-Smooth TopTimerHUD.
"""

import time
import pytest
from datetime import datetime, timedelta
from PyQt6.QtWidgets import QApplication

from orchestra.tools.system_executor import parse_reminder_target, set_reminder_handler
from orchestra.ui.top_timer_hud import TopTimerHUD


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


def test_parse_reminder_target_relative_hours():
    prompt = "CAN U SET A REMINDER OF 1HR THAT I HAVE TO SEELP AFTER 1 HR"
    target_dt, duration_sec = parse_reminder_target(prompt, "", "")
    assert duration_sec == 3600.0
    diff = (target_dt - datetime.now()).total_seconds()
    assert 3590 <= diff <= 3610


def test_parse_reminder_target_minutes():
    target_dt, duration_sec = parse_reminder_target("remind me in 25 mins to check oven", "", "")
    assert duration_sec == 1500.0


def test_set_reminder_handler_executes_natively():
    prompt = "I HAVE TO SLEEP AFTER 1 HR"
    res = set_reminder_handler(prompt, "", "after 1 hr", persist_to_db=False)
    assert res["success"] is True
    assert "timer" in res
    assert res["timer"]["duration"] == 3600.0
    assert res["timer"]["title"] == prompt
    assert "Live countdown active at the top of your screen" in res["details"]


def test_top_timer_hud_lifecycle(qapp):
    timer = TopTimerHUD()
    timer.start_timer("Sleep Timer", 3600.0)
    assert timer.isVisible()
    assert timer.total_seconds == 3600.0
    assert timer.remaining_seconds > 0.0

    # Test pause and resume
    timer.pause_toggle()
    assert timer.is_paused is True
    timer.pause_toggle()
    assert timer.is_paused is False

    # Test dismissal
    timer.dismiss()
    assert not timer.isVisible()


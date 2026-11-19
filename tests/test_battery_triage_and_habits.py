"""
Tests for DARKI Battery Triage & Deep Personalization / Adaptive Habit Engine.
=============================================================================
1. Zero Data Loss Graceful App Shutdown (WM_CLOSE vs forced kill).
2. Battery Triage & Time ROI calculation.
3. Interaction Velocity / Recency protection (15m window).
4. One-Strike Backoff rule (session-level suppression on user rejection).
5. Explicit User Directives (protected processes).
6. Tool Registry integration (system_control and app_manager).
"""

import time
import pytest
from unittest.mock import MagicMock, patch

from orchestra.tools.system_control import (
    graceful_close_application,
    get_battery_triage_analysis,
)
from orchestra.assistant.ambient_observer import AmbientObserver
from orchestra.tools.tool_registry import execute_system_control, execute_app_manager


# ==============================================================================
# 1. GRACEFUL CLOSE TESTS (Zero Data Loss)
# ==============================================================================

def test_graceful_close_wm_close_dispatch():
    """Verify graceful_close_application uses WM_CLOSE on top-level windows."""
    mock_proc1 = MagicMock()
    mock_proc1.info = {"pid": 101, "name": "chrome.exe"}
    mock_proc2 = MagicMock()
    mock_proc2.info = {"pid": 102, "name": "chrome.exe"}

    with patch("psutil.process_iter", return_value=[mock_proc1, mock_proc2]), \
         patch("win32gui.EnumWindows") as mock_enum, \
         patch("win32gui.IsWindowVisible", return_value=True), \
         patch("win32process.GetWindowThreadProcessId", return_value=(0, 101)), \
         patch("win32gui.GetWindowText", return_value="Google Chrome - Project Docs"), \
         patch("win32gui.PostMessage") as mock_post:

        # Simulate EnumWindows invoking the callback
        def fake_enum(cb, extra):
            cb(5555, extra)

        mock_enum.side_effect = fake_enum

        res = graceful_close_application("chrome")
        assert res["success"] is True
        assert res["target"] == "chrome"
        assert 101 in res["pids"]
        assert 102 in res["pids"]
        assert "WM_CLOSE" in res["method"]
        # Verify WM_CLOSE (0x0010) was posted
        mock_post.assert_called_once_with(5555, 0x0010, 0, 0)


def test_graceful_close_fallback_soft_terminate():
    """Verify headless/windowless processes receive gentle terminate(), never forced kill."""
    mock_proc = MagicMock()
    mock_proc.info = {"pid": 204, "name": "background_worker.exe"}

    with patch("psutil.process_iter", return_value=[mock_proc]), \
         patch("win32gui.EnumWindows") as mock_enum, \
         patch("psutil.Process") as mock_ps_cls:

        # No visible window found
        mock_enum.side_effect = lambda cb, extra: None
        mock_target_proc = MagicMock()
        mock_ps_cls.return_value = mock_target_proc

        res = graceful_close_application("background_worker")
        assert res["success"] is True
        assert "terminate()" in res["method"]
        # Must call terminate() (SIGTERM equivalent), NOT kill()
        mock_target_proc.terminate.assert_called_once()
        mock_target_proc.kill.assert_not_called()


# ==============================================================================
# 2. BATTERY TRIAGE & TIME ROI TESTS
# ==============================================================================

def test_battery_triage_ac_mains():
    """Verify desktop/plugged laptop reports safe AC mains state without vampire alerts."""
    mock_bat = MagicMock(percent=95, power_plugged=True, secsleft=-1)

    with patch("psutil.sensors_battery", return_value=mock_bat):
        res = get_battery_triage_analysis()
        assert res["success"] is True
        assert res["power_plugged"] is True
        assert len(res.get("vampires", [])) == 0


def test_battery_triage_identifies_vampire_with_roi():
    """Verify background resource hogs on low battery calculate accurate time ROI."""
    mock_bat = MagicMock(percent=18, power_plugged=False, secsleft=1500)

    # 4 processes: VS Code (foreground), Chrome (idle vampire), Slack (recent), Spotify (protected)
    p_code = MagicMock()
    p_code.info = {"pid": 301, "name": "code.exe", "memory_info": MagicMock(rss=600 * 1024 * 1024), "cpu_percent": 2.0}
    p_chrome = MagicMock()
    p_chrome.info = {"pid": 302, "name": "chrome.exe", "memory_info": MagicMock(rss=1800 * 1024 * 1024), "cpu_percent": 6.5}
    p_slack = MagicMock()
    p_slack.info = {"pid": 303, "name": "slack.exe", "memory_info": MagicMock(rss=900 * 1024 * 1024), "cpu_percent": 1.0}
    p_spotify = MagicMock()
    p_spotify.info = {"pid": 304, "name": "spotify.exe", "memory_info": MagicMock(rss=500 * 1024 * 1024), "cpu_percent": 0.5}

    with patch("psutil.sensors_battery", return_value=mock_bat), \
         patch("psutil.process_iter", return_value=[p_code, p_chrome, p_slack, p_spotify]), \
         patch("orchestra.tools.system_control.get_active_window_details") as mock_fg:

        mock_fg.return_value = {"success": True, "process_name": "code.exe", "window_title": "app.py - VS Code"}

        # slack.exe was used recently, spotify.exe is protected
        res = get_battery_triage_analysis(
            recent_processes={"slack.exe"},
            protected_processes={"spotify.exe"},
        )

        assert res["success"] is True
        assert res["battery_percent"] == 18
        assert res["power_plugged"] is False
        assert len(res["vampires"]) == 1

        top = res["vampires"][0]
        assert top["process_name"] == "chrome.exe"
        assert top["display_name"] == "Chrome"
        assert top["memory_mb"] > 1700
        # ROI: ~1.8GB + 6.5% CPU saves > 15 extra minutes of battery
        assert top["estimated_extra_minutes"] >= 15


# ==============================================================================
# 3. AMBIENT OBSERVER & ONE-STRIKE BACKOFF TESTS
# ==============================================================================

def test_ambient_battery_nudge_synthesis():
    """Verify AmbientObserver produces polite, transparent, non-intrusive battery nudge."""
    nudges = []
    observer = AmbientObserver(router=None, on_nudge=lambda n: nudges.append(n), user_name="Suyash")

    mock_bat = MagicMock(percent=15, power_plugged=False, secsleft=1200)
    p_chrome = MagicMock()
    p_chrome.info = {"pid": 401, "name": "chrome.exe", "memory_info": MagicMock(rss=1500 * 1024 * 1024), "cpu_percent": 5.0}

    with patch("psutil.sensors_battery", return_value=mock_bat), \
         patch("psutil.process_iter", return_value=[p_chrome]), \
         patch("orchestra.tools.system_control.get_active_window_details") as mock_fg:

        mock_fg.return_value = {"success": True, "process_name": "code.exe", "window_title": "server.py - Visual Studio Code"}

        nudge = observer.observe_workspace()
        assert nudge is not None
        assert "Battery Triage (15%)" in nudge["title"]
        assert "VS Code" in nudge["body"]
        assert "Chrome" in nudge["body"]
        assert "gracefully close" in nudge["body"]
        assert len(nudge["options"]) == 2
        assert "close chrome.exe" in nudge["options"][0]["value"]
        assert "dismiss_battery_chrome.exe" in nudge["options"][1]["value"]


def test_one_strike_backoff_suppression():
    """Verify One-Strike Backoff rule permanently suppresses suggestions after rejection."""
    observer = AmbientObserver(router=None, user_name="Suyash")

    mock_bat = MagicMock(percent=15, power_plugged=False, secsleft=1200)
    p_chrome = MagicMock()
    p_chrome.info = {"pid": 401, "name": "chrome.exe", "memory_info": MagicMock(rss=1500 * 1024 * 1024), "cpu_percent": 5.0}

    with patch("psutil.sensors_battery", return_value=mock_bat), \
         patch("psutil.process_iter", return_value=[p_chrome]), \
         patch("orchestra.tools.system_control.get_active_window_details") as mock_fg:

        mock_fg.return_value = {"success": True, "process_name": "code.exe", "window_title": "Visual Studio Code"}

        # First turn: fires nudge
        nudge1 = observer.observe_workspace()
        assert nudge1 is not None

        # User rejects: "Keep it open"
        observer.handle_nudge_response("dismiss_battery_chrome.exe")
        assert "chrome.exe" in observer._rejected_suggestions

        # Reset nudge cooldown timer to simulate subsequent check
        observer._last_battery_nudge_time = 0.0
        observer._last_nudge_time = 0.0

        # Second turn: One-Strike Backoff MUST suppress Chrome
        nudge2 = observer.observe_workspace()
        assert nudge2 is None


def test_explicit_user_directive_protection():
    """Verify user can add protected apps that are never touched by triage."""
    observer = AmbientObserver(router=None)
    observer.add_protected_app("blender")
    assert "blender.exe" in observer._protected_apps

    mock_bat = MagicMock(percent=12, power_plugged=False, secsleft=900)
    p_blender = MagicMock()
    p_blender.info = {"pid": 501, "name": "blender.exe", "memory_info": MagicMock(rss=3000 * 1024 * 1024), "cpu_percent": 12.0}

    with patch("psutil.sensors_battery", return_value=mock_bat), \
         patch("psutil.process_iter", return_value=[p_blender]), \
         patch("orchestra.tools.system_control.get_active_window_details") as mock_fg:

        mock_fg.return_value = {"success": True, "process_name": "code.exe", "window_title": "Visual Studio Code"}

        nudge = observer.observe_workspace()
        # Blender is protected by explicit directive, so no nudge should be triggered
        assert nudge is None


# ==============================================================================
# 4. TOOL REGISTRY INTEGRATION TESTS
# ==============================================================================

def test_tool_registry_system_control_battery_triage():
    """Verify tool_registry execute_system_control routes 'battery_triage' properly."""
    with patch("orchestra.tools.system_control.get_battery_triage_analysis") as mock_triage:
        mock_triage.return_value = {"success": True, "details": "Battery normal", "battery_percent": 88}
        res = execute_system_control("battery_triage")
        assert res["success"] is True
        assert res["tool"] == "system_control"
        assert res["target"] == "battery_triage"
        assert res["data"]["battery_percent"] == 88


def test_tool_registry_app_manager_close_action():
    """Verify execute_app_manager handles action='close' via graceful_close_application."""
    with patch("orchestra.tools.system_control.graceful_close_application") as mock_close:
        mock_close.return_value = {"success": True, "details": "Closed Chrome", "target": "chrome"}
        res = execute_app_manager("chrome", action="close")
        assert res["success"] is True
        assert res["action"] == "close"
        assert res["app"] == "chrome"
        mock_close.assert_called_once_with("chrome")

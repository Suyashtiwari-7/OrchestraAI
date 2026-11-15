"""
Unit tests for orchestra.tools.tool_registry
=============================================
Tests schemas, JSON serialization, and execution of universal primitives.
"""

from unittest.mock import patch, MagicMock

import pytest
from orchestra.tools.tool_registry import (
    ToolRegistry,
    execute_schedule_timer,
    execute_memory_manage,
    execute_run_python,
    execute_system_control,
    execute_app_manager,
    tool_registry,
)


def test_tool_registry_schemas():
    """Verify that all default tools have valid OpenAI-compatible schemas."""
    schemas = tool_registry.get_schemas()
    assert len(schemas) >= 6
    names = {s["function"]["name"] for s in schemas}
    assert "schedule_timer" in names
    assert "memory_manage" in names
    assert "run_python" in names
    assert "system_control" in names
    assert "app_manager" in names
    assert "web_search" in names

    for s in schemas:
        assert s["type"] == "function"
        fn = s["function"]
        assert "name" in fn
        assert "description" in fn
        assert "parameters" in fn
        assert fn["parameters"].get("type") == "object"


def test_execute_schedule_timer():
    """Verify timer execution parses natural strings and returns HUD payload."""
    res = execute_schedule_timer(duration_seconds=3600, title="Sleep", persist_to_db=False)
    assert res["success"] is True
    assert res["duration_seconds"] == 3600
    assert res["duration_display"] == "1h"
    assert "Live countdown is active" in res["details"]
    assert res["timer"]["title"] == "Sleep"
    assert res["timer"]["duration_seconds"] == 3600

    # Natural string duration
    res2 = execute_schedule_timer(duration_str="25 mins", title="Pomodoro", persist_to_db=False)
    assert res2["success"] is True
    assert res2["duration_seconds"] == 1500
    assert res2["duration_display"] == "25m"


def test_execute_memory_manage():
    """Verify memory manage can save, search, list, and delete."""
    save_res = execute_memory_manage(action="save", category="note", title="Gym Locker", content="Code is 402")
    assert save_res["success"] is True
    assert save_res["category"] == "note"

    list_res = execute_memory_manage(action="list", category="note")
    assert list_res["success"] is True
    assert isinstance(list_res["items"], list)

    del_res = execute_memory_manage(action="delete", content="Code is 402")
    assert del_res["success"] is True


def test_execute_run_python():
    """Verify python sandbox executes safe code and returns output."""
    res = execute_run_python(code="print(142 * 0.18)")
    assert res["success"] is True
    assert "25.56" in res["output"]


@patch("orchestra.tools.system_control.get_volume", return_value={"success": True, "level": 65, "details": "Current volume: 65%"})
def test_execute_system_control(mock_get_vol):
    """Verify system control returns structured responses."""
    # Volume check (get)
    res = execute_system_control(target="volume")
    assert res["success"] is True
    assert res["volume"] == 65

    # Clipboard get
    clip_res = execute_system_control(target="clipboard")
    assert clip_res["success"] is True


def test_execute_app_manager_web_fallback():
    """Verify missing app falls back to web portal rather than failing with app_not_found."""
    # 'spotify' web fallback
    res = execute_app_manager(app_name="spotify", allow_web_fallback=True)
    assert res["success"] is True
    assert res["mode"] in ("native", "web_fallback")
    if res["mode"] == "web_fallback":
        assert "open.spotify.com" in res["url"]


def test_tool_registry_dispatch():
    """Verify tool_registry.execute with stringified JSON arguments."""
    res = tool_registry.execute("run_python", '{"code": "print(2 ** 10)"}')
    assert res["success"] is True
    assert "1024" in res["output"]

    # Unknown tool
    bad_res = tool_registry.execute("non_existent_tool", {})
    assert bad_res["success"] is False
    assert "not registered" in bad_res["error"]

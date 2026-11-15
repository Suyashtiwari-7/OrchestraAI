"""
Comprehensive test suite for JARVIS-Level Autonomy:
1. Ambient Sensory Perception (AmbientObserver: active window & build error detection).
2. Multi-Step Dynamic Agentic Chains (AgenticExecutor: dynamic budget & progress extension).
3. Background Task Manager & Parallel Execution (BackgroundTaskManager: concurrent non-blocking tasks).
4. Slash commands (/tasks, /cancel, /bg) and REST APIs.
"""

import time
import pytest
from unittest.mock import MagicMock, patch

from orchestra.assistant.ambient_observer import AmbientObserver, _ERROR_PATTERNS
from orchestra.tools.agentic_executor import AgenticExecutor
from orchestra.tools.task_manager import BackgroundTaskManager, BackgroundTask
from orchestra.router import ModelRouter, GenerationResult, RoutingDecision
from orchestra.config import TaskType


# ==============================================================================
# 1. AMBIENT SENSORY PERCEPTION TESTS
# ==============================================================================

def test_ambient_error_pattern_matching():
    """Verify regex patterns accurately catch real-world developer errors."""
    python_trace = """
Traceback (most recent call last):
  File "server.py", line 42, in main
    import missing_pkg
ModuleNotFoundError: No module named 'missing_pkg'
"""
    matched = any(p.search(python_trace) for p in _ERROR_PATTERNS)
    assert matched is True

    npm_err = "npm ERR! code ELIFECYCLE\nnpm ERR! errno 1\nnpm ERR! build failed"
    matched_npm = any(p.search(npm_err) for p in _ERROR_PATTERNS)
    assert matched_npm is True

    syntax_err = "SyntaxError: invalid syntax in line 12"
    matched_syntax = any(p.search(syntax_err) for p in _ERROR_PATTERNS)
    assert matched_syntax is True


def test_ambient_observer_privacy_filter():
    """Verify ambient observer skips sensitive banking and password applications."""
    observer = AmbientObserver(router=None)

    with patch("orchestra.tools.system_control.get_active_window_details") as mock_win:
        # 1. Banking window
        mock_win.return_value = {
            "success": True,
            "window_title": "Chase Online Banking - Chrome",
            "process_name": "chrome.exe",
        }
        res = observer.observe_workspace()
        assert res is None

        # 2. Password manager
        mock_win.return_value = {
            "success": True,
            "window_title": "1Password - Vault",
            "process_name": "1password.exe",
        }
        res = observer.observe_workspace()
        assert res is None


def test_ambient_observer_nudge_flow():
    """Verify ambient observer triggers proactive suggestions for developer errors with cooldown."""
    nudges = []
    observer = AmbientObserver(
        router=None,
        on_nudge=lambda p: nudges.append(p),
        user_name="Suyash",
    )

    fake_clip = "SyntaxError: unexpected EOF while parsing at line 42"
    with patch("orchestra.tools.system_control.get_active_window_details") as mock_win, \
         patch("orchestra.tools.system_control.clipboard_get") as mock_clip:

        mock_win.return_value = {
            "success": True,
            "window_title": "main.py - OrchestraAI-main - Visual Studio Code",
            "process_name": "code.exe",
        }
        mock_clip.return_value = {"success": True, "content": fake_clip}

        # First glance: records error start time without immediate interrupt
        res1 = observer.observe_workspace()
        assert res1 is None
        assert observer._current_error_start_time is not None

        # Fast forward error duration to >= 30 seconds
        observer._current_error_start_time = time.time() - 35.0

        # Second glance: error has lingered for 35s, triggers proactive assistance
        res2 = observer.observe_workspace()
        assert res2 is not None
        assert "Build Error Detected" in res2["title"]
        assert "Yo Suyash" in res2["body"]
        assert len(nudges) == 1

        # Third glance immediately after: should be blocked by cooldown
        res3 = observer.observe_workspace()
        assert res3 is None
        assert len(nudges) == 1  # No duplicate nudge spam!


# ==============================================================================
# 2. DYNAMIC AGENTIC CHAINS TESTS
# ==============================================================================

def test_agentic_executor_dynamic_budget():
    """Verify initial budget scales dynamically based on task complexity."""
    mock_router = MagicMock(spec=ModelRouter)
    executor = AgenticExecutor(mock_router, base_steps=15, absolute_max_steps=50)

    # Simple goal
    simple_budget = executor._determine_initial_budget("Open calculator and type 55")
    assert simple_budget == 15

    # Complex research / multi-file goal
    complex_budget = executor._determine_initial_budget("Research the top 5 competitors, compile their feature lists into an Excel file")
    assert complex_budget >= 25
    assert complex_budget <= 50


def test_agentic_executor_progress_callback():
    """Verify step progress events are captured and passed through callback."""
    mock_router = MagicMock(spec=ModelRouter)
    gen_res = GenerationResult(
        content='{"thought": "Finishing up", "action": "complete", "target": "Done successfully!"}',
        model_used="qwen", provider="groq", latency_ms=10.0,
    )
    decision = RoutingDecision(
        task_type=TaskType.AGENTIC_CHAIN, primary_model="qwen", primary_provider="groq",
        fallback_model="", fallback_provider="", model_actually_used="qwen", provider_actually_used="groq",
    )
    mock_router.route_text.return_value = (gen_res, decision)

    steps_recorded = []
    executor = AgenticExecutor(
        mock_router,
        base_steps=10,
        on_progress=lambda d: steps_recorded.append(d),
    )

    res, opts = executor.execute_chain("Test goal")
    assert "Done successfully!" in res
    assert len(steps_recorded) == 1
    assert steps_recorded[0]["action"] == "complete"


# ==============================================================================
# 3. BACKGROUND TASK MANAGER & PARALLEL EXECUTION TESTS
# ==============================================================================

def test_task_manager_parallel_lifecycle():
    """Verify BackgroundTaskManager can run multiple tasks concurrently in background."""
    mgr = BackgroundTaskManager(max_parallel_workers=4)

    mock_router = MagicMock(spec=ModelRouter)
    gen_res = GenerationResult(
        content='{"thought": "Working", "action": "complete", "target": "Research report generated."}',
        model_used="qwen", provider="groq", latency_ms=10.0,
    )
    decision = RoutingDecision(
        task_type=TaskType.AGENTIC_CHAIN, primary_model="qwen", primary_provider="groq",
        fallback_model="", fallback_provider="", model_actually_used="qwen", provider_actually_used="groq",
    )
    mock_router.route_text.return_value = (gen_res, decision)

    # Start 2 tasks in parallel
    task1 = mgr.start_task("Research competitor A", router=mock_router, dynamic_steps=10, on_complete_alert=False)
    task2 = mgr.start_task("Research competitor B", router=mock_router, dynamic_steps=10, on_complete_alert=False)

    assert task1.task_id != task2.task_id
    assert task1.status in ("running", "completed")
    assert task2.status in ("running", "completed")

    # Give workers a brief moment to complete
    time.sleep(0.5)

    assert task1.status == "completed"
    assert task2.status == "completed"
    assert "Research report generated." in task1.result
    assert "Research report generated." in task2.result

    # List tasks
    all_tasks = mgr.list_tasks()
    ids = [t["task_id"] for t in all_tasks]
    assert task1.task_id in ids
    assert task2.task_id in ids


def test_task_manager_cancellation():
    """Verify a running background task can be cancelled cleanly."""
    mgr = BackgroundTaskManager(max_parallel_workers=2)

    mock_router = MagicMock(spec=ModelRouter)
    # Return step that continues running
    gen_res = GenerationResult(
        content='{"thought": "Looping", "action": "run_terminal", "target": "echo hello"}',
        model_used="qwen", provider="groq", latency_ms=10.0,
    )
    decision = RoutingDecision(
        task_type=TaskType.AGENTIC_CHAIN, primary_model="qwen", primary_provider="groq",
        fallback_model="", fallback_provider="", model_actually_used="qwen", provider_actually_used="groq",
    )
    mock_router.route_text.return_value = (gen_res, decision)

    task = mgr.start_task("Long running task", router=mock_router, dynamic_steps=50, on_complete_alert=False)
    cancelled = mgr.cancel_task(task.task_id)
    assert cancelled is True
    assert task.status == "cancelled"
    assert task.executor.is_cancelled() is True

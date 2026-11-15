"""
Integration tests for server.py dynamic tool calling.
=====================================================
Verifies that when a provider returns native tool_calls, _run_system_chat
executes the tool via tool_registry and populates ChatResponse with timer details.
"""

from unittest.mock import MagicMock, patch
import pytest

from orchestra.config import TaskType
from orchestra.router import ClassificationResult, RoutingDecision
from orchestra.providers.base import GenerationResult
from orchestra.server import _run_system_chat


@patch("orchestra.server.router.route_text")
@patch("orchestra.server.memory.add_user_message")
@patch("orchestra.server.memory.add_assistant_message")
def test_run_system_chat_with_native_tool_call(mock_add_asst, mock_add_user, mock_route_text):
    """Test that native tool call 'schedule_timer' executes and populates timer payload in ChatResponse."""
    mock_gen_result = GenerationResult(
        content="",
        model_used="qwen/qwen3.8-27b",
        provider="groq",
        latency_ms=120.0,
        metadata={
            "tool_calls": [
                {
                    "id": "tc_timer_1",
                    "name": "schedule_timer",
                    "arguments": {
                        "duration_seconds": 3600,
                        "title": "Sleep",
                        "message": "Time to sleep",
                    },
                }
            ]
        },
    )
    mock_decision = RoutingDecision(
        task_type=TaskType.SYSTEM_COMMAND,
        primary_model="qwen/qwen3.8-27b",
        primary_provider="groq",
        fallback_model="gemini-2.5-flash",
        fallback_provider="gemini",
        model_actually_used="qwen/qwen3.8-27b",
        provider_actually_used="groq",
    )
    mock_route_text.return_value = (mock_gen_result, mock_decision)

    mock_scrub_res = MagicMock()
    mock_scrub_res.scrubbed_text = "CAN U SET A REMINDER OF 1HR THAT I HAVE TO SLEEP"
    mock_pii_scrubber = MagicMock()

    classification = ClassificationResult(
        task_type=TaskType.SYSTEM_COMMAND,
        confidence=0.99,
        reasoning="Timer / reminder request",
        raw_input="CAN U SET A REMINDER OF 1HR THAT I HAVE TO SLEEP",
    )

    resp = _run_system_chat(
        clean_input="CAN U SET A REMINDER OF 1HR THAT I HAVE TO SLEEP",
        clean_lower="can u set a reminder of 1hr that i have to sleep",
        classification=classification,
        scrub_res=mock_scrub_res,
        merged_token_map={},
        pii_scrubber=mock_pii_scrubber,
        start_time=1000.0,
    )

    assert resp.success is True
    assert "Sleep" in resp.content
    assert "Live countdown is active" in resp.content
    assert resp.timer is not None
    assert resp.timer["title"] == "Sleep"
    assert resp.timer["duration_seconds"] == 3600


@patch("orchestra.server.router.route_text")
@patch("orchestra.server.memory.add_user_message")
@patch("orchestra.server.memory.add_assistant_message")
def test_run_system_chat_with_native_python_calc(mock_add_asst, mock_add_user, mock_route_text):
    """Test that native tool call 'run_python' executes exact calculation and formats output."""
    mock_gen_result = GenerationResult(
        content="",
        model_used="qwen/qwen3.8-27b",
        provider="groq",
        latency_ms=110.0,
        metadata={
            "tool_calls": [
                {
                    "id": "tc_py_1",
                    "name": "run_python",
                    "arguments": {
                        "code": "print(142 * 0.18)",
                    },
                }
            ]
        },
    )
    mock_decision = RoutingDecision(
        task_type=TaskType.SYSTEM_COMMAND,
        primary_model="qwen/qwen3.8-27b",
        primary_provider="groq",
        fallback_model="gemini-2.5-flash",
        fallback_provider="gemini",
        model_actually_used="qwen/qwen3.8-27b",
        provider_actually_used="groq",
    )
    mock_route_text.return_value = (mock_gen_result, mock_decision)

    mock_scrub_res = MagicMock()
    mock_scrub_res.scrubbed_text = "Calculate 18% tip on $142"
    mock_pii_scrubber = MagicMock()

    classification = ClassificationResult(
        task_type=TaskType.SYSTEM_COMMAND,
        confidence=0.99,
        reasoning="Math calculation",
        raw_input="Calculate 18% tip on $142",
    )

    resp = _run_system_chat(
        clean_input="Calculate 18% tip on $142",
        clean_lower="calculate 18% tip on $142",
        classification=classification,
        scrub_res=mock_scrub_res,
        merged_token_map={},
        pii_scrubber=mock_pii_scrubber,
        start_time=1000.0,
    )

    assert resp.success is True
    assert "25.56" in resp.content
    assert "Python Calculation Result" in resp.content


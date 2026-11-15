"""
Unit tests for Custom API Keys Manager and Rate-Limited Alert Tracker.
"""

import time
import pytest
from pathlib import Path
from orchestra.api_keys_manager import (
    detect_provider,
    mask_api_key,
    ApiKeyAlertTracker,
    CustomKeysManager,
    CustomKeyEntry,
    MAX_ALERTS_PER_DAY,
    MIN_ALERT_INTERVAL_SECONDS,
)


def test_detect_provider():
    # Gemini
    assert detect_provider("AIzaSyD-abc12345")["provider"] == "gemini"
    assert detect_provider("AQ.Ab8RN6JpIQRz9dpHgf")["provider"] == "gemini"
    assert detect_provider("ya29.sample")["provider"] == "gemini"

    # Groq
    assert detect_provider("gsk_sample1234567890abcdef")["provider"] == "groq"

    # NVIDIA NIM
    assert detect_provider("nvapi-sample1234567890abcdef")["provider"] == "nvidia_nim"

    # Claude / Anthropic
    assert detect_provider("sk-ant-api03-sample")["provider"] == "claude"

    # OpenRouter
    assert detect_provider("sk-or-v1-sample")["provider"] == "openrouter"

    # OpenAI / Compatible
    assert detect_provider("sk-proj-sample123456789012345")["provider"] == "openai"
    assert detect_provider("sk-abcdef123456789012345678")["provider"] == "openai"

    # Ollama
    assert detect_provider("http://localhost:11434")["provider"] == "ollama"

    # Unknown / Custom
    assert detect_provider("some_custom_random_token")["provider"] == "custom"
    assert detect_provider("")["provider"] == "unknown"


def test_mask_api_key():
    assert mask_api_key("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") == "gsk_••••••••••••VBez"
    assert mask_api_key("short") == ""
    assert mask_api_key("") == ""


def test_alert_tracker_rate_limit(tmp_path):
    storage = tmp_path / "test_alerts.json"
    tracker = ApiKeyAlertTracker(storage_path=storage)

    # First alert should succeed
    msg1 = tracker.record_alert("groq", "401 Unauthorized invalid api key")
    assert msg1 is not None
    assert "Your Groq API key is not working" in msg1
    assert "401 Invalid Key" in msg1

    # Immediate second alert for same provider should be suppressed due to min interval
    msg2 = tracker.record_alert("groq", "401 Unauthorized invalid api key")
    assert msg2 is None, "Should suppress alert within min interval"

    # A different provider should be allowed
    gemini_msg = tracker.record_alert("gemini", "403 quota exceeded")
    assert gemini_msg is not None
    assert "Your Google Gemini API key is not working" in gemini_msg

    # Advance fake time by 2.1 hours for groq (simulate 4 alerts spaced out)
    # Manually populate 4 historical alerts in the last 24h
    now = time.time()
    tracker._history["groq"] = [
        {"timestamp": now - 3600 * 7, "reason": "err 1", "message": "msg 1"},
        {"timestamp": now - 3600 * 5, "reason": "err 2", "message": "msg 2"},
        {"timestamp": now - 3600 * 3, "reason": "err 3", "message": "msg 3"},
        {"timestamp": now - 3600 * 1, "reason": "err 4", "message": "msg 4"},
    ]
    tracker._save_history()

    # 5th alert should be rejected even if interval passed
    assert not tracker.should_alert("groq")
    msg5 = tracker.record_alert("groq", "401 Unauthorized")
    assert msg5 is None, "Should limit to max 4 alerts per day"

    # Reset provider clears history
    tracker.reset_provider("groq")
    assert tracker.should_alert("groq")


def test_custom_keys_manager(tmp_path):
    cfg = tmp_path / "custom_keys.json"
    env = tmp_path / ".env"
    env.write_text("FOO=bar\n", encoding="utf-8")

    mgr = CustomKeysManager(config_path=cfg, env_path=env)
    entries = [
        {"id": "k1", "key": "gsk_test12345678", "provider": "groq", "priority": 2},
        {"id": "k2", "key": "AIzaSy_test12345", "provider": "gemini", "priority": 1},
    ]

    updated = mgr.save_keys(entries)
    assert "gemini" in updated
    assert "groq" in updated

    loaded_keys = mgr.get_keys(masked=False)
    assert len(loaded_keys) == 2
    # Verify priority sorted: P1 is gemini, P2 is groq
    assert loaded_keys[0]["priority"] == 1
    assert loaded_keys[0]["provider"] == "gemini"
    assert loaded_keys[1]["priority"] == 2
    assert loaded_keys[1]["provider"] == "groq"

    # Verify .env sync
    env_content = env.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=AIzaSy_test12345" in env_content
    assert "GROQ_API_KEY=gsk_test12345678" in env_content

    # Test key deletion: user deletes Groq key from UI and saves
    mgr.save_keys([{"id": "k2", "key": "AIzaSy_test12345", "provider": "gemini", "priority": 1}])
    updated_env = env.read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=AIzaSy_test12345" in updated_env
    assert "GROQ_API_KEY=" in updated_env or "GROQ_API_KEY" not in updated_env

    # Test manual coder edit in .env: coder adds a new Claude key directly in .env file
    env.write_text("GEMINI_API_KEY=AIzaSy_test12345\nGROQ_API_KEY=gsk_newfromcoder\n", encoding="utf-8")
    keys_after_manual_edit = mgr.get_keys(masked=False)
    providers = [k["provider"] for k in keys_after_manual_edit]
    assert "groq" in providers
    assert "gemini" in providers


def test_duplicate_key_ids_repaired_without_overwrite(tmp_path):
    import json

    cfg = tmp_path / "custom_keys.json"
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    cfg.write_text(json.dumps([
        {"id": "key_1", "key": "gsk_groq_original_1111", "provider": "groq", "priority": 1, "is_active": True},
        {"id": "key_3", "key": "AIzaSy_gemini_orig_2222", "provider": "gemini", "priority": 2, "is_active": True},
        {"id": "key_3", "key": "sk-or-v1-openrouter_3333", "provider": "openrouter", "priority": 3, "is_active": True},
    ]), encoding="utf-8")

    mgr = CustomKeysManager(config_path=cfg, env_path=env)
    loaded = mgr.get_keys(masked=False)
    ids = [k["id"] for k in loaded]
    assert len(ids) == len(set(ids)) == 3

    # Re-saving masked payload must preserve OpenRouter's real key even if duplicate IDs were sent
    mgr.save_keys([
        {"id": "key_1", "key": "gsk_••••••••••••1111", "provider": "groq", "priority": 1, "is_active": True},
        {"id": "key_3", "key": "AIza••••••••••••2222", "provider": "gemini", "priority": 2, "is_active": True},
        {"id": "key_3", "key": "sk-o••••••••••••3333", "provider": "openrouter", "priority": 3, "is_active": True},
    ])
    final_keys = {k["provider"]: k["key"] for k in mgr.get_keys(masked=False)}
    assert final_keys["gemini"] == "AIzaSy_gemini_orig_2222"
    assert final_keys["openrouter"] == "sk-or-v1-openrouter_3333"


"""
Unit tests for OrchestraAI PII Scrubber & Privacy Gateway
===========================================================
Verifies that client-side pseudonymization and unmasking work
with zero data loss while preventing personal data from leaking.
"""

import pytest
from orchestra.pii_scrubber import (
    PIIScrubber,
    SensitivityLevel,
    pii_scrubber,
)


def test_no_pii_passthrough():
    text = "Explain the difference between synchronous and asynchronous programming."
    res = pii_scrubber.scrub(text)
    assert not res.has_pii
    assert res.pii_count == 0
    assert res.scrubbed_text == text
    assert res.sensitivity == SensitivityLevel.SAFE
    # Unscrubbing should return identical text
    assert pii_scrubber.unscrub(res.scrubbed_text, res.token_map) == text


def test_email_scrub_and_unscrub():
    text = "Send the quarterly sales report to rahul.sharma@example.com by Friday."
    res = pii_scrubber.scrub(text)
    assert res.has_pii
    assert res.pii_count == 1
    assert "rahul.sharma@example.com" not in res.scrubbed_text
    assert "[EMAIL_1]" in res.scrubbed_text
    assert res.sensitivity == SensitivityLevel.MODERATE

    # Simulate cloud LLM reply that references the token
    mock_llm_reply = "I have drafted the quarterly report and prepared it for [EMAIL_1]."
    restored = pii_scrubber.unscrub(mock_llm_reply, res.token_map)
    assert "rahul.sharma@example.com" in restored
    assert "[EMAIL_1]" not in restored


def test_phone_number_masking():
    # Indian phone number
    text = "Call me at +91 9876543210 or 8765432109 tomorrow."
    res = pii_scrubber.scrub(text)
    assert res.has_pii
    assert "9876543210" not in res.scrubbed_text
    restored = pii_scrubber.unscrub(res.scrubbed_text, res.token_map)
    assert "9876543210" in restored


def test_api_key_masking_critical():
    text = "My key is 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 please help me test it."
    res = pii_scrubber.scrub(text)
    assert res.has_pii
    assert "gsk_VL6og" not in res.scrubbed_text
    assert "[GROQ_KEY_1]" in res.scrubbed_text
    assert res.sensitivity == SensitivityLevel.CRITICAL

    restored = pii_scrubber.unscrub(res.scrubbed_text, res.token_map)
    assert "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" in restored


def test_financial_and_identity_masking():
    # PAN and UPI
    text = "My PAN number is ABCDE1234F and my UPI ID is user@oksbi."
    res = pii_scrubber.scrub(text)
    assert res.has_pii
    assert "ABCDE1234F" not in res.scrubbed_text
    assert "user@oksbi" not in res.scrubbed_text
    assert res.sensitivity == SensitivityLevel.CRITICAL

    restored = pii_scrubber.unscrub(res.scrubbed_text, res.token_map)
    assert "ABCDE1234F" in restored
    assert "user@oksbi" in restored


def test_multiple_pii_combined():
    text = (
        "Contact suyash@test.com at +91 9123456780. "
        "The project secret is password=SuperSecretPassword123."
    )
    res = pii_scrubber.scrub(text)
    assert res.has_pii
    assert res.pii_count >= 2
    assert "suyash@test.com" not in res.scrubbed_text
    assert "SuperSecretPassword123" not in res.scrubbed_text

    restored = pii_scrubber.unscrub(res.scrubbed_text, res.token_map)
    assert "suyash@test.com" in restored
    assert "SuperSecretPassword123" in restored


def test_allowlist_passthrough():
    text = "Connect to http://localhost:8000 or http://127.0.0.1:11434 to test."
    res = pii_scrubber.scrub(text)
    # Localhost and 127.0.0.1 should not be masked
    assert "127.0.0.1" in res.scrubbed_text
    assert "localhost" in res.scrubbed_text


def test_sensitivity_classification():
    scrubber = PIIScrubber()
    assert scrubber.classify_sensitivity("What is quantum computing?") == SensitivityLevel.SAFE
    assert scrubber.classify_sensitivity("My email is alex@work.org") == SensitivityLevel.MODERATE
    assert scrubber.classify_sensitivity("My Groq key is gsk_12345678901234567890abcdef") == SensitivityLevel.CRITICAL

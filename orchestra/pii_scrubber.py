"""
OrchestraAI — PII Scrubber & Privacy Gateway
===============================================
Client-side pseudonymization layer that masks sensitive tokens before cloud routing
and restores them seamlessly before displaying responses to the user.
"""

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

logger = logging.getLogger("orchestra.pii_scrubber")


class SensitivityLevel(Enum):
    SAFE = "safe"
    MODERATE = "moderate"
    CRITICAL = "critical"


@dataclass
class PIIPattern:
    name: str
    regex: re.Pattern
    placeholder_prefix: str
    sensitivity: SensitivityLevel = SensitivityLevel.MODERATE
    description: str = ""


PII_PATTERNS: List[PIIPattern] = [
    PIIPattern("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"), "GROQ_KEY", SensitivityLevel.CRITICAL, "Groq API key"),
    PIIPattern("nvidia_api_key", re.compile(r"\bnvapi-[A-Za-z0-9\-]{20,}\b"), "NIM_KEY", SensitivityLevel.CRITICAL, "NVIDIA NIM API key"),
    PIIPattern("gemini_api_key", re.compile(r"\bAIzaSy[A-Za-z0-9\-_]{30,}\b"), "GEMINI_KEY", SensitivityLevel.CRITICAL, "Google Gemini API key"),
    PIIPattern("openrouter_api_key", re.compile(r"\bsk-or-(?:v1-)?[A-Za-z0-9\-]{20,}\b"), "OPENROUTER_KEY", SensitivityLevel.CRITICAL, "OpenRouter API key"),
    PIIPattern("openai_api_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{20,}\b"), "OPENAI_KEY", SensitivityLevel.CRITICAL, "OpenAI / compatible API key"),
    PIIPattern(
        "generic_secret",
        re.compile(r"(?:password|passwd|secret|token|api_key|apikey|auth_token|access_token|private_key)\s*[=:]\s*['\"]?([^\s'\"]{6,})['\"]?", re.IGNORECASE),
        "SECRET", SensitivityLevel.CRITICAL, "Password, token, or secret in key=value format",
    ),
    PIIPattern("credit_card", re.compile(r"\b(?:4[0-9]{3}|5[1-5][0-9]{2}|3[47][0-9]{2}|6(?:011|5[0-9]{2}))[- ]?[0-9]{4}[- ]?[0-9]{4}[- ]?[0-9]{4}\b"), "CARD", SensitivityLevel.CRITICAL, "Credit/debit card number"),
    PIIPattern("aadhaar", re.compile(r"\b[2-9][0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b"), "AADHAAR", SensitivityLevel.CRITICAL, "Indian Aadhaar number (12 digits)"),
    PIIPattern("pan_card", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "PAN", SensitivityLevel.CRITICAL, "Indian PAN card number"),
    PIIPattern("bank_account", re.compile(r"\b[0-9]{9,18}\b(?=.*(?:account|bank|ifsc|neft|upi))", re.IGNORECASE), "BANK_ACCT", SensitivityLevel.CRITICAL, "Bank account number"),
    PIIPattern("upi_id", re.compile(r"\b[a-zA-Z0-9._\-]+@(?:upi|paytm|oksbi|okhdfcbank|okicici|okaxis|ybl|ibl|axl|sbi)\b", re.IGNORECASE), "UPI", SensitivityLevel.CRITICAL, "Indian UPI ID"),
    PIIPattern("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "EMAIL", SensitivityLevel.MODERATE, "Email address"),
    PIIPattern("phone_india", re.compile(r"\b(?:\+91[\s\-]?)?[6-9][0-9]{9}\b"), "PHONE", SensitivityLevel.MODERATE, "Indian phone number"),
    PIIPattern("phone_international", re.compile(r"\b\+?[1-9][0-9]{0,2}[\s\-]?\(?[0-9]{2,4}\)?[\s\-]?[0-9]{3,4}[\s\-]?[0-9]{3,4}\b"), "PHONE", SensitivityLevel.MODERATE, "International phone number"),
    PIIPattern("windows_user_path", re.compile(r"[A-Za-z]:\\(?:Users|Documents and Settings)\\[^\s\\]+(?:\\[^\s]*)*"), "FILE_PATH", SensitivityLevel.MODERATE, "Windows file path with username"),
    PIIPattern("unix_home_path", re.compile(r"/(?:home|Users)/[A-Za-z0-9._\-]+(?:/[^\s]*)*"), "FILE_PATH", SensitivityLevel.MODERATE, "Unix/macOS home directory path"),
    PIIPattern("ipv4_address", re.compile(r"\b(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b"), "IP_ADDR", SensitivityLevel.MODERATE, "IPv4 address"),
]

ALLOWLIST = {
    "127.0.0.1", "0.0.0.0", "localhost",
    "192.168.1.1", "10.0.0.1", "255.255.255.0",
    "8.8.8.8", "8.8.4.4", "1.1.1.1",
}


@dataclass
class ScrubResult:
    """Result of a PII scrubbing operation."""
    original_text: str
    scrubbed_text: str
    token_map: Dict[str, str]
    detections: List[Dict[str, str]]
    sensitivity: SensitivityLevel
    pii_count: int

    @property
    def has_pii(self) -> bool:
        return self.pii_count > 0


class PIIScrubber:
    """Client-side PII detection, reversible masking, and unmasking engine."""

    def __init__(self, extra_patterns: Optional[List[PIIPattern]] = None):
        self.patterns = PII_PATTERNS.copy()
        if extra_patterns:
            self.patterns.extend(extra_patterns)

    def scrub(self, text: str) -> ScrubResult:
        """Scan text for PII, mask matches with reversible placeholders, and return token map."""
        if not text or not text.strip():
            return ScrubResult(text, text, {}, [], SensitivityLevel.SAFE, 0)

        token_map: Dict[str, str] = {}
        value_to_token: Dict[str, str] = {}
        detections: List[Dict[str, str]] = []
        counters: Dict[str, int] = {}
        highest_sensitivity = SensitivityLevel.SAFE
        scrubbed = text

        for pattern in self.patterns:
            is_secret_val = pattern.name == "generic_secret"
            for match in reversed(list(pattern.regex.finditer(scrubbed))):
                if is_secret_val and match.lastindex:
                    matched_text = match.group(1).strip()
                    span_start, span_end = match.start(1), match.end(1)
                else:
                    matched_text = match.group(0).strip()
                    span_start, span_end = match.start(), match.end()

                if len(matched_text) < 4 or matched_text in ALLOWLIST or matched_text.lower() in ALLOWLIST:
                    continue

                token = value_to_token.get(matched_text)
                if token is None:
                    counters[pattern.placeholder_prefix] = counters.get(pattern.placeholder_prefix, 0) + 1
                    token = f"[{pattern.placeholder_prefix}_{counters[pattern.placeholder_prefix]}]"
                    value_to_token[matched_text] = token
                    token_map[token] = matched_text

                scrubbed = scrubbed[:span_start] + token + scrubbed[span_end:]
                detections.append({"type": pattern.name, "masked_as": token, "description": pattern.description})

                if pattern.sensitivity == SensitivityLevel.CRITICAL:
                    highest_sensitivity = SensitivityLevel.CRITICAL
                elif pattern.sensitivity == SensitivityLevel.MODERATE and highest_sensitivity != SensitivityLevel.CRITICAL:
                    highest_sensitivity = SensitivityLevel.MODERATE

        pii_count = len(token_map)
        if pii_count > 0:
            logger.info(f"PII Scrubber: Masked {pii_count} item(s) — sensitivity={highest_sensitivity.value}")
        return ScrubResult(text, scrubbed, token_map, detections, highest_sensitivity, pii_count)

    def unscrub(self, text: str, token_map: Dict[str, str]) -> str:
        """Restore original PII values by replacing placeholder tokens."""
        if not text or not token_map:
            return text
        result = text
        for token in sorted(token_map.keys(), key=len, reverse=True):
            result = result.replace(token, token_map[token])
        return result

    def classify_sensitivity(self, text: str) -> SensitivityLevel:
        """Quick sensitivity classification for routing decisions."""
        if not text:
            return SensitivityLevel.SAFE
        for level in (SensitivityLevel.CRITICAL, SensitivityLevel.MODERATE):
            if any(p.regex.search(text) for p in self.patterns if p.sensitivity == level):
                return level
        return SensitivityLevel.SAFE


pii_scrubber = PIIScrubber()

"""
OrchestraAI — PII Scrubber & Privacy Gateway
===============================================
Client-side data anonymization layer that intercepts outbound prompts before
they reach any cloud LLM provider. Detects and masks Personally Identifiable
Information (PII) with reversible placeholder tokens, then unmasks the
response so the user sees their original data — while the cloud provider
never receives a single byte of private information.

This module implements enterprise-grade data governance patterns:
  • Token-based pseudonymization (reversible masking)
  • Sensitivity classification (SAFE / MODERATE / CRITICAL)
  • Regex-based PII detection for emails, phone numbers, API keys,
    financial identifiers, file paths, IP addresses, and more
  • India-specific patterns: Aadhaar, PAN, UPI IDs

Architecture:
  User Input → PIIScrubber.scrub() → [masked prompt] → Cloud LLM
  Cloud Response → PIIScrubber.unscrub() → [original data restored] → User
"""

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("orchestra.pii_scrubber")


# ============================================
# Sensitivity Levels
# ============================================
class SensitivityLevel(Enum):
    """Data sensitivity classification for routing decisions."""
    SAFE = "safe"            # No PII detected — route to cloud freely
    MODERATE = "moderate"    # PII found — scrub before sending to cloud
    CRITICAL = "critical"    # High-risk data — consider local-only routing


# ============================================
# PII Pattern Definitions
# ============================================
@dataclass
class PIIPattern:
    """Defines a regex pattern for a specific PII category."""
    name: str
    regex: re.Pattern
    placeholder_prefix: str
    sensitivity: SensitivityLevel = SensitivityLevel.MODERATE
    description: str = ""


# All PII detection patterns — order matters (more specific patterns first)
PII_PATTERNS: List[PIIPattern] = [
    # --- API Keys & Secrets (CRITICAL) ---
    PIIPattern(
        name="groq_api_key",
        regex=re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
        placeholder_prefix="GROQ_KEY",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Groq API key",
    ),
    PIIPattern(
        name="nvidia_api_key",
        regex=re.compile(r"\bnvapi-[A-Za-z0-9\-]{20,}\b"),
        placeholder_prefix="NIM_KEY",
        sensitivity=SensitivityLevel.CRITICAL,
        description="NVIDIA NIM API key",
    ),
    PIIPattern(
        name="gemini_api_key",
        regex=re.compile(r"\bAIzaSy[A-Za-z0-9\-_]{30,}\b"),
        placeholder_prefix="GEMINI_KEY",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Google Gemini API key",
    ),
    PIIPattern(
        name="openai_api_key",
        regex=re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{20,}\b"),
        placeholder_prefix="OPENAI_KEY",
        sensitivity=SensitivityLevel.CRITICAL,
        description="OpenAI / compatible API key",
    ),
    PIIPattern(
        name="generic_secret",
        regex=re.compile(
            r"(?:password|passwd|secret|token|api_key|apikey|auth_token|access_token|private_key)"
            r"\s*[=:]\s*['\"]?([^\s'\"]{6,})['\"]?",
            re.IGNORECASE,
        ),
        placeholder_prefix="SECRET",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Password, token, or secret in key=value format",
    ),

    # --- Financial / Identity (CRITICAL) ---
    PIIPattern(
        name="credit_card",
        regex=re.compile(r"\b(?:4[0-9]{3}|5[1-5][0-9]{2}|3[47][0-9]{2}|6(?:011|5[0-9]{2}))[- ]?[0-9]{4}[- ]?[0-9]{4}[- ]?[0-9]{4}\b"),
        placeholder_prefix="CARD",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Credit/debit card number",
    ),
    PIIPattern(
        name="aadhaar",
        regex=re.compile(r"\b[2-9][0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b"),
        placeholder_prefix="AADHAAR",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Indian Aadhaar number (12 digits)",
    ),
    PIIPattern(
        name="pan_card",
        regex=re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"),
        placeholder_prefix="PAN",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Indian PAN card number",
    ),
    PIIPattern(
        name="bank_account",
        regex=re.compile(r"\b[0-9]{9,18}\b(?=.*(?:account|bank|ifsc|neft|upi))", re.IGNORECASE),
        placeholder_prefix="BANK_ACCT",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Bank account number (with contextual keywords)",
    ),
    PIIPattern(
        name="upi_id",
        regex=re.compile(r"\b[a-zA-Z0-9._\-]+@(?:upi|paytm|oksbi|okhdfcbank|okicici|okaxis|ybl|ibl|axl|sbi)\b", re.IGNORECASE),
        placeholder_prefix="UPI",
        sensitivity=SensitivityLevel.CRITICAL,
        description="Indian UPI ID",
    ),

    # --- Contact Information (MODERATE) ---
    PIIPattern(
        name="email",
        regex=re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),
        placeholder_prefix="EMAIL",
        sensitivity=SensitivityLevel.MODERATE,
        description="Email address",
    ),
    PIIPattern(
        name="phone_india",
        regex=re.compile(r"\b(?:\+91[\s\-]?)?[6-9][0-9]{9}\b"),
        placeholder_prefix="PHONE",
        sensitivity=SensitivityLevel.MODERATE,
        description="Indian phone number",
    ),
    PIIPattern(
        name="phone_international",
        regex=re.compile(r"\b\+?[1-9][0-9]{0,2}[\s\-]?\(?[0-9]{2,4}\)?[\s\-]?[0-9]{3,4}[\s\-]?[0-9]{3,4}\b"),
        placeholder_prefix="PHONE",
        sensitivity=SensitivityLevel.MODERATE,
        description="International phone number",
    ),

    # --- System / File Paths (MODERATE) ---
    PIIPattern(
        name="windows_user_path",
        regex=re.compile(r"[A-Za-z]:\\(?:Users|Documents and Settings)\\[^\s\\]+(?:\\[^\s]*)*"),
        placeholder_prefix="FILE_PATH",
        sensitivity=SensitivityLevel.MODERATE,
        description="Windows file path with username",
    ),
    PIIPattern(
        name="unix_home_path",
        regex=re.compile(r"/(?:home|Users)/[A-Za-z0-9._\-]+(?:/[^\s]*)*"),
        placeholder_prefix="FILE_PATH",
        sensitivity=SensitivityLevel.MODERATE,
        description="Unix/macOS home directory path",
    ),
    PIIPattern(
        name="ipv4_address",
        regex=re.compile(r"\b(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\b"),
        placeholder_prefix="IP_ADDR",
        sensitivity=SensitivityLevel.MODERATE,
        description="IPv4 address",
    ),
]

# Allowlisted IPs and addresses that should never be scrubbed
ALLOWLIST = {
    "127.0.0.1", "0.0.0.0", "localhost",
    "192.168.1.1", "10.0.0.1", "255.255.255.0",
    "8.8.8.8", "8.8.4.4", "1.1.1.1",
}


# ============================================
# Scrubber Result
# ============================================
@dataclass
class ScrubResult:
    """Result of a PII scrubbing operation."""
    original_text: str
    scrubbed_text: str
    token_map: Dict[str, str]       # {"[EMAIL_1]": "rahul@gmail.com", ...}
    detections: List[Dict[str, str]]  # [{"type": "email", "masked": "[EMAIL_1]"}, ...]
    sensitivity: SensitivityLevel
    pii_count: int

    @property
    def has_pii(self) -> bool:
        return self.pii_count > 0


# ============================================
# PII Scrubber Core
# ============================================
class PIIScrubber:
    """
    Client-side PII detection, masking, and unmasking engine.

    Usage:
        scrubber = PIIScrubber()
        result = scrubber.scrub("Email me at rahul@gmail.com")
        # result.scrubbed_text → "Email me at [EMAIL_1]"
        # result.token_map → {"[EMAIL_1]": "rahul@gmail.com"}

        response = call_cloud_llm(result.scrubbed_text)
        clean_response = scrubber.unscrub(response, result.token_map)
        # "[EMAIL_1]" in response → replaced back to "rahul@gmail.com"
    """

    def __init__(self, extra_patterns: Optional[List[PIIPattern]] = None):
        self.patterns = PII_PATTERNS.copy()
        if extra_patterns:
            self.patterns.extend(extra_patterns)

    def scrub(self, text: str) -> ScrubResult:
        """
        Scan text for PII, replace matches with reversible tokens,
        and return the scrubbed text with a token map for unmasking.
        """
        if not text or not text.strip():
            return ScrubResult(
                original_text=text,
                scrubbed_text=text,
                token_map={},
                detections=[],
                sensitivity=SensitivityLevel.SAFE,
                pii_count=0,
            )

        token_map: Dict[str, str] = {}
        detections: List[Dict[str, str]] = []
        counters: Dict[str, int] = {}
        highest_sensitivity = SensitivityLevel.SAFE
        scrubbed = text

        for pattern in self.patterns:
            matches = list(pattern.regex.finditer(scrubbed))
            for match in reversed(matches):  # Reverse to preserve indices
                matched_text = match.group(0).strip()

                # Skip allowlisted values
                if matched_text.lower() in ALLOWLIST or matched_text in ALLOWLIST:
                    continue

                # Skip very short matches (likely false positives)
                if len(matched_text) < 4:
                    continue

                # For generic_secret pattern, extract the value group
                if pattern.name == "generic_secret" and match.lastindex:
                    matched_text = match.group(1)

                # Generate unique placeholder token
                prefix = pattern.placeholder_prefix
                if prefix not in counters:
                    counters[prefix] = 0
                counters[prefix] += 1
                token = f"[{prefix}_{counters[prefix]}]"

                # Check if this exact value was already tokenized
                existing_token = None
                for tok, val in token_map.items():
                    if val == matched_text:
                        existing_token = tok
                        break

                if existing_token:
                    token = existing_token
                else:
                    token_map[token] = matched_text

                # Replace in text
                start, end = match.start(), match.end()
                if pattern.name == "generic_secret" and match.lastindex:
                    # Only replace the value portion, keep the key name
                    val_start = match.start(1)
                    val_end = match.end(1)
                    scrubbed = scrubbed[:val_start] + token + scrubbed[val_end:]
                else:
                    scrubbed = scrubbed[:start] + token + scrubbed[end:]

                detections.append({
                    "type": pattern.name,
                    "masked_as": token,
                    "description": pattern.description,
                })

                # Track highest sensitivity
                if pattern.sensitivity == SensitivityLevel.CRITICAL:
                    highest_sensitivity = SensitivityLevel.CRITICAL
                elif pattern.sensitivity == SensitivityLevel.MODERATE and highest_sensitivity != SensitivityLevel.CRITICAL:
                    highest_sensitivity = SensitivityLevel.MODERATE

        pii_count = len(token_map)

        if pii_count > 0:
            logger.info(
                f"PII Scrubber: Masked {pii_count} item(s) — "
                f"sensitivity={highest_sensitivity.value}, "
                f"types={[d['type'] for d in detections]}"
            )

        return ScrubResult(
            original_text=text,
            scrubbed_text=scrubbed,
            token_map=token_map,
            detections=detections,
            sensitivity=highest_sensitivity,
            pii_count=pii_count,
        )

    def unscrub(self, text: str, token_map: Dict[str, str]) -> str:
        """
        Restore original PII values in a response by replacing
        placeholder tokens with their original values.
        """
        if not text or not token_map:
            return text

        result = text
        # Sort by token length descending to avoid partial replacements
        for token in sorted(token_map.keys(), key=len, reverse=True):
            original_value = token_map[token]
            result = result.replace(token, original_value)

        return result

    def classify_sensitivity(self, text: str) -> SensitivityLevel:
        """
        Quick sensitivity check without performing full scrubbing.
        Useful for routing decisions (e.g., force local Ollama for CRITICAL).
        """
        if not text:
            return SensitivityLevel.SAFE

        for pattern in self.patterns:
            if pattern.sensitivity == SensitivityLevel.CRITICAL:
                if pattern.regex.search(text):
                    return SensitivityLevel.CRITICAL

        for pattern in self.patterns:
            if pattern.sensitivity == SensitivityLevel.MODERATE:
                if pattern.regex.search(text):
                    return SensitivityLevel.MODERATE

        return SensitivityLevel.SAFE


# ============================================
# Global Singleton
# ============================================
pii_scrubber = PIIScrubber()


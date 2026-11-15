"""
OrchestraAI — Groq Provider
=============================
Adapter for Groq's ultra-fast LPU inference API (Llama, Qwen, GPT-OSS, Vision).
"""

from groq import (
    Groq,
    RateLimitError as GroqRateLimitError,
    AuthenticationError as GroqAuthError,
    APIError as GroqAPIError,
)

from .base import AuthenticationError, OpenAICompatibleProvider


class GroqProvider(OpenAICompatibleProvider):
    """Provider adapter for Groq API."""

    _provider_slug = "groq"
    _health_model = "qwen/qwen3.8-27b"
    _supports_vision = True
    _rate_limit_exc = (GroqRateLimitError,)
    _auth_exc = (GroqAuthError,)
    _api_exc = (GroqAPIError,)

    def __init__(self, api_key: str):
        if not api_key:
            raise AuthenticationError("Groq")
        self._api_key = api_key
        self._client = Groq(api_key=api_key)

    @property
    def name(self) -> str:
        return "Groq"

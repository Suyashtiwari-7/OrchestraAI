"""
OrchestraAI — NVIDIA NIM Provider
====================================
Adapter for NVIDIA NIM API (build.nvidia.com) via the OpenAI-compatible endpoint.
"""

from openai import (
    OpenAI,
    RateLimitError as OpenAIRateLimitError,
    AuthenticationError as OpenAIAuthError,
    APIError as OpenAIAPIError,
)

from .base import AuthenticationError, OpenAICompatibleProvider, ProviderError


class NvidiaProvider(OpenAICompatibleProvider):
    """Provider adapter for NVIDIA NIM API (OpenAI-compatible)."""

    BASE_URL = "https://integrate.api.nvidia.com/v1"
    _provider_slug = "nvidia_nim"
    _health_model = "nvidia/nemotron-3.5-lightning-30b-a3b"
    _supports_vision = False
    _rate_limit_exc = (OpenAIRateLimitError,)
    _auth_exc = (OpenAIAuthError,)
    _api_exc = (OpenAIAPIError,)

    def __init__(self, api_key: str):
        if not api_key:
            raise AuthenticationError("NVIDIA NIM")
        self._api_key = api_key
        self._client = OpenAI(api_key=api_key, base_url=self.BASE_URL)

    @property
    def name(self) -> str:
        return "NVIDIA NIM"

    def _translate_api_error(self, error: Exception) -> ProviderError:
        err_str = str(error).lower()
        status_code = getattr(error, "status_code", None)
        if status_code == 401 or "401" in err_str or "unauthorized" in err_str:
            return AuthenticationError("NVIDIA NIM", "401 Unauthorized — Invalid API key.")
        if status_code == 403 or "403" in err_str or "forbidden" in err_str or "authorization failed" in err_str:
            return AuthenticationError("NVIDIA NIM", "403 Forbidden — Authorization failed or credits expired.")
        return ProviderError("NVIDIA NIM", f"API error: {error}")

"""OrchestraAI — OpenRouter Provider (OpenAI-compatible endpoint)."""

import os
from typing import Any, Iterator, Optional

from openai import (
    APIError as OpenAIAPIError,
    AuthenticationError as OpenAIAuthError,
    OpenAI,
    RateLimitError as OpenAIRateLimitError,
)

from .base import AuthenticationError, GenerationResult, OpenAICompatibleProvider, ProviderError, RateLimitError

_UNAVAILABLE_MODEL_TOKENS = (
    "404",
    "no longer available",
    "not found",
    "model_not_found",
    "no endpoints found",
)


class OpenRouterProvider(OpenAICompatibleProvider):
    """Provider adapter for OpenRouter API (free router & multimodal VL models)."""

    BASE_URL = "https://openrouter.ai/api/v1"
    DEFAULT_FREE_TEXT_MODEL = "openrouter/free"
    DEFAULT_FREE_VISION_MODEL = "nvidia/nemotron-3.5-super-vl:free"
    _provider_slug = "openrouter"
    _supports_vision = True
    _rate_limit_exc = (OpenAIRateLimitError,)
    _auth_exc = (OpenAIAuthError,)
    _api_exc = (OpenAIAPIError,)

    def __init__(self, api_key: str, health_model: str = ""):
        if not api_key:
            raise AuthenticationError("OpenRouter")
        self._api_key = api_key
        self._health_model = health_model or os.getenv("OPENROUTER_MODEL", self.DEFAULT_FREE_TEXT_MODEL) or self.DEFAULT_FREE_TEXT_MODEL
        self._client = OpenAI(
            api_key=api_key,
            base_url=self.BASE_URL,
            default_headers={"HTTP-Referer": "https://orchestraai.local", "X-Title": "OrchestraAI / DARKI"},
        )

    @property
    def name(self) -> str:
        return "OpenRouter"

    @staticmethod
    def _is_model_unavailable_error(error: Exception) -> bool:
        err_str = str(error).lower()
        return any(tok in err_str for tok in _UNAVAILABLE_MODEL_TOKENS)

    @classmethod
    def _fallback_model_for(cls, image_data: Optional[bytes]) -> str:
        return cls.DEFAULT_FREE_VISION_MODEL if image_data is not None else cls.DEFAULT_FREE_TEXT_MODEL

    def generate_text(
        self,
        prompt: str,
        model_id: str,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        image_data: Optional[bytes] = None,
        tools: Optional[list[dict]] = None,
    ) -> GenerationResult:
        try:
            return super().generate_text(
                prompt=prompt,
                model_id=model_id,
                system_prompt=system_prompt,
                history=history,
                max_tokens=max_tokens,
                temperature=temperature,
                image_data=image_data,
                tools=tools,
            )
        except ProviderError as exc:
            fallback_model = self._fallback_model_for(image_data)
            if model_id != fallback_model and self._is_model_unavailable_error(exc):
                return super().generate_text(
                    prompt=prompt,
                    model_id=fallback_model,
                    system_prompt=system_prompt,
                    history=history,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    image_data=image_data,
                    tools=tools,
                )
            raise

    def stream_text(
        self,
        prompt: str,
        model_id: str,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        image_data: Optional[bytes] = None,
        tools: Optional[list[dict]] = None,
    ) -> Iterator[dict[str, Any]]:
        emitted = False
        try:
            for ev in super().stream_text(
                prompt=prompt,
                model_id=model_id,
                system_prompt=system_prompt,
                history=history,
                max_tokens=max_tokens,
                temperature=temperature,
                image_data=image_data,
                tools=tools,
            ):
                emitted = True
                yield ev
            return
        except ProviderError as exc:
            fallback_model = self._fallback_model_for(image_data)
            if not emitted and model_id != fallback_model and self._is_model_unavailable_error(exc):
                yield from super().stream_text(
                    prompt=prompt,
                    model_id=fallback_model,
                    system_prompt=system_prompt,
                    history=history,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    image_data=image_data,
                    tools=tools,
                )
                return
            raise

    def health_check(self) -> bool:
        if super().health_check():
            return True
        if self._health_model == self.DEFAULT_FREE_TEXT_MODEL:
            return False
        try:
            response = self._client.chat.completions.create(
                model=self.DEFAULT_FREE_TEXT_MODEL,
                messages=[{"role": "user", "content": "Say OK"}],
                max_tokens=16,
                temperature=0.0,
            )
            return bool(response.choices)
        except Exception:
            return False

    def _translate_api_error(self, error: Exception) -> ProviderError:
        err_str = str(error).lower()
        code = getattr(error, "status_code", None)
        if code == 401 or "401" in err_str or "unauthorized" in err_str:
            return AuthenticationError("OpenRouter", "401 Unauthorized — Invalid OpenRouter API key.")
        if code in (402, 403) or any(tok in err_str for tok in ("402", "403", "credits", "insufficient", "forbidden")):
            return AuthenticationError("OpenRouter", f"{code or 403} — OpenRouter credits exhausted or access denied.")
        if code == 429 or "429" in err_str or "rate limit" in err_str:
            return RateLimitError("OpenRouter")
        return ProviderError("OpenRouter", f"API error: {error}")


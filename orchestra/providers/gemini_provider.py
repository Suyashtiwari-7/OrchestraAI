"""OrchestraAI — Google Gemini & Imagen Provider Adapter."""

import io
from typing import Any, Iterator, Optional

from google import genai
from google.genai import types as genai_types

from .base import AuthenticationError, BaseProvider, GenerationResult, ImageResult, ProviderError, RateLimitError

_AUTH_TOKENS = ("401", "403", "api_key_invalid", "api key not valid", "unauthenticated", "permission_denied")
_TRANSIENT_TOKENS = ("429", "resource_exhausted", "503", "unavailable", "high demand", "overloaded")


class GeminiProvider(BaseProvider):
    """Provider adapter for Google Gemini API."""

    def __init__(self, api_key: str):
        if not api_key:
            raise AuthenticationError("Gemini")
        self._api_key = api_key
        self._client = genai.Client(api_key=api_key)

    @property
    def name(self) -> str:
        return "Gemini"

    @staticmethod
    def _build_contents(prompt: str, history: Optional[list[dict]], image_data: Optional[bytes]) -> list:
        contents = [
            genai_types.Content(
                role="user" if turn["role"] == "user" else "model",
                parts=[genai_types.Part(text=turn["content"])],
            )
            for turn in (history or ())
        ]
        parts = [genai_types.Part.from_bytes(data=image_data, mime_type="image/png")] if image_data else []
        parts.append(genai_types.Part.from_text(text=prompt))
        contents.append(genai_types.Content(role="user", parts=parts))
        return contents

    @staticmethod
    def _raise_gemini_error(exc: Exception, image_mode: bool = False) -> None:
        if isinstance(exc, (ProviderError, RateLimitError, AuthenticationError)):
            raise exc
        err_str = str(exc).lower()
        if any(tok in err_str for tok in _TRANSIENT_TOKENS):
            raise RateLimitError("Gemini")
        if not image_mode and any(tok in err_str for tok in _AUTH_TOKENS):
            raise AuthenticationError("Gemini", f"Gemini authentication error: {exc}")
        prefix = "Image generation error" if image_mode else "API error"
        raise ProviderError("Gemini", f"{prefix}: {exc}")

    @staticmethod
    def _build_gen_config(
        max_tokens: int,
        temperature: float,
        system_prompt: Optional[str],
        tools: Optional[list[dict]],
    ) -> genai_types.GenerateContentConfig:
        gen_config = genai_types.GenerateContentConfig(max_output_tokens=max_tokens, temperature=temperature)
        if system_prompt:
            gen_config.system_instruction = system_prompt
        if tools:
            decls = []
            for t in tools:
                fn = t.get("function") if isinstance(t, dict) else None
                if isinstance(fn, dict) and fn.get("name"):
                    decls.append(
                        genai_types.FunctionDeclaration(
                            name=fn["name"],
                            description=fn.get("description", ""),
                            parameters_json_schema=fn.get("parameters"),
                        )
                    )
            if decls:
                gen_config.tools = [genai_types.Tool(function_declarations=decls)]
        return gen_config

    @staticmethod
    def _extract_parts(parts: Any) -> tuple[str, list[dict[str, Any]]]:
        texts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        for idx, part in enumerate(parts or ()):
            if txt := getattr(part, "text", None):
                texts.append(txt)
            if (fc := getattr(part, "function_call", None)) is not None:
                fc_name = getattr(fc, "name", None)
                if isinstance(fc_name, str) and fc_name:
                    tool_calls.append({
                        "id": getattr(fc, "id", None) or f"gm_{idx}",
                        "name": fc_name,
                        "arguments": getattr(fc, "args", {}) or {},
                    })
        return "".join(texts), tool_calls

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
        """Generate text using a Gemini model via the google-genai SDK."""
        start = self._measure_latency()
        try:
            gen_config = self._build_gen_config(max_tokens, temperature, system_prompt, tools)
            contents = self._build_contents(prompt, history, image_data)
            response = self._client.models.generate_content(model=model_id, contents=contents, config=gen_config)
            cands = response.candidates or []
            parts = cands[0].content.parts if (cands and cands[0].content and cands[0].content.parts) else ()
            response_text, native_tools = self._extract_parts(parts)
            if not response_text and not native_tools:
                raise ProviderError("Gemini", "Empty response from model.")

            usage = response.usage_metadata
            return GenerationResult(
                content=response_text,
                model_used=model_id,
                provider="gemini",
                latency_ms=self._calc_latency(start),
                input_tokens=(usage.prompt_token_count or 0) if usage else 0,
                output_tokens=(usage.candidates_token_count or 0) if usage else 0,
                finish_reason=str(cands[0].finish_reason) if cands else "unknown",
                metadata={"tool_calls": native_tools} if native_tools else {},
            )
        except Exception as e:
            self._raise_gemini_error(e, image_mode=False)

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
        """Stream text and function_call deltas using Gemini generate_content_stream."""
        start = self._measure_latency()
        try:
            gen_config = self._build_gen_config(max_tokens, temperature, system_prompt, tools)
            contents = self._build_contents(prompt, history, image_data)
            emitted_any = False
            finish_reason = "stop"
            for chunk in self._client.models.generate_content_stream(model=model_id, contents=contents, config=gen_config):
                cands = getattr(chunk, "candidates", None) or []
                if not cands:
                    continue
                if getattr(cands[0], "finish_reason", None):
                    finish_reason = str(cands[0].finish_reason)
                parts = cands[0].content.parts if (cands[0].content and cands[0].content.parts) else ()
                chunk_text, chunk_tools = self._extract_parts(parts)
                if chunk_text:
                    emitted_any = True
                    yield {"type": "text", "text": chunk_text}
                for tc in chunk_tools:
                    emitted_any = True
                    yield {"type": "tool_call", **tc}
            if not emitted_any:
                raise ProviderError("Gemini", "Empty response from model.")
            yield {"type": "meta", "finish_reason": finish_reason, "latency_ms": self._calc_latency(start)}
        except Exception as e:
            self._raise_gemini_error(e, image_mode=False)

    def generate_image(self, prompt: str, model_id: str) -> ImageResult:
        """Generate an image using Google Imagen 3."""
        try:
            response = self._client.models.generate_images(
                model=model_id,
                prompt=prompt,
                config=genai_types.GenerateImagesConfig(number_of_images=1, output_mime_type="image/png"),
            )
            if not response.generated_images:
                raise ProviderError("Gemini", "No image was generated. The prompt may have been blocked by safety filters.")

            image = response.generated_images[0].image
            image_bytes = getattr(image, "_image_bytes", None)
            if not image_bytes:
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                image_bytes = buffer.getvalue()

            return ImageResult(image_data=image_bytes, mime_type="image/png", model_used=model_id, provider="gemini", prompt=prompt)
        except Exception as e:
            self._raise_gemini_error(e, image_mode=True)

    def health_check(self) -> bool:
        """Test Gemini API connectivity with a minimal request."""
        try:
            from ..config import MODELS
            health_model = MODELS["gemini-flash"].model_id if "gemini-flash" in MODELS else "gemini-3.5-flash"
            response = self._client.models.generate_content(
                model=health_model,
                contents="Say 'OK' and nothing else.",
                config=genai_types.GenerateContentConfig(max_output_tokens=10, temperature=0.0),
            )
            return bool(response.candidates)
        except Exception:
            return False

"""
OrchestraAI — Base Provider
============================
Abstract base class and shared OpenAI-compatible client wrapper for LLM providers.
"""

import re
import time
import base64
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

_THINK_BLOCK_RE = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)


def strip_think_tags(text: str) -> str:
    """Strip leading internal <think>...</think> reasoning blocks when answer text follows."""
    if "<think>" not in text:
        return text
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    return cleaned or text


class ProviderError(Exception):
    """Base exception for all provider-related errors."""

    def __init__(self, provider: str, message: str, retriable: bool = False):
        self.provider = provider
        self.retriable = retriable
        super().__init__(f"[{provider}] {message}")


class RateLimitError(ProviderError):
    """Raised when the API returns a rate limit (429) error."""

    def __init__(self, provider: str, retry_after: Optional[float] = None):
        self.retry_after = retry_after
        super().__init__(
            provider,
            f"Rate limited. Retry after {retry_after}s" if retry_after else "Rate limited.",
            retriable=True,
        )


class AuthenticationError(ProviderError):
    """Raised when the API key is invalid or missing."""

    def __init__(self, provider: str, detail: Optional[str] = None):
        super().__init__(provider, detail or "Invalid or missing API key.", retriable=False)


@dataclass
class GenerationResult:
    """Standardized result from any provider's generation call."""
    content: str
    model_used: str
    provider: str
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    finish_reason: str = "stop"
    metadata: dict = field(default_factory=dict)


@dataclass
class ImageResult:
    """Standardized result from image generation."""
    image_data: bytes
    mime_type: str = "image/png"
    model_used: str = ""
    provider: str = ""
    prompt: str = ""


class BaseProvider(ABC):
    """Abstract base class for LLM API providers."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable name of the provider."""
        ...

    @abstractmethod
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
        ...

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
        """Default streaming adapter falling back cleanly to `generate_text`."""
        kwargs: dict[str, Any] = {
            "prompt": prompt, "model_id": model_id, "system_prompt": system_prompt,
            "history": history, "max_tokens": max_tokens, "temperature": temperature, "image_data": image_data,
        }
        if tools:
            kwargs["tools"] = tools
        result = self.generate_text(**kwargs)
        for tc in result.metadata.get("tool_calls", ()) if isinstance(result.metadata, dict) else ():
            yield {"type": "tool_call", "id": tc.get("id"), "name": tc.get("name", ""), "arguments": tc.get("arguments")}
        if result.content:
            yield {"type": "text", "text": result.content}
        yield {"type": "meta", "finish_reason": result.finish_reason, "latency_ms": result.latency_ms}

    def generate_image(self, prompt: str, model_id: str) -> ImageResult:
        """Generate an image from a text prompt (supported by Imagen/Gemini)."""
        raise NotImplementedError(f"{self.name} does not support image generation.")

    @abstractmethod
    def health_check(self) -> bool:
        """Test if the provider's API is reachable and the key is valid."""
        ...

    def _measure_latency(self) -> float:
        return time.perf_counter()

    def _calc_latency(self, start_time: float) -> float:
        return (time.perf_counter() - start_time) * 1000


class OpenAICompatibleProvider(BaseProvider):
    """Shared chat-completions adapter for OpenAI-compatible SDK clients (Groq, NVIDIA NIM)."""

    _provider_slug: str = ""
    _health_model: str = ""
    _supports_vision: bool = False
    _rate_limit_exc: tuple[type[BaseException], ...] = ()
    _auth_exc: tuple[type[BaseException], ...] = ()
    _api_exc: tuple[type[BaseException], ...] = ()

    def _translate_api_error(self, error: Exception) -> ProviderError:
        return ProviderError(self.name, f"API error: {error}")

    def _build_messages(
        self,
        prompt: str,
        system_prompt: Optional[str],
        history: Optional[list[dict]],
        image_data: Optional[bytes],
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": t["role"], "content": t["content"]} for t in (history or ())
        ]
        if image_data is not None and self._supports_vision:
            b64_img = base64.b64encode(image_data).decode("ascii")
            messages.append({"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_img}"}},
            ]})
        else:
            messages.append({"role": "user", "content": prompt})
        return messages

    def _create_completion_with_tool_fallback(self, create_kwargs: dict[str, Any]):
        try:
            return self._client.chat.completions.create(**create_kwargs)
        except Exception as e:
            if "tools" in create_kwargs and any(tok in str(e).lower() for tok in ("tool", "function")):
                fallback_kwargs = {k: v for k, v in create_kwargs.items() if k not in ("tools", "tool_choice")}
                return self._client.chat.completions.create(**fallback_kwargs)
            raise

    @staticmethod
    def _extract_native_tools(message: Any) -> list[dict[str, Any]]:
        raw_tc = getattr(message, "tool_calls", None)
        if not isinstance(raw_tc, (list, tuple)):
            return []
        out: list[dict[str, Any]] = []
        for idx, tc in enumerate(raw_tc):
            fn = getattr(tc, "function", None)
            fn_name = getattr(fn, "name", None) if fn is not None else None
            if isinstance(fn_name, str) and fn_name:
                tc_id = getattr(tc, "id", None)
                out.append({
                    "id": tc_id if isinstance(tc_id, str) and tc_id else f"tc_{idx}",
                    "name": fn_name,
                    "arguments": getattr(fn, "arguments", "{}"),
                })
        return out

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
        start = self._measure_latency()
        try:
            messages = self._build_messages(prompt, system_prompt, history, image_data)
            create_kwargs: dict[str, Any] = {
                "model": model_id, "messages": messages, "max_tokens": max_tokens, "temperature": temperature,
            }
            if tools:
                create_kwargs["tools"] = tools
                create_kwargs["tool_choice"] = "auto"
            resp = self._create_completion_with_tool_fallback(create_kwargs)
            choice = resp.choices[0]
            response_text = strip_think_tags(choice.message.content or getattr(choice.message, "reasoning_content", None) or "")
            native_tools = self._extract_native_tools(choice.message)
            if not response_text and not native_tools:
                raise ProviderError(self.name, "Empty response from model.")
            return GenerationResult(
                content=response_text, model_used=model_id, provider=self._provider_slug,
                latency_ms=self._calc_latency(start),
                input_tokens=resp.usage.prompt_tokens if resp.usage else 0,
                output_tokens=resp.usage.completion_tokens if resp.usage else 0,
                finish_reason=choice.finish_reason or "stop",
                metadata={"tool_calls": native_tools} if native_tools else {},
            )
        except self._rate_limit_exc:
            raise RateLimitError(self.name)
        except self._auth_exc:
            raise AuthenticationError(self.name, "401 Unauthorized — Invalid API key.")
        except self._api_exc as e:
            raise self._translate_api_error(e)
        except Exception as e:
            if isinstance(e, (ProviderError, RateLimitError, AuthenticationError)):
                raise
            raise ProviderError(self.name, f"Unexpected error: {e}")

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
        start = self._measure_latency()
        try:
            messages = self._build_messages(prompt, system_prompt, history, image_data)
            create_kwargs: dict[str, Any] = {
                "model": model_id, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": True,
            }
            if tools:
                create_kwargs["tools"] = tools
                create_kwargs["tool_choice"] = "auto"

            stream = self._create_completion_with_tool_fallback(create_kwargs)
            tool_bufs: dict[int, dict[str, Any]] = {}
            think_buf = ""
            think_state = "check"  # check -> inside | done
            reasoning_pieces: list[str] = []
            finish_reason = "stop"
            emitted_any = False

            for chunk in stream:
                choices = getattr(chunk, "choices", None)
                if not isinstance(choices, (list, tuple)) or not choices:
                    continue
                c0 = choices[0]
                if getattr(c0, "finish_reason", None):
                    finish_reason = c0.finish_reason
                delta = getattr(c0, "delta", None)
                if delta is None:
                    continue

                raw_tcs = getattr(delta, "tool_calls", None)
                if isinstance(raw_tcs, (list, tuple)):
                    for pos, tc in enumerate(raw_tcs):
                        t_idx = getattr(tc, "index", None)
                        idx = t_idx if isinstance(t_idx, int) else pos
                        slot = tool_bufs.setdefault(idx, {"id": None, "name": "", "arguments": []})
                        tc_id = getattr(tc, "id", None)
                        if isinstance(tc_id, str) and tc_id:
                            slot["id"] = tc_id
                        fn = getattr(tc, "function", None)
                        if fn is not None:
                            fn_name = getattr(fn, "name", None)
                            if isinstance(fn_name, str) and fn_name:
                                slot["name"] += fn_name
                            fn_args = getattr(fn, "arguments", None)
                            if isinstance(fn_args, str) and fn_args:
                                slot["arguments"].append(fn_args)

                piece = getattr(delta, "content", None)
                if not isinstance(piece, str) or not piece:
                    rc = getattr(delta, "reasoning_content", None)
                    if isinstance(rc, str) and rc:
                        reasoning_pieces.append(rc)
                    continue

                if think_state == "done":
                    emitted_any = True
                    yield {"type": "text", "text": piece}
                else:
                    think_buf += piece
                    if think_state == "check":
                        stripped = think_buf.lstrip()
                        if not stripped:
                            continue
                        if stripped.startswith("<think>"):
                            think_state = "inside"
                        elif "<think>".startswith(stripped):
                            continue
                        else:
                            think_state = "done"
                            emitted_any = True
                            yield {"type": "text", "text": think_buf}
                            think_buf = ""
                            continue
                    if think_state == "inside" and "</think>" in think_buf:
                        _, _, after = think_buf.partition("</think>")
                        think_buf = ""
                        think_state = "done"
                        cleaned_after = after.lstrip()
                        if cleaned_after:
                            emitted_any = True
                            yield {"type": "text", "text": cleaned_after}

            if think_buf and think_state != "inside":
                emitted_any = True
                yield {"type": "text", "text": think_buf}

            for idx in sorted(tool_bufs):
                slot = tool_bufs[idx]
                if slot["name"]:
                    emitted_any = True
                    yield {
                        "type": "tool_call",
                        "id": slot["id"] or f"tc_{idx}",
                        "name": slot["name"],
                        "arguments": "".join(slot["arguments"]) or "{}",
                    }

            if not emitted_any and reasoning_pieces:
                fallback_text = strip_think_tags("".join(reasoning_pieces))
                if fallback_text:
                    emitted_any = True
                    yield {"type": "text", "text": fallback_text}

            if not emitted_any:
                raise ProviderError(self.name, "Empty response from model.")
            yield {"type": "meta", "finish_reason": finish_reason, "latency_ms": self._calc_latency(start)}
        except self._rate_limit_exc:
            raise RateLimitError(self.name)
        except self._auth_exc:
            raise AuthenticationError(self.name, "401 Unauthorized — Invalid API key.")
        except self._api_exc as e:
            raise self._translate_api_error(e)
        except Exception as e:
            if isinstance(e, (ProviderError, RateLimitError, AuthenticationError)):
                raise
            raise ProviderError(self.name, f"Unexpected error: {e}")

    def health_check(self) -> bool:
        """Test API connectivity with a minimal request."""
        try:
            response = self._client.chat.completions.create(
                model=self._health_model,
                messages=[{"role": "user", "content": "Say OK"}],
                max_tokens=5,
                temperature=0.0,
            )
            return bool(response.choices)
        except Exception:
            return False

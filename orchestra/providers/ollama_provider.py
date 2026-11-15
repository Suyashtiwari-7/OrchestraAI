"""
OrchestraAI — Ollama Provider
=============================
Adapter for local Ollama server. Handles text and multimodal generation using local models.
"""

import base64
import json
import requests
from typing import Any, Dict, Iterator, List, Optional

from .base import BaseProvider, GenerationResult, ProviderError, strip_think_tags


class OllamaProvider(BaseProvider):
    """Provider adapter for local Ollama service."""

    def __init__(self, host: str = "http://localhost:11434"):
        self._host = host.rstrip("/")

    @property
    def name(self) -> str:
        return "Ollama"

    def _build_payload(
        self,
        prompt: str,
        model_id: str,
        system_prompt: Optional[str],
        history: Optional[List[Dict[str, Any]]],
        max_tokens: int,
        temperature: float,
        image_data: Optional[bytes],
        stream: bool,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        messages = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
            {"role": t["role"], "content": t["content"]} for t in (history or ())
        ]
        user_msg: Dict[str, Any] = {"role": "user", "content": prompt}
        if image_data is not None:
            user_msg["images"] = [base64.b64encode(image_data).decode("ascii")]
        messages.append(user_msg)
        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": stream,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = tools
        return payload

    def generate_text(
        self,
        prompt: str,
        model_id: str,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        image_data: Optional[bytes] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> GenerationResult:
        """Generate text using local Ollama chat API."""
        start = self._measure_latency()
        payload = self._build_payload(prompt, model_id, system_prompt, history, max_tokens, temperature, image_data, False, tools)
        try:
            response = requests.post(f"{self._host}/api/chat", json=payload, timeout=90)
            if response.status_code != 200:
                raise ProviderError("Ollama", f"Ollama returned status {response.status_code}: {response.text}")
            data = response.json()
            msg = data.get("message", {}) or {}
            tool_calls = [
                {
                    "id": f"ol_{idx}",
                    "name": tc["function"].get("name", ""),
                    "arguments": tc["function"].get("arguments", {}),
                }
                for idx, tc in enumerate(msg.get("tool_calls") or ())
                if isinstance(tc, dict) and isinstance(tc.get("function"), dict)
            ]
            return GenerationResult(
                content=strip_think_tags(str(msg.get("content", "")).strip()),
                model_used=model_id, provider="ollama", latency_ms=self._calc_latency(start),
                input_tokens=data.get("prompt_eval_count", 0), output_tokens=data.get("eval_count", 0), finish_reason="stop",
                metadata={"tool_calls": tool_calls} if tool_calls else {},
            )
        except Exception as e:
            if isinstance(e, ProviderError):
                raise
            raise ProviderError("Ollama", f"Could not connect to Ollama at {self._host}. Ensure Ollama is running. Error: {e}")

    def stream_text(
        self,
        prompt: str,
        model_id: str,
        system_prompt: Optional[str] = None,
        history: Optional[List[Dict[str, Any]]] = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        image_data: Optional[bytes] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Stream NDJSON text & tool_call events from local Ollama."""
        start = self._measure_latency()
        payload = self._build_payload(prompt, model_id, system_prompt, history, max_tokens, temperature, image_data, True, tools)
        try:
            with requests.post(f"{self._host}/api/chat", json=payload, stream=True, timeout=(5, 90)) as resp:
                if resp.status_code != 200:
                    raise ProviderError("Ollama", f"Ollama returned status {resp.status_code}: {resp.text}")
                for line in resp.iter_lines(decode_unicode=True):
                    if not line:
                        continue
                    chunk = json.loads(line)
                    msg = chunk.get("message", {}) or {}
                    for idx, tc in enumerate(msg.get("tool_calls") or ()):
                        if isinstance(tc, dict) and isinstance(tc.get("function"), dict):
                            yield {"type": "tool_call", "id": f"ol_{idx}", "name": tc["function"].get("name", ""), "arguments": tc["function"].get("arguments", {})}
                    if delta := msg.get("content"):
                        yield {"type": "text", "text": delta}
                    if chunk.get("done"):
                        break
            yield {"type": "meta", "finish_reason": "stop", "latency_ms": self._calc_latency(start)}
        except Exception as e:
            if isinstance(e, ProviderError):
                raise
            raise ProviderError("Ollama", f"Could not connect to Ollama at {self._host}. Ensure Ollama is running. Error: {e}")

    def health_check(self) -> bool:
        """Verify Ollama service is reachable and responsive."""
        try:
            return requests.get(f"{self._host}/api/tags", timeout=3).status_code == 200
        except Exception:
            return False

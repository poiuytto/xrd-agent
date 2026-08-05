from __future__ import annotations

import json
import base64
import mimetypes
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .contracts import validate_contract


DEFAULT_QWEN_ENDPOINT = "http://118.145.32.160:21280/v1/chat/completions"
DEFAULT_QWEN_MODEL = "Qwen3.6-27B"


class QwenClient:
    def __init__(self, endpoint: str = DEFAULT_QWEN_ENDPOINT, model: str = DEFAULT_QWEN_MODEL, timeout: float = 300.0, *, max_tokens: int = 1024, temperature: float = 0.7, enable_thinking: bool = False) -> None:
        self.endpoint, self.model, self.timeout = endpoint, model, timeout
        self.max_tokens, self.temperature, self.enable_thinking = max_tokens, temperature, enable_thinking

    def complete(self, *, prompt: str, image: Path | None = None, schema: dict[str, Any]) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image:
            encoded = base64.b64encode(image.read_bytes()).decode("ascii")
            mime = mimetypes.guess_type(image.name)[0] or "image/png"
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(self.endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = json.loads(response.read().decode())
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise RuntimeError(
                f"Qwen endpoint unavailable: {self.endpoint} ({reason}). "
                "Start the OpenAI-compatible Qwen service or pass its reachable URL with --endpoint."
            ) from exc
        payload = raw.get("choices", [{}])[0].get("message", {}).get("content", raw)
        if isinstance(payload, str):
            payload = json.loads(payload)
        validate_contract(payload, schema)
        return payload


class StaticQwenClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)

    def complete(self, *, prompt: str, image: Path | None = None, schema: dict[str, Any]) -> dict[str, Any]:
        if not self.responses:
            raise RuntimeError("no static Qwen response left")
        response = self.responses.pop(0)
        validate_contract(response, schema)
        return response

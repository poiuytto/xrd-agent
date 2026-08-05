from __future__ import annotations

import json
import base64
import mimetypes
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .contracts import normalize_contract_payload, validate_contract
from ..domain.errors import SafetyViolation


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
        contract_hint = _contract_hint(schema)
        request_prompt = f"{prompt}\n\n{contract_hint}"
        last_error: Exception | None = None
        payload: Any = None
        for attempt in range(2):
            try:
                raw = self._request(content, request_prompt)
                payload = normalize_contract_payload(_decode_payload(raw), schema)
                validate_contract(payload, schema)
                return payload
            except (SafetyViolation, TypeError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt == 0:
                    request_prompt = (
                        f"{prompt}\n\n{contract_hint}\n"
                        f"上一条输出不符合契约（{exc}）。请重新输出完整 JSON；不要解释、不要 Markdown、不要省略字段。"
                    )
        raise SafetyViolation(
            f"Qwen response failed contract after retry: {last_error}; {_response_summary(payload)}"
        ) from last_error

    def _request(self, content: list[dict[str, Any]], prompt: str) -> dict[str, Any]:
        request_content = list(content)
        request_content[0] = {"type": "text", "text": prompt}
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": request_content}],
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(self.endpoint, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise RuntimeError(
                f"Qwen endpoint unavailable: {self.endpoint} ({reason}). "
                "Start the OpenAI-compatible Qwen service or pass its reachable URL with --endpoint."
            ) from exc


def _contract_hint(schema: dict[str, Any]) -> str:
    required = schema.get("required", [])
    properties = schema.get("properties", {})
    field_descriptions = []
    for name in required:
        rule = properties.get(name, {})
        kind = rule.get("type", "any") if isinstance(rule, dict) else "any"
        field_descriptions.append(f"{name}({kind})")
    fields = ", ".join(field_descriptions) or "无必填字段"
    return f"只输出一个 JSON 对象，必须包含以下字段：{fields}。不要输出 Markdown、解释或额外文本。"


def _decode_payload(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SafetyViolation("Qwen HTTP response is not a JSON object")
    choices = raw.get("choices") or []
    message = choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
    payload: Any = message.get("content") or message.get("reasoning") or raw
    if isinstance(payload, list):
        payload = "".join(item.get("text", "") for item in payload if isinstance(item, dict))
    if isinstance(payload, str):
        text = payload.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(lines[1:-1]) if len(lines) >= 3 else text
        payload = json.loads(text)
    if not isinstance(payload, dict):
        raise SafetyViolation("Qwen response is not a JSON object")
    return payload


def _response_summary(payload: Any) -> str:
    if isinstance(payload, dict):
        action = f", action={payload['action']!r}" if "action" in payload else ""
        return f"response_keys={sorted(payload.keys())}{action}"
    return f"response_type={type(payload).__name__}"


class StaticQwenClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)

    def complete(self, *, prompt: str, image: Path | None = None, schema: dict[str, Any]) -> dict[str, Any]:
        if not self.responses:
            raise RuntimeError("no static Qwen response left")
        response = self.responses.pop(0)
        response = normalize_contract_payload(response, schema)
        validate_contract(response, schema)
        return response

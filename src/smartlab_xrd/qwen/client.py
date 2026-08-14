from __future__ import annotations

import base64
import http.client
import json
import mimetypes
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..domain.errors import SafetyViolation
from .contracts import normalize_contract_payload, validate_contract


DEFAULT_QWEN_ENDPOINT = "http://118.145.32.160:21280/v1/chat/completions"
DEFAULT_QWEN_MODEL = "Qwen3.6-27B"


class QwenClient:
    def __init__(
        self,
        endpoint: str = DEFAULT_QWEN_ENDPOINT,
        model: str = DEFAULT_QWEN_MODEL,
        timeout: float = 300.0,
        *,
        max_tokens: int = 1024,
        temperature: float = 0.7,
        enable_thinking: bool = False,
        on_complete=None,
        on_start=None,
        on_retry=None,
        on_error=None,
    ) -> None:
        self.endpoint, self.model, self.timeout = endpoint, model, timeout
        self.max_tokens, self.temperature, self.enable_thinking = max_tokens, temperature, enable_thinking
        self.on_complete = on_complete
        self.on_start = on_start
        self.on_retry = on_retry
        self.on_error = on_error

    def complete(self, *, prompt: str, image: Path | None = None, images: list[Path] | None = None, schema: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
        context = context or {}
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        image_paths = list(images or [])
        if image is not None:
            image_paths.insert(0, image)
        for image_path in image_paths:
            encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
            mime = mimetypes.guess_type(image_path.name)[0] or "image/png"
            content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}})
        contract_hint = _contract_hint(schema)
        request_prompt = f"{prompt}\n\n{contract_hint}"
        last_error: Exception | None = None
        payload: Any = None
        visual_info = {
            "image": str(image) if image is not None else None,
            "images": [str(path) for path in (images or [])],
        }
        for attempt in range(2):
            try:
                self._notify(self.on_start, {
                    "attempt": attempt + 1,
                    "context": context,
                    "schema_required": list(schema.get("required", [])),
                    **visual_info,
                })
                raw = self._request(content, request_prompt)
                payload = normalize_contract_payload(_decode_payload(raw), schema)
                validate_contract(payload, schema)
                self._notify(self.on_complete, {
                    "index": None,
                    "model": self.model,
                    **visual_info,
                    "schema_required": list(schema.get("required", [])),
                    "response": payload,
                    "context": context,
                })
                return payload
            except _QwenTransportError as exc:
                last_error = exc
                if attempt == 0:
                    self._notify(self.on_retry, {"next_attempt": 2, "error": str(exc), "context": context, "schema_required": list(schema.get("required", [])), **visual_info})
                    continue
                error = _endpoint_error(self.endpoint, exc)
                self._notify(self.on_error, {
                    "error": str(error),
                    "context": context,
                    "schema_required": list(schema.get("required", [])),
                    **visual_info,
                })
                raise error from exc
            except (SafetyViolation, TypeError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt == 0:
                    self._notify(self.on_retry, {"next_attempt": 2, "error": str(exc), "context": context, "schema_required": list(schema.get("required", [])), **visual_info})
                    request_prompt = (
                        f"{prompt}\n\n{contract_hint}\n"
                        f"The previous output violated the contract ({exc}). Retry with a complete JSON object only; "
                        "do not add explanation, Markdown, or omitted fields."
                    )
        self._notify(self.on_error, {"error": str(last_error), "context": context, "schema_required": list(schema.get("required", [])), **visual_info})
        raise SafetyViolation(
            f"Qwen response failed contract after retry: {last_error}; {_response_summary(payload)}"
        ) from last_error

    @staticmethod
    def _notify(callback, info: dict[str, Any]) -> None:
        if callback is not None:
            try:
                callback(info)
            except Exception:
                pass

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
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode())
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as exc:
            raise _QwenTransportError(str(getattr(exc, "reason", exc))) from exc


class _QwenTransportError(RuntimeError):
    """An idempotent Qwen request can safely be retried once."""


def _endpoint_error(endpoint: str, exc: Exception) -> RuntimeError:
    return RuntimeError(
        f"Qwen endpoint unavailable after retry: {endpoint} ({exc}). "
        "Check the OpenAI-compatible Qwen service or pass its reachable URL with --endpoint."
    )


class StaticQwenClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)

    def complete(self, *, prompt: str, image: Path | None = None, images: list[Path] | None = None, schema: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.responses:
            raise RuntimeError("no static Qwen response left")
        response = normalize_contract_payload(self.responses.pop(0), schema)
        validate_contract(response, schema)
        return response


class RecordingQwenClient:
    """Record real structured Qwen calls while preserving the client seam."""

    def __init__(self, client, trace_path: Path) -> None:
        self.client = client
        self.trace_path = trace_path
        self.calls: list[dict[str, Any]] = []
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)

    def complete(self, *, prompt: str, image: Path | None = None, images: list[Path] | None = None, schema: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.client.complete(prompt=prompt, image=image, images=images, schema=schema, context=context)
        self.calls.append({
            "index": len(self.calls) + 1,
            "prompt": prompt,
            "image": str(image) if image is not None else None,
            "images": [str(path) for path in (images or [])],
            "schema_required": list(schema.get("required", [])),
            "response": result,
        })
        self.trace_path.write_text(json.dumps(self.calls, ensure_ascii=False, indent=2), encoding="utf-8")
        return result


def _contract_hint(schema: dict[str, Any]) -> str:
    required = schema.get("required", [])
    properties = schema.get("properties", {})
    field_descriptions = []
    for name in required:
        rule = properties.get(name, {})
        kind = rule.get("type", "any") if isinstance(rule, dict) else "any"
        field_descriptions.append(f"{name}({kind})")
    fields = ", ".join(field_descriptions) or "no required fields"
    point_hint = " For click actions, point must be exactly {space: frame_norm, x: 0..1, y: 0..1}." if "point" in properties else ""
    return f"Return exactly one JSON object containing these required fields: {fields}. Do not output Markdown or extra text.{point_hint}"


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

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import TransportResponse


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    backoff_seconds: float = 0.2
    timeout_seconds: float = 30.0


class HttpTransport:
    def __init__(self, base_url: str, artifact_dir: Path, retry: RetryPolicy = RetryPolicy()) -> None:
        self.base_url = base_url.rstrip("/")
        self.artifact_dir = artifact_dir
        self.retry = retry
        self.artifact_dir.mkdir(parents=True, exist_ok=True)

    def request(self, method: str, path: str, *, payload: dict[str, Any] | None = None, files: dict[str, Path] | None = None, idempotency_key: str | None = None) -> TransportResponse:
        request_id = str(uuid.uuid4())
        body, content_type = self._encode(payload or {}, files or {})
        request = urllib.request.Request(self.base_url + "/" + path.lstrip("/"), data=body, method=method, headers={"Content-Type": content_type, "X-Request-ID": request_id, "Idempotency-Key": idempotency_key or request_id})
        last: Exception | None = None
        for attempt in range(1, self.retry.attempts + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.retry.timeout_seconds) as response:
                    raw = response.read().decode()
                    result = TransportResponse(response.status, json.loads(raw) if raw else {}, request_id)
                self._save_trace(request_id, method, path, payload, files, result)
                return result
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = exc
                if attempt < self.retry.attempts:
                    time.sleep(self.retry.backoff_seconds * attempt)
        self._save_trace(request_id, method, path, payload, files, None, error=str(last))
        raise RuntimeError(f"Xtalyst request failed after {self.retry.attempts} attempts") from last

    def _encode(self, payload: dict[str, Any], files: dict[str, Path]) -> tuple[bytes, str]:
        if not files:
            return json.dumps(payload).encode(), "application/json"
        boundary = "----smartlab-xrd-" + uuid.uuid4().hex
        chunks: list[bytes] = []
        for key, value in payload.items():
            chunks.extend([f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()])
        for key, path in files.items():
            chunks.extend([f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; filename=\"{path.name}\"\r\nContent-Type: application/octet-stream\r\n\r\n".encode(), path.read_bytes(), b"\r\n"])
        chunks.append(f"--{boundary}--\r\n".encode())
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"

    def _save_trace(self, request_id: str, method: str, path: str, payload: dict[str, Any] | None, files: dict[str, Path] | None, response: TransportResponse | None, error: str | None = None) -> None:
        trace = {"request_id": request_id, "method": method, "path": path, "payload": payload or {}, "files": {key: str(value) for key, value in (files or {}).items()}, "response": response.payload if response else None, "status_code": response.status_code if response else None, "error": error}
        (self.artifact_dir / f"{request_id}.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")

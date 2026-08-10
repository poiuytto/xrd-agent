from __future__ import annotations

import json
import time
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from .models import TransportResponse


_TRANSIENT_STATUSES = {502, 503, 504, 520, 522, 524, 530}


class TransientXtalystError(RuntimeError):
    """An exhausted retry budget for a retryable Xtalyst transport failure."""

    def __init__(self, method: str, path: str, detail: str) -> None:
        super().__init__(f"Xtalyst {method} {path} temporarily failed: {detail}")


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    backoff_seconds: float = 0.2
    timeout_seconds: float = 30.0


class HttpTransport:
    """Xtalyst web-form transport, matching the proven xrd_workflow upload flow."""

    def __init__(
        self,
        base_url: str,
        artifact_dir: Path,
        retry: RetryPolicy = RetryPolicy(),
        *,
        trust_env: bool = False,
        session=None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.artifact_dir = artifact_dir
        self.retry = retry
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self.session = session or requests.Session()
        # Matches xrd_workflow: inherited Windows proxy settings can break the
        # Cloudflare-backed Xtalyst endpoint.  Opt in explicitly when needed.
        self.session.trust_env = trust_env

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        files: dict[str, Path] | None = None,
        idempotency_key: str | None = None,
    ) -> TransportResponse:
        request_id = str(uuid.uuid4())
        fields = {key: str(value) for key, value in (payload or {}).items() if value is not None and str(value) != ""}
        upload_files = files or {}
        headers = {"X-Request-ID": request_id, "Idempotency-Key": idempotency_key or request_id}
        url = self.base_url + "/" + path.lstrip("/")
        last_error: str | None = None

        for attempt in range(1, self.retry.attempts + 1):
            try:
                response = self._send(method, url, fields, upload_files, headers)
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.retry.attempts:
                    time.sleep(self.retry.backoff_seconds * attempt)
                    continue
                self._save_trace(request_id, method, path, fields, upload_files, None, error=last_error)
                raise RuntimeError(f"Xtalyst {method} {path} request failed after {attempt} attempts: {last_error}") from exc

            status = int(response.status_code)
            if status >= 400:
                detail = _response_detail(response)
                last_error = f"HTTP {status} {getattr(response, 'reason', '')}".strip()
                if detail:
                    last_error += f": {detail}"
                self._save_trace(request_id, method, path, fields, upload_files, None, status_code=status, error=last_error)
                if status in _TRANSIENT_STATUSES and attempt < self.retry.attempts:
                    time.sleep(self.retry.backoff_seconds * attempt)
                    continue
                if status in _TRANSIENT_STATUSES:
                    raise TransientXtalystError(method, path, last_error)
                raise RuntimeError(f"Xtalyst {method} {path} failed: {last_error}")

            try:
                response_payload = response.json() if getattr(response, "text", "") else {}
            except ValueError as exc:
                last_error = f"invalid JSON response: {_response_detail(response)}"
                self._save_trace(request_id, method, path, fields, upload_files, None, status_code=status, error=last_error)
                raise RuntimeError(f"Xtalyst {method} {path} failed: {last_error}") from exc
            result = TransportResponse(status, response_payload, request_id)
            self._save_trace(request_id, method, path, fields, upload_files, result)
            return result

        raise RuntimeError(f"Xtalyst {method} {path} failed: {last_error or 'unknown error'}")

    def _send(
        self,
        method: str,
        url: str,
        fields: dict[str, str],
        files: dict[str, Path],
        headers: dict[str, str],
    ):
        method = method.upper()
        if method == "GET":
            return self.session.get(url, params=fields or None, headers=headers, timeout=self.retry.timeout_seconds)
        if method == "POST" and files:
            # Requests constructs the same multipart/form-data body as the
            # established xrd_workflow XtalystClient.  Do not pre-set
            # Content-Type: requests owns the boundary.
            with ExitStack() as stack:
                form_files = {
                    key: (path.name, stack.enter_context(path.open("rb")))
                    for key, path in files.items()
                }
                return self.session.post(
                    url,
                    data=fields,
                    files=form_files,
                    headers=headers,
                    timeout=self.retry.timeout_seconds,
                )
        if method == "POST":
            return self.session.post(url, data=fields, headers=headers, timeout=self.retry.timeout_seconds)
        return self.session.request(method, url, data=fields or None, headers=headers, timeout=self.retry.timeout_seconds)

    def _save_trace(
        self,
        request_id: str,
        method: str,
        path: str,
        payload: dict[str, Any],
        files: dict[str, Path],
        response: TransportResponse | None,
        *,
        status_code: int | None = None,
        error: str | None = None,
    ) -> None:
        trace = {
            "request_id": request_id,
            "method": method,
            "path": path,
            "payload": payload,
            "files": {key: str(value) for key, value in files.items()},
            "response": response.payload if response else None,
            "status_code": response.status_code if response else status_code,
            "error": error,
        }
        (self.artifact_dir / f"{request_id}.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")


def _response_detail(response) -> str:
    text = str(getattr(response, "text", "") or "").strip().replace("\n", " ")
    return text[:500]

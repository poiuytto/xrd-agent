from __future__ import annotations

from pathlib import Path
from typing import Any

from .xtalyst.models import TransportResponse


class LocalXtalystTransport:
    """Deterministic local stand-in for the Xtalyst HTTP contract.

    It keeps the production ``XtalystAdapter`` and job semantics in the loop,
    while avoiding a network dependency during the SmartLab UI simulation.
    """

    def __init__(self, *, trace_path: Path | None = None) -> None:
        self.trace_path = trace_path
        self.calls: list[dict[str, Any]] = []
        if trace_path is not None:
            trace_path.parent.mkdir(parents=True, exist_ok=True)

    def request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        files: dict[str, Path] | None = None,
        idempotency_key: str | None = None,
    ) -> TransportResponse:
        call = {
            "method": method,
            "path": path,
            "payload": payload or {},
            "files": {key: str(value) for key, value in (files or {}).items()},
            "idempotency_key": idempotency_key,
        }
        self.calls.append(call)
        self._save_trace()
        if method == "POST" and path == "/api/coarse_survey":
            return TransportResponse(200, {
                "status": "completed",
                "coarse_id": "local-coarse-001",
                "scan_advisor": {
                    "cli": "--scan_mode 1D_scan --start 12 --stop 88 --step 0.05 --speed 5",
                    "recommended": {"start": 12.0, "stop": 88.0, "step_advisory": 0.05, "speed": 5.0},
                },
            }, f"local-{len(self.calls):04d}")
        if method == "POST" and path == "/api/jobs":
            return TransportResponse(200, {
                "status": "completed",
                "job_id": "local-analysis-001",
                "pipeline_output": {
                    "overall_verdict": "accepted",
                    "rwp": 7.5,
                    "formula": "Al2O3",
                    "space_group": "R-3c",
                    "recommendation": "complete",
                },
            }, f"local-{len(self.calls):04d}")
        if method == "GET" and path.startswith("/api/jobs/"):
            return TransportResponse(200, {
                "status": "completed",
                "job_id": path.split("/")[-1],
            }, f"local-{len(self.calls):04d}")
        raise RuntimeError(f"unsupported local Xtalyst request: {method} {path}")

    def _save_trace(self) -> None:
        if self.trace_path is not None:
            import json

            self.trace_path.write_text(json.dumps(self.calls, ensure_ascii=False, indent=2), encoding="utf-8")

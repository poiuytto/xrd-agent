from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TransportResponse:
    status_code: int
    payload: dict[str, Any]
    request_id: str | None = None


@dataclass(frozen=True)
class JobResult:
    job_id: str
    status: str
    payload: dict[str, Any] = field(default_factory=dict)

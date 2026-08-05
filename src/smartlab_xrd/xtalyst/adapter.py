from __future__ import annotations

from pathlib import Path
from typing import Any

from ..domain.models import AnalysisResult, Sample, ScanAdvice
from .jobs import JobStore
from .models import JobResult


class XtalystAdapter:
    def __init__(self, transport, jobs: JobStore) -> None:
        self.transport, self.jobs = transport, jobs

    def survey(self, coarse_file: Path, sample_prior: Sample) -> ScanAdvice:
        key = f"survey:{coarse_file.resolve()}"
        previous = self.jobs.load().get(key)
        if previous:
            return ScanAdvice(**previous)
        response = self.transport.request("POST", "/scan-advisor", payload={"sample": sample_prior.to_dict()}, files={"coarse_file": coarse_file}, idempotency_key=key)
        payload = response.payload
        advice = ScanAdvice(coarse_id=str(payload["coarse_id"]), scan_mode=str(payload.get("scan_mode", "1D_scan")), start=float(payload["start"]), stop=float(payload["stop"]), step=float(payload["step"]), speed=float(payload["speed"]), raw=payload)
        self.jobs.put(key, advice.to_dict())
        return advice

    def analyze(self, coarse_file: Path, fine_file: Path, sample_prior: Sample) -> AnalysisResult:
        key = f"analysis:{coarse_file.resolve()}:{fine_file.resolve()}"
        previous = self.jobs.load().get(key)
        if previous:
            return AnalysisResult(**previous)
        response = self.transport.request("POST", "/analysis", payload={"sample": sample_prior.to_dict()}, files={"coarse_file": coarse_file, "fine_file": fine_file}, idempotency_key=key)
        payload = response.payload
        result = AnalysisResult(job_id=str(payload["job_id"]), status=str(payload.get("status", "submitted")), verdict=payload.get("overall_verdict"), rwp=_number(payload.get("rwp")), formula=payload.get("formula"), space_group=payload.get("space_group"), recommendation=payload.get("recommendation"), raw=payload)
        self.jobs.put(key, result.to_dict())
        return result

    def resume(self, job_id: str) -> JobResult:
        response = self.transport.request("GET", f"/jobs/{job_id}", idempotency_key=f"resume:{job_id}")
        return JobResult(job_id=job_id, status=str(response.payload.get("status", "unknown")), payload=response.payload)


def _number(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None

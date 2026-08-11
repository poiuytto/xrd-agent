from __future__ import annotations

import time
import re
import uuid
from pathlib import Path
from typing import Any, Callable

from ..domain.models import AnalysisResult, Sample, ScanAdvice
from .jobs import JobStore
from .models import JobResult
from .transport import TransientXtalystError


class XtalystJobTimeout(TimeoutError):
    """A job remained non-terminal until the operator-selected wait deadline."""

    def __init__(self, job_id: str, last_status: str, last_payload: dict[str, Any]) -> None:
        self.job_id = job_id
        self.last_status = last_status
        self.last_payload = last_payload
        stage = str(last_payload.get("stage") or "unknown")
        message = str(last_payload.get("message") or "").strip()
        suffix = f", message={message}" if message else ""
        super().__init__(f"Xtalyst job timed out: {job_id} (last_status={last_status}, stage={stage}{suffix})")


class XtalystAdapter:
    def __init__(self, transport, jobs: JobStore, *, survey_timeout: float = 300.0, survey_poll_interval: float = 2.0) -> None:
        self.transport, self.jobs = transport, jobs
        self.survey_timeout, self.survey_poll_interval = survey_timeout, survey_poll_interval

    def survey(self, coarse_file: Path, sample_prior: Sample) -> ScanAdvice:
        key = f"survey:{coarse_file.resolve()}"
        previous = self.jobs.load().get(key)
        if previous:
            return ScanAdvice(**previous)
        response = self.transport.request(
            "POST", "/api/coarse_survey",
            payload={"elemental_prior": ",".join(sample_prior.elements), "target_crystal_system": sample_prior.crystal_system or ""},
            files={"intensity_csv": coarse_file}, idempotency_key=key,
        )
        payload = response.payload
        status = str(payload.get("status", "ok")).casefold()
        completed = {"ok", "complete", "completed", "done"}
        failed = {"failed", "error", "cancelled", "rejected"}
        coarse_id = str(payload.get("coarse_id") or "")
        if status in failed:
            raise RuntimeError(_survey_failure_message(payload, status))
        if status not in completed:
            if not coarse_id:
                raise RuntimeError(
                    "Xtalyst coarse survey did not return coarse_id for a pending request "
                    f"(status={status or 'missing'}): {_survey_failure_message(payload, status)}"
                )
            payload = self._wait_coarse_survey(coarse_id)
        advice = self._advice_from_payload(payload, coarse_id=coarse_id)
        self.jobs.put(key, advice.to_dict())
        return advice

    def analyze(self, coarse_file: Path, fine_file: Path, sample_prior: Sample) -> AnalysisResult:
        key = f"analysis:{coarse_file.resolve()}:{fine_file.resolve()}"
        previous = self.jobs.load().get(key)
        if previous:
            return AnalysisResult(**previous)
        return self._submit_analysis(coarse_file, fine_file, sample_prior, key)

    def resubmit_analysis(self, coarse_file: Path, fine_file: Path, sample_prior: Sample) -> AnalysisResult:
        """Submit a replacement analysis after Xtalyst irrecoverably lost a job."""
        key = f"analysis-resubmit:{coarse_file.resolve()}:{fine_file.resolve()}:{uuid.uuid4()}"
        return self._submit_analysis(coarse_file, fine_file, sample_prior, key)

    def _submit_analysis(self, coarse_file: Path, fine_file: Path, sample_prior: Sample, key: str) -> AnalysisResult:
        survey = self.jobs.load().get(f"survey:{coarse_file.resolve()}", {})
        raw_survey = survey.get("raw", {}) if isinstance(survey, dict) else {}
        candidate = raw_survey.get("candidate", {}) if isinstance(raw_survey, dict) else {}
        if not isinstance(candidate, dict):
            candidate = {}
        formula = str(candidate.get("formula") or "")
        crystal_system = str(candidate.get("crystal_system") or sample_prior.crystal_system or "")
        response = self.transport.request(
            "POST", "/api/jobs",
            payload={
                "pipeline_mode": "single", "from_coarse": "1", "stage1_mode": "hybrid" if formula else "cpicann",
                "wavelength": "1.5418", "formula": formula, "target_crystal_system": crystal_system,
                "author_lattice": "", "manual_mp_id": str(candidate.get("mp_id") or ""), "iter_max": "200",
                "elemental_prior": ",".join(sample_prior.elements),
            },
            files={"intensity_csv": fine_file}, idempotency_key=key,
        )
        payload = response.payload
        result = self._analysis_from_payload(str(payload["job_id"]), str(payload.get("status", "submitted")), payload)
        self.jobs.put(key, result.to_dict())
        return result

    def resume(self, job_id: str) -> JobResult:
        response = self.transport.request("GET", f"/api/jobs/{job_id}", idempotency_key=f"resume:{job_id}")
        return JobResult(job_id=job_id, status=str(response.payload.get("status", "unknown")), payload=response.payload)

    def wait(
        self,
        job_id: str,
        *,
        timeout: float = 900.0,
        poll_interval: float = 5.0,
        on_status: Callable[[JobResult], None] | None = None,
    ) -> AnalysisResult:
        deadline = time.monotonic() + timeout
        terminal = {"done", "completed", "complete", "success", "succeeded", "failed", "error", "cancelled"}
        last_status = "unknown"
        last_payload: dict[str, Any] = {}
        while True:
            try:
                job = self.resume(job_id)
            except TransientXtalystError as exc:
                if time.monotonic() >= deadline:
                    raise XtalystJobTimeout(job_id, last_status, last_payload) from exc
                time.sleep(poll_interval)
                continue
            last_status, last_payload = job.status, job.payload
            if on_status is not None:
                on_status(job)
            status = job.status.casefold()
            if status in terminal:
                try:
                    result_response = self.transport.request("GET", f"/api/jobs/{job_id}/result", idempotency_key=f"result:{job_id}")
                except TransientXtalystError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(poll_interval)
                    continue
                return self._analysis_from_payload(job_id, job.status, result_response.payload)
            if time.monotonic() >= deadline:
                raise XtalystJobTimeout(job_id, last_status, last_payload)
            time.sleep(poll_interval)

    @staticmethod
    def _analysis_from_payload(job_id: str, status: str, payload: dict[str, Any]) -> AnalysisResult:
        output = payload.get("pipeline_output") or payload
        return AnalysisResult(
            job_id=job_id,
            status=status,
            verdict=output.get("overall_verdict"),
            rwp=_number(output.get("rwp")),
            formula=output.get("formula"),
            space_group=output.get("space_group"),
            recommendation=output.get("recommendation"),
            raw=payload,
        )

    def _wait_coarse_survey(self, coarse_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + self.survey_timeout
        while True:
            response = self.transport.request("GET", f"/api/coarse_survey/{coarse_id}", idempotency_key=f"survey-status:{coarse_id}")
            payload = response.payload
            status = str(payload.get("status", "")).casefold()
            if status in {"ok", "complete", "completed", "done"}:
                return payload
            if status in {"failed", "error", "cancelled"}:
                raise RuntimeError(f"Xtalyst coarse survey failed: {coarse_id} ({status})")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Xtalyst coarse survey timed out: {coarse_id}")
            time.sleep(self.survey_poll_interval)

    @staticmethod
    def _advice_from_payload(payload: dict[str, Any], *, coarse_id: str = "") -> ScanAdvice:
        advisor = payload.get("scan_advisor") or payload.get("scan_advisor_report") or {}
        cli = str(advisor.get("cli") or advisor.get("parsed_cli_flags") or "")
        values: dict[str, Any] = {"scan_mode": "1D_scan", "start": 10.0, "stop": 90.0, "step": 0.02, "speed": 4.0}
        for name, cast in (("scan_mode", str), ("start", float), ("stop", float), ("step", float), ("speed", float)):
            match = re.search(rf"--{name}\s+(\S+)", cli)
            if match:
                values[name] = cast(match.group(1))
        recommended = advisor.get("recommended") or {}
        for name in ("start", "stop", "speed"):
            if recommended.get(name) is not None:
                values[name] = float(recommended[name])
        if recommended.get("step_advisory") is not None and "--step" not in cli:
            values["step"] = float(recommended["step_advisory"])
        return ScanAdvice(
            str(payload.get("coarse_id") or coarse_id),
            values["scan_mode"],
            values["start"],
            values["stop"],
            values["step"],
            values["speed"],
            raw=payload,
        )


def _number(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _survey_failure_message(payload: dict[str, Any], status: str) -> str:
    message = str(payload.get("message") or payload.get("detail") or payload.get("error") or "").strip()
    if message:
        return message
    keys = ", ".join(sorted(str(key) for key in payload)) or "none"
    return f"Xtalyst coarse survey returned status={status or 'missing'} with fields: {keys}"

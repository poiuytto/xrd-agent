from pathlib import Path

import pytest

from smartlab_xrd.domain.models import Sample
from smartlab_xrd.xtalyst.adapter import XtalystAdapter, XtalystJobTimeout
from smartlab_xrd.xtalyst.jobs import JobStore
from smartlab_xrd.xtalyst.models import TransportResponse
from smartlab_xrd.xtalyst.transport import HttpTransport, RetryPolicy, TransientXtalystError


class FakeTransport:
    def __init__(self):
        self.calls = []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path == "/api/coarse_survey":
            return TransportResponse(200, {"status": "ok", "coarse_id": "c1", "scan_advisor": {"cli": "--scan_mode 1D_scan --start 5 --stop 40 --step 0.02 --speed 10"}})
        if path == "/api/jobs/j1":
            return TransportResponse(200, {"job_id": "j1", "status": "done"})
        if path == "/api/jobs/j1/result":
            return TransportResponse(200, {"job_id": "j1", "status": "done", "pipeline_output": {"overall_verdict": "accepted", "rwp": 8}})
        return TransportResponse(200, {"job_id": "j1", "status": "completed", "overall_verdict": "accepted", "rwp": 8, "formula": "Al2O3", "space_group": "R-3c"})


def test_adapter_persists_survey_and_analysis_ids(tmp_path: Path):
    coarse, fine = tmp_path / "c.rasx", tmp_path / "f.rasx"
    coarse.write_text("coarse", encoding="utf-8")
    fine.write_text("fine", encoding="utf-8")
    transport = FakeTransport()
    adapter = XtalystAdapter(transport, JobStore(tmp_path / "jobs.json"))
    sample = Sample("A", "P", "S")
    advice = adapter.survey(coarse, sample)
    assert advice.coarse_id == "c1"
    assert adapter.survey(coarse, sample).coarse_id == "c1"
    result = adapter.analyze(coarse, fine, sample)
    assert result.job_id == "j1"
    assert len(transport.calls) == 2


def test_adapter_resubmits_a_failed_analysis_with_a_new_idempotency_key(tmp_path: Path):
    class ResubmitTransport:
        def __init__(self):
            self.calls = []

        def request(self, method, path, **kwargs):
            self.calls.append((method, path, kwargs))
            return TransportResponse(200, {"job_id": "replacement-job", "status": "submitted"})

    coarse, fine = tmp_path / "S01_coarse.rasx", tmp_path / "S01_fine.rasx"
    coarse.write_text("coarse", encoding="utf-8")
    fine.write_text("fine", encoding="utf-8")
    jobs = JobStore(tmp_path / "jobs.json")
    jobs.put(f"analysis:{coarse.resolve()}:{fine.resolve()}", {"job_id": "failed-job", "status": "failed"})
    transport = ResubmitTransport()
    adapter = XtalystAdapter(transport, jobs)

    result = adapter.resubmit_analysis(coarse, fine, Sample("A", "P", "S", ("Al", "O")))

    assert result.job_id == "replacement-job"
    assert transport.calls[0][2]["idempotency_key"].startswith("analysis-resubmit:")


def test_adapter_uses_api_job_status_endpoint(tmp_path: Path):
    transport = FakeTransport()
    adapter = XtalystAdapter(transport, JobStore(tmp_path / "jobs.json"))

    job = adapter.resume("j1")

    assert job.job_id == "j1"
    assert transport.calls[0][1] == "/api/jobs/j1"


def test_adapter_wait_accepts_xtalyst_done_status(tmp_path: Path):
    adapter = XtalystAdapter(FakeTransport(), JobStore(tmp_path / "jobs.json"))

    result = adapter.wait("j1", timeout=1, poll_interval=0)

    assert result.status == "done"
    assert result.verdict == "accepted"


def test_adapter_wait_retries_a_transient_gateway_error_until_the_job_completes(tmp_path: Path):
    class GatewayThenCompleteTransport:
        def __init__(self):
            self.calls = 0

        def request(self, method, path, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise TransientXtalystError("GET", path, "HTTP 502 Bad Gateway")
            if path == "/api/jobs/j1":
                return TransportResponse(200, {"job_id": "j1", "status": "completed"})
            assert path == "/api/jobs/j1/result"
            return TransportResponse(200, {"job_id": "j1", "status": "completed", "pipeline_output": {"overall_verdict": "accepted"}})

    adapter = XtalystAdapter(GatewayThenCompleteTransport(), JobStore(tmp_path / "jobs.json"))

    result = adapter.wait("j1", timeout=1, poll_interval=0)

    assert result.status == "completed"


def test_adapter_wait_retries_a_transient_gateway_error_fetching_the_result(tmp_path: Path):
    class CompleteThenGatewayTransport:
        def __init__(self):
            self.result_attempts = 0

        def request(self, method, path, **kwargs):
            if path == "/api/jobs/j1":
                return TransportResponse(200, {"job_id": "j1", "status": "completed"})
            self.result_attempts += 1
            if self.result_attempts == 1:
                raise TransientXtalystError("GET", path, "HTTP 502 Bad Gateway")
            return TransportResponse(200, {"job_id": "j1", "status": "completed", "pipeline_output": {"overall_verdict": "accepted"}})

    adapter = XtalystAdapter(CompleteThenGatewayTransport(), JobStore(tmp_path / "jobs.json"))

    result = adapter.wait("j1", timeout=1, poll_interval=0)

    assert result.verdict == "accepted"


def test_adapter_wait_timeout_keeps_the_last_observed_job_state(tmp_path: Path):
    class RunningTransport:
        def request(self, method, path, **kwargs):
            return TransportResponse(200, {"job_id": "j1", "status": "running", "stage": "stage3", "message": "refinement running"})

    adapter = XtalystAdapter(RunningTransport(), JobStore(tmp_path / "jobs.json"))

    with pytest.raises(XtalystJobTimeout) as error:
        adapter.wait("j1", timeout=0, poll_interval=0)

    assert error.value.job_id == "j1"
    assert error.value.last_status == "running"
    assert error.value.last_payload["stage"] == "stage3"


def test_adapter_reports_a_nonterminal_survey_without_coarse_id(tmp_path: Path):
    class MissingSurveyIdTransport:
        def request(self, method, path, **kwargs):
            assert (method, path) == ("POST", "/api/coarse_survey")
            return TransportResponse(200, {"status": "processing", "message": "upload validation pending"})

    coarse = tmp_path / "S01_coarse_001.rasx"
    coarse.write_text("scan", encoding="utf-8")
    adapter = XtalystAdapter(MissingSurveyIdTransport(), JobStore(tmp_path / "jobs.json"))

    with pytest.raises(RuntimeError, match="did not return coarse_id.*processing.*upload validation pending"):
        adapter.survey(coarse, Sample("A", "P", "S", ("Al", "O")))


def test_http_transport_uses_web_form_multipart_and_omits_empty_fields(tmp_path: Path):
    scan = tmp_path / "S01_coarse_001.rasx"
    scan.write_text("scan", encoding="utf-8")
    calls = []

    class Response:
        status_code = 200
        text = '{"status":"ok"}'

        def json(self):
            return {"status": "ok"}

    class Session:
        trust_env = True

        def post(self, url, *, data, files, headers, timeout):
            calls.append({"url": url, "data": data, "files": files, "headers": headers, "timeout": timeout})
            return Response()

    transport = HttpTransport("https://app.xtalyst.com", tmp_path / "traces", RetryPolicy(attempts=1), session=Session())
    response = transport.request(
        "POST", "/api/coarse_survey", payload={"elemental_prior": "Al,O", "target_crystal_system": ""},
        files={"intensity_csv": scan}, idempotency_key="survey:key",
    )

    assert response.payload == {"status": "ok"}
    assert calls[0]["url"] == "https://app.xtalyst.com/api/coarse_survey"
    assert calls[0]["data"] == {"elemental_prior": "Al,O"}
    assert calls[0]["files"]["intensity_csv"][0] == "S01_coarse_001.rasx"
    assert calls[0]["headers"]["Idempotency-Key"] == "survey:key"
    assert transport.session.trust_env is False


def test_http_transport_reports_the_http_status_without_retrying_forbidden(tmp_path: Path):
    class Response:
        status_code = 403
        reason = "Forbidden"
        text = "access denied"

        def json(self):
            raise ValueError("not json")

    class Session:
        trust_env = True
        calls = 0

        def post(self, *args, **kwargs):
            self.calls += 1
            return Response()

    session = Session()
    transport = HttpTransport("https://app.xtalyst.com", tmp_path / "traces", RetryPolicy(attempts=3), session=session)

    with pytest.raises(RuntimeError, match="HTTP 403 Forbidden.*access denied"):
        transport.request("POST", "/api/coarse_survey")
    assert session.calls == 1

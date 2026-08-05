from pathlib import Path

from smartlab_xrd.domain.models import Sample
from smartlab_xrd.xtalyst.adapter import XtalystAdapter
from smartlab_xrd.xtalyst.jobs import JobStore
from smartlab_xrd.xtalyst.models import TransportResponse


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

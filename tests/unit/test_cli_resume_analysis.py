from pathlib import Path
from types import SimpleNamespace

import pytest

from smartlab_xrd import cli
from smartlab_xrd.xtalyst.adapter import XtalystJobTimeout
from smartlab_xrd.xtalyst.models import TransportResponse


def test_native_resume_analysis_uses_existing_fine_file_without_uploading(tmp_path: Path, monkeypatch):
    fine = tmp_path / "S01_fine_001.rasx"
    fine.write_text("fine scan", encoding="utf-8")

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            self.calls = []

        def request(self, method, path, **kwargs):
            self.calls.append((method, path))
            if path == "/api/jobs/job-1":
                return TransportResponse(200, {"job_id": "job-1", "status": "completed"})
            assert path == "/api/jobs/job-1/result"
            return TransportResponse(200, {"job_id": "job-1", "status": "completed", "pipeline_output": {"overall_verdict": "accepted"}})

    monkeypatch.setattr(cli, "HttpTransport", FakeTransport)
    args = SimpleNamespace(
        artifact_dir=tmp_path / "artifacts",
        fine_file=fine,
        job_id="job-1",
        xtalyst_attempts=1,
        xtalyst_timeout=10.0,
        xtalyst_trust_env=False,
        job_timeout=1.0,
        poll_interval=0.0,
    )

    result = cli.native_resume_analysis(args)

    assert result["fine_file"] == str(fine.resolve())
    assert result["analysis"]["job_id"] == "job-1"
    assert result["analysis"]["verdict"] == "accepted"


def test_native_resubmit_analysis_requires_explicit_confirmation(tmp_path: Path):
    args = SimpleNamespace(confirm_resubmit=False)

    with pytest.raises(RuntimeError, match="--confirm-resubmit"):
        cli.native_resubmit_analysis(args)


def test_native_resume_analysis_returns_a_pending_status_at_timeout(tmp_path: Path, monkeypatch):
    fine = tmp_path / "S01_fine_001.rasx"
    fine.write_text("fine scan", encoding="utf-8")

    class FakeTransport:
        def __init__(self, *args, **kwargs):
            pass

    class TimeoutAdapter:
        def __init__(self, *args, **kwargs):
            pass

        def wait(self, *args, **kwargs):
            raise XtalystJobTimeout("job-1", "running", {"stage": "stage3"})

    monkeypatch.setattr(cli, "HttpTransport", FakeTransport)
    monkeypatch.setattr(cli, "XtalystAdapter", TimeoutAdapter)
    args = SimpleNamespace(
        artifact_dir=tmp_path / "artifacts",
        fine_file=fine,
        job_id="job-1",
        xtalyst_attempts=1,
        xtalyst_timeout=10.0,
        xtalyst_trust_env=False,
        job_timeout=1.0,
        poll_interval=0.0,
        progress="none",
    )

    result = cli.native_resume_analysis(args)

    assert result["analysis"]["status"] == "timeout_waiting"
    assert result["analysis"]["raw"]["last_status"] == "running"

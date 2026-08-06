from pathlib import Path

from smartlab_xrd.domain.models import Sample
from smartlab_xrd.local_xtalyst import LocalXtalystTransport
from smartlab_xrd.xtalyst.adapter import XtalystAdapter
from smartlab_xrd.xtalyst.jobs import JobStore


def test_local_xtalyst_preserves_production_adapter_contract(tmp_path: Path):
    coarse = tmp_path / "coarse.rasx"
    fine = tmp_path / "fine.rasx"
    coarse.write_text("coarse", encoding="utf-8")
    fine.write_text("fine", encoding="utf-8")
    transport = LocalXtalystTransport(trace_path=tmp_path / "xtalyst-calls.json")
    adapter = XtalystAdapter(transport, JobStore(tmp_path / "jobs.json"))
    sample = Sample("A", "P", "S", ("Al", "O"), "trigonal")

    advice = adapter.survey(coarse, sample)
    result = adapter.analyze(coarse, fine, sample)

    assert advice.start == 12.0
    assert advice.step == 0.05
    assert result.status == "completed"
    assert result.formula == "Al2O3"
    assert [call["path"] for call in transport.calls] == ["/api/coarse_survey", "/api/jobs"]

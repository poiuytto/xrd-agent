from __future__ import annotations

from ..domain.models import Sample, ScanParameters
from ..safety.kernel import SafetyKernel


class SmartLabWorkflow:
    """Business-neutral seam for configuring and running a validated scan."""

    def __init__(self, runtime, safety: SafetyKernel) -> None:
        self.runtime, self.safety = runtime, safety

    def approve_run(self, sample: Sample, params: ScanParameters, *, verified: bool, cycle: int) -> None:
        self.safety.approve_scan(sample, params, verified=verified, cycle=cycle)

    def run(self, sample: Sample, params: ScanParameters, *, verified: bool, cycle: int, action_id: str, frame_id: str):
        self.approve_run(sample, params, verified=verified, cycle=cycle)
        from ..domain.models import ActionCommand
        command = ActionCommand(sample.sample_no, action_id, frame_id, "click", permit="run_scan", payload={"verified": True, "authorized": True, "params": params.to_dict()})
        return self.runtime.dispatch(command)

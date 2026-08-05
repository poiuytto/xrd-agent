from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..artifacts.store import ArtifactStore
from ..domain.events import Event
from ..domain.models import AnalysisResult, Sample
from ..domain.states import PipelineState
from ..safety.kernel import SafetyKernel
from ..smartlab.goals import CyclePolicy
from .checkpoints import CheckpointStore
from .state_machine import StateMachine


@dataclass(frozen=True)
class CycleOutput:
    coarse_file: str
    fine_file: str
    analysis: AnalysisResult
    review: dict[str, Any]


class OrchestratorAgent:
    """Owns pipeline state and results; it never sees a screen coordinate."""

    def __init__(self, safety: SafetyKernel, artifacts: ArtifactStore, checkpoints: CheckpointStore, policy: CyclePolicy = CyclePolicy()) -> None:
        self.safety, self.artifacts, self.checkpoints, self.policy = safety, artifacts, checkpoints, policy

    def run_sample(self, run_id: str, sample: Sample, cycle_runner: Callable[[int, Sample, PipelineState], CycleOutput]) -> dict[str, Any]:
        self.safety.validate_sample(sample)
        machine = StateMachine()
        cycle = 1
        previous_rwp: float | None = None
        previous_recommendation: str | None = None
        self._record(run_id, "run_started", {"sample": sample.to_dict()})
        while True:
            self._checkpoint(run_id, machine, cycle)
            output = self._run_cycle_states(machine, run_id, cycle, sample, cycle_runner)
            review = output.review
            decision = review.get("decision")
            if decision == "complete" and self.policy.stop_on_accepted_analysis:
                machine.transition(PipelineState.COMPLETE)
                self._record(run_id, "run_completed", {"cycle": cycle, "analysis": output.analysis.to_dict()})
                return {"state": machine.state.value, "cycle": cycle, "history": [state.value for state in machine.history], "analysis": output.analysis.to_dict()}
            improved = previous_rwp is None or output.analysis.rwp is None or previous_rwp - output.analysis.rwp >= self.policy.min_rwp_improvement
            same_recommendation = previous_recommendation is not None and previous_recommendation == output.analysis.recommendation
            if decision == "manual_review" or (self.policy.stop_on_same_recommendation and same_recommendation) or (self.policy.require_improvement and not improved) or cycle >= self.policy.max_cycles:
                machine.transition(PipelineState.MANUAL_REVIEW)
                self._record(run_id, "manual_review_required", {"cycle": cycle, "reason": review.get("reason", "cycle policy")})
                return {"state": machine.state.value, "cycle": cycle, "history": [state.value for state in machine.history], "analysis": output.analysis.to_dict(), "reason": review.get("reason")}
            machine.transition(PipelineState.REPEAT_CYCLE)
            machine.transition(PipelineState.READY)
            previous_rwp = output.analysis.rwp
            previous_recommendation = output.analysis.recommendation
            cycle += 1
            self._record(run_id, "cycle_repeated", {"cycle": cycle})

    def _run_cycle_states(self, machine: StateMachine, run_id: str, cycle: int, sample: Sample, runner: Callable[[int, Sample, PipelineState], CycleOutput]) -> CycleOutput:
        phases = [PipelineState.CONFIGURE_COARSE, PipelineState.VERIFY_COARSE, PipelineState.RUN_COARSE, PipelineState.WAIT_COARSE_OUTPUT, PipelineState.XTALYST_SURVEY, PipelineState.REVIEW_FINE_PLAN, PipelineState.CONFIGURE_FINE, PipelineState.VERIFY_FINE, PipelineState.RUN_FINE, PipelineState.WAIT_FINE_OUTPUT, PipelineState.XTALYST_ANALYSIS, PipelineState.REVIEW_ANALYSIS]
        phase_runner = getattr(runner, "run_phase", None)
        phase_results: dict[PipelineState, Any] = {}
        for phase in phases:
            machine.transition(phase)
            self._record(run_id, "state_changed", {"cycle": cycle, "state": phase.value})
            self._checkpoint(run_id, machine, cycle)
            if phase_runner is not None:
                phase_results[phase] = phase_runner(phase, cycle, sample)
        finish_cycle = getattr(runner, "finish_cycle", None)
        if finish_cycle is not None:
            return finish_cycle(cycle, sample, phase_results)
        return runner(cycle, sample, machine.state)

    def _record(self, run_id: str, name: str, payload: dict[str, Any]) -> None:
        self.artifacts.append(Event(name, run_id, payload))

    def _checkpoint(self, run_id: str, machine: StateMachine, cycle: int) -> None:
        self.checkpoints.save(run_id, machine.state.value, {"cycle": cycle})

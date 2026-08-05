from pathlib import Path

from smartlab_xrd.artifacts.store import ArtifactStore
from smartlab_xrd.domain.models import AnalysisResult, Sample
from smartlab_xrd.domain.states import PipelineState
from smartlab_xrd.orchestrator.agent import CycleOutput, OrchestratorAgent
from smartlab_xrd.orchestrator.checkpoints import CheckpointStore
from smartlab_xrd.safety.kernel import SafetyKernel
from smartlab_xrd.smartlab.goals import CyclePolicy


def test_orchestrator_repeats_only_when_policy_allows(tmp_path: Path):
    agent = OrchestratorAgent(SafetyKernel(), ArtifactStore(tmp_path / "artifacts"), CheckpointStore(tmp_path / "checkpoints"), CyclePolicy(max_cycles=3))
    sample = Sample("A", "P", "S")
    results = [
        AnalysisResult("j1", "completed", "needs_refine", 20.0, recommendation="refine"),
        AnalysisResult("j2", "completed", "accepted", 17.0, recommendation="complete"),
    ]
    reviews = [{"decision": "repeat_cycle", "reason": "quality needs refinement"}, {"decision": "complete", "reason": "accepted"}]
    calls = []

    def runner(cycle, current, state):
        calls.append(cycle)
        return CycleOutput(f"c{cycle}", f"f{cycle}", results[cycle - 1], reviews[cycle - 1])

    outcome = agent.run_sample("run-1", sample, runner)
    assert outcome["state"] == PipelineState.COMPLETE.value
    assert outcome["cycle"] == 2
    assert calls == [1, 2]
    assert PipelineState.REPEAT_CYCLE.value in outcome["history"]
    assert (tmp_path / "artifacts" / "events.jsonl").exists()


def test_orchestrator_stops_at_max_cycles(tmp_path: Path):
    agent = OrchestratorAgent(SafetyKernel(), ArtifactStore(tmp_path / "artifacts"), CheckpointStore(tmp_path / "checkpoints"), CyclePolicy(max_cycles=1))
    output = agent.run_sample("run-1", Sample("A", "P", "S"), lambda cycle, sample, state: CycleOutput("c", "f", AnalysisResult("j", "completed", "needs_refine", 20.0, recommendation="refine"), {"decision": "repeat_cycle"}))
    assert output["state"] == PipelineState.MANUAL_REVIEW.value

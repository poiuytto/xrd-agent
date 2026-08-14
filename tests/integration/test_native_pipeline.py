from pathlib import Path

from smartlab_xrd.artifacts.store import ArtifactStore
from smartlab_xrd.domain.models import ActionReceipt, AnalysisResult, Sample, ScanAdvice, ScanParameters
from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.orchestrator.agent import OrchestratorAgent
from smartlab_xrd.orchestrator.checkpoints import CheckpointStore
from smartlab_xrd.safety.kernel import SafetyKernel
from smartlab_xrd.smartlab.native_pipeline import NativePipelineRunner
from smartlab_xrd.smartlab.scan_monitor import ScanMonitor
from smartlab_xrd.smartlab.workflow import SmartLabWorkflow


class FakeUiLoop:
    def __init__(self):
        self.goals = []
        self.plan_effects = []
        self.forbidden_targets = []

    def run(self, *, run_id, goal, max_steps, forbidden_targets=()):
        self.goals.append((run_id, goal))
        self.forbidden_targets.append(forbidden_targets)
        return type("Result", (), {"status": "complete", "steps": 1})()

    def plan_action(self, goal, *, semantic_target=None, expected_effect=None):
        from smartlab_xrd.domain.models import Observation
        self.goals.append(("plan", goal))
        self.plan_effects.append(expected_effect)
        return Observation("frame-run", "frame.png", (0, 0, 100, 100), 1, (0, 0, 100, 100), 96, True, 0.0), {
            "action": "click", "target": "Run", "point": {"space": "frame_norm", "x": 0.5, "y": 0.5},
            "expected_effect": expected_effect or "scan starts", "confidence": 0.99,
        }

    def execute_plan(self, *, run_id, before, plan, permit, payload_extra):
        return ActionReceipt(run_id, "ok", before.frame_id, "frame-after", (50, 50), evidence={"permit": permit, "payload": payload_extra}), {"satisfied": True, "reason": "scan started"}


class FakeMonitor:
    def __init__(self):
        self.calls = []

    def wait_for_output(self, expected: Path, timeout: float, *, run_id=None, phase=None):
        self.calls.append((expected, timeout, run_id, phase))
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_text("rasx", encoding="utf-8")
        return expected


class FakeXtalyst:
    def survey(self, coarse_file, sample):
        return ScanAdvice("coarse-1", "1D_scan", 10.0, 30.0, 0.02, 10.0)

    def analyze(self, coarse_file, fine_file, sample):
        return AnalysisResult("job-1", "completed", "accepted", 8.0, "Al2O3", "R-3c", "complete")


class FakeAnalysisReview:
    def review(self, result):
        return {"decision": "complete", "confidence": 0.99, "reason": "accepted"}


class FakeMeasurementTable:
    def __init__(self):
        self.written = []
        self.verified = []
        self.visible_checks = 0

    def locate_visible_fields(self):
        self.visible_checks += 1
        return None, {}

    def write_parameters(self, *, run_id, params):
        self.written.append((run_id, params))
        return {"status": "configured", "source": {"start": "uia"}}

    def verify_parameters(self, params):
        self.verified.append(params)
        return {"verified": True, "source": "rapidocr", "values": params.to_dict(), "missing": []}


class FakeOutputFile:
    def __init__(self):
        self.files = []

    def write(self, *, run_id, output_file):
        self.files.append((run_id, output_file))
        return {"verified": True, "output_file": str(output_file)}


class FakeRuntime:
    def observe(self):
        from smartlab_xrd.domain.models import Observation
        return Observation("frame-dialog", "frame.png", (0, 0, 100, 100), 1, (0, 0, 100, 100), 96, True, 0.0)


class FakeDialogActions:
    def __init__(self):
        self.calls = []

    def plan_click(self, observation, *, dialog_name, labels, expected_effect):
        self.calls.append((observation, dialog_name, labels, expected_effect))
        return {
            "action": "click",
            "target": "Run",
            "point": {"space": "frame_norm", "x": 0.5, "y": 0.9},
            "expected_effect": expected_effect,
            "confidence": 0.99,
            "locator_source": "uia",
            "dialog_layout": {"dialog": dialog_name},
        }


def test_native_pipeline_runs_each_state_and_completes(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    safety = SafetyKernel()
    monitor = FakeMonitor()
    runner = NativePipelineRunner(
        run_id="run-1",
        runtime=None,
        ui_loop=FakeUiLoop(),
        smartlab=SmartLabWorkflow(None, safety),
        scan_monitor=monitor,
        xtalyst=FakeXtalyst(),
        analysis_reviewer=FakeAnalysisReview(),
        safety=safety,
        artifacts=artifacts,
        output_root=tmp_path / "outputs",
        coarse_parameters=ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0),
    )
    outcome = OrchestratorAgent(safety, artifacts, CheckpointStore(tmp_path / "checkpoints")).run_sample("run-1", Sample("A", "P", "S"), runner)
    assert outcome["state"] == "COMPLETE"
    assert (tmp_path / "outputs" / "S" / "cycle_01" / "S_coarse.rasx").exists()
    assert (tmp_path / "outputs" / "S" / "cycle_01" / "S_fine.rasx").exists()
    assert len(list((tmp_path / "artifacts" / "pipeline").glob("*.json"))) >= 12
    assert [(run_id, phase) for _, _, run_id, phase in monitor.calls] == [
        ("run-1:cycle_01", "coarse"),
        ("run-1:cycle_01", "fine"),
    ]


def test_native_pipeline_uses_measurement_table_without_qwen_for_parameter_writes_and_readback(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    safety = SafetyKernel()
    table = FakeMeasurementTable()
    output_file = FakeOutputFile()
    ui_loop = FakeUiLoop()
    runner = NativePipelineRunner(
        run_id="run-1",
        runtime=None,
        ui_loop=ui_loop,
        smartlab=SmartLabWorkflow(None, safety),
        scan_monitor=FakeMonitor(),
        xtalyst=FakeXtalyst(),
        analysis_reviewer=FakeAnalysisReview(),
        safety=safety,
        artifacts=artifacts,
        output_root=tmp_path / "outputs",
        coarse_parameters=ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0),
        measurement_table=table,
        output_file_controller=output_file,
    )

    outcome = OrchestratorAgent(safety, artifacts, CheckpointStore(tmp_path / "checkpoints")).run_sample("run-1", Sample("A", "P", "S"), runner)

    assert outcome["state"] == "COMPLETE"
    assert len(table.written) == 2
    assert len(table.verified) == 2
    assert table.visible_checks == 2
    assert [path.name for _, path in output_file.files] == ["S_coarse.rasx", "S_fine.rasx"]
    assert all("visible fields must show" not in goal for _, goal in ui_loop.goals if _ != "plan")
    assert any("Hardware Control" in effect for effect in ui_loop.plan_effects)


def test_native_pipeline_retries_setup_when_the_measurement_row_is_not_visible(tmp_path: Path):
    class TableVisibleOnSecondAttempt(FakeMeasurementTable):
        def locate_visible_fields(self):
            self.visible_checks += 1
            if self.visible_checks == 1:
                raise SafetyViolation("SmartLab measurement field 'start' is unavailable")
            return None, {}

    table = TableVisibleOnSecondAttempt()
    ui_loop = FakeUiLoop()
    safety = SafetyKernel()
    runner = NativePipelineRunner(
        run_id="run-1",
        runtime=None,
        ui_loop=ui_loop,
        smartlab=SmartLabWorkflow(None, safety),
        scan_monitor=FakeMonitor(),
        xtalyst=FakeXtalyst(),
        analysis_reviewer=FakeAnalysisReview(),
        safety=safety,
        artifacts=ArtifactStore(tmp_path / "artifacts"),
        output_root=tmp_path / "outputs",
        coarse_parameters=ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0),
        measurement_table=table,
    )

    result = runner._configure(1, "coarse", ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0))

    assert result["status"] == "complete"
    assert table.visible_checks == 2
    assert len(ui_loop.goals) == 2
    assert all("Do not click OK, Cancel, Apply, Run, Stop, or Close" in goal for _, goal in ui_loop.goals)
    assert all(targets == ("ok", "cancel", "apply", "run", "stop", "close") for targets in ui_loop.forbidden_targets)


def test_native_pipeline_uses_scoped_dialog_actions_for_run(tmp_path: Path):
    safety = SafetyKernel()
    dialog_actions = FakeDialogActions()
    ui_loop = FakeUiLoop()
    params = ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0)
    runner = NativePipelineRunner(
        run_id="run-1",
        runtime=FakeRuntime(),
        ui_loop=ui_loop,
        smartlab=SmartLabWorkflow(None, safety),
        scan_monitor=FakeMonitor(),
        xtalyst=FakeXtalyst(),
        analysis_reviewer=FakeAnalysisReview(),
        safety=safety,
        artifacts=ArtifactStore(tmp_path / "artifacts"),
        output_root=tmp_path / "outputs",
        coarse_parameters=params,
        dialog_actions=dialog_actions,
    )
    runner._cycle_data["coarse_verified"] = True

    result = runner._run_scan(1, Sample("A", "P", "S"), "coarse", params)

    assert result["verification"]["satisfied"] is True
    assert len(dialog_actions.calls) == 1
    assert dialog_actions.calls[0][1:3] == ("General Measurement", ("Run",))
    assert ui_loop.goals == []


def test_native_pipeline_accepts_xtalyst_fine_advice_without_llm_review(tmp_path: Path):
    safety = SafetyKernel()
    advice = ScanAdvice("coarse-1", "1D_scan", 24.0, 70.0, 0.01, 10.0)
    runner = NativePipelineRunner(
        run_id="run-1",
        runtime=None,
        ui_loop=FakeUiLoop(),
        smartlab=SmartLabWorkflow(None, safety),
        scan_monitor=FakeMonitor(),
        xtalyst=FakeXtalyst(),
        analysis_reviewer=FakeAnalysisReview(),
        safety=safety,
        artifacts=ArtifactStore(tmp_path / "artifacts"),
        output_root=tmp_path / "outputs",
        coarse_parameters=ScanParameters("1D_scan", 5.0, 40.0, 0.02, 10.0),
    )
    runner._cycle_data["advice"] = advice

    decision = runner._review_fine_plan(1, Sample("A", "P", "S", ("Si",)))

    assert decision == {
        "approved": True,
        "source": "xtalyst_scan_advisor",
        "reason": "Xtalyst fine-scan parameters accepted by policy",
        "advice": advice.to_dict(),
    }

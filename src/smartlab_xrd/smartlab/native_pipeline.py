from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ..artifacts.store import ArtifactStore
from ..domain.errors import SafetyViolation
from ..domain.events import Event
from ..domain.models import AnalysisResult, Sample, ScanAdvice, ScanParameters
from ..domain.states import PipelineState
from ..orchestrator.agent import CycleOutput
from ..safety.kernel import SafetyKernel
from .workflow import SmartLabWorkflow


class NativePipelineRunner:
    """Phased real-instrument runner for coarse -> Xtalyst -> fine -> analysis."""

    def __init__(
        self,
        *,
        run_id: str,
        runtime,
        ui_loop,
        smartlab: SmartLabWorkflow,
        scan_monitor,
        xtalyst,
        analysis_reviewer,
        safety: SafetyKernel,
        artifacts: ArtifactStore,
        output_root: Path,
        coarse_parameters: ScanParameters,
        scan_timeout: float = 3600.0,
        xtalyst_timeout: float = 900.0,
        xtalyst_poll_interval: float = 5.0,
        ui_max_steps: int = 30,
        configuration_readback=None,
        measurement_table=None,
        output_file_controller=None,
        dialog_actions=None,
    ) -> None:
        self.run_id = run_id
        self.runtime = runtime
        self.ui_loop = ui_loop
        self.smartlab = smartlab
        self.scan_monitor = scan_monitor
        self.xtalyst = xtalyst
        self.analysis_reviewer = analysis_reviewer
        self.safety = safety
        self.artifacts = artifacts
        self.output_root = output_root
        self.coarse_parameters = coarse_parameters
        self.scan_timeout = scan_timeout
        self.xtalyst_timeout = xtalyst_timeout
        self.xtalyst_poll_interval = xtalyst_poll_interval
        self.ui_max_steps = ui_max_steps
        self.configuration_readback = configuration_readback
        self.measurement_table = measurement_table
        self.output_file_controller = output_file_controller
        self.dialog_actions = dialog_actions
        self._cycle_number: int | None = None
        self._cycle_data: dict[str, Any] = {}

    def run_phase(self, phase: PipelineState, cycle: int, sample: Sample) -> Any:
        if self._cycle_number != cycle:
            self._cycle_number = cycle
            self._cycle_data = {}
            self.safety.validate_sample(sample)
            cycle_dir = self.output_root / sample.sample_no / f"cycle_{cycle:02d}"
            cycle_dir.mkdir(parents=True, exist_ok=True)
            self._cycle_data["cycle_dir"] = cycle_dir

        handlers = {
            PipelineState.CONFIGURE_COARSE: self._configure_coarse,
            PipelineState.VERIFY_COARSE: self._verify_coarse,
            PipelineState.RUN_COARSE: self._run_coarse,
            PipelineState.WAIT_COARSE_OUTPUT: self._wait_coarse,
            PipelineState.XTALYST_SURVEY: self._survey,
            PipelineState.REVIEW_FINE_PLAN: self._review_fine_plan,
            PipelineState.CONFIGURE_FINE: self._configure_fine,
            PipelineState.VERIFY_FINE: self._verify_fine,
            PipelineState.RUN_FINE: self._run_fine,
            PipelineState.WAIT_FINE_OUTPUT: self._wait_fine,
            PipelineState.XTALYST_ANALYSIS: self._analyze,
            PipelineState.REVIEW_ANALYSIS: self._review_analysis,
        }
        try:
            result = handlers[phase](cycle, sample)
            self._record(phase.value, {"cycle": cycle, "result": _jsonable(result)})
            return result
        except Exception as exc:
            self._record("phase_failed", {"cycle": cycle, "phase": phase.value, "error": str(exc)})
            raise

    def finish_cycle(self, cycle: int, sample: Sample, phase_results: dict[PipelineState, Any]) -> CycleOutput:
        analysis = self._cycle_data.get("analysis")
        review = self._cycle_data.get("analysis_review")
        coarse_file = self._cycle_data.get("coarse_file")
        fine_file = self._cycle_data.get("fine_file")
        if not isinstance(analysis, AnalysisResult) or not isinstance(review, dict) or not coarse_file or not fine_file:
            raise SafetyViolation("native pipeline cycle did not produce complete artifacts")
        return CycleOutput(str(coarse_file), str(fine_file), analysis, review)

    def _configure_coarse(self, cycle: int, sample: Sample):
        path = self._cycle_data["cycle_dir"] / f"{sample.sample_no}_coarse.rasx"
        params = replace(self.coarse_parameters, output_file=path)
        self.safety.validate_parameters(params)
        self._cycle_data["coarse_params"] = params
        return self._configure(cycle, "coarse", params)

    def _verify_coarse(self, cycle: int, sample: Sample):
        return self._verify(cycle, "coarse", self._cycle_data["coarse_params"])

    def _run_coarse(self, cycle: int, sample: Sample):
        return self._run_scan(cycle, sample, "coarse", self._cycle_data["coarse_params"])

    def _wait_coarse(self, cycle: int, sample: Sample):
        found = self.scan_monitor.wait_for_output(
            self._cycle_data["coarse_params"].output_file,
            timeout=self.scan_timeout,
            run_id=f"{self.run_id}:cycle_{cycle:02d}",
            phase="coarse",
        )
        self._cycle_data["coarse_file"] = found
        return str(found)

    def _survey(self, cycle: int, sample: Sample):
        advice = self.xtalyst.survey(Path(self._cycle_data["coarse_file"]), sample)
        if not isinstance(advice, ScanAdvice):
            raise SafetyViolation("Xtalyst survey returned an invalid ScanAdvice")
        fine_path = self._cycle_data["cycle_dir"] / f"{sample.sample_no}_fine.rasx"
        fine_params = advice.parameters(fine_path)
        self.safety.validate_parameters(fine_params)
        self._cycle_data["advice"] = advice
        self._cycle_data["fine_params"] = fine_params
        return advice.to_dict()

    def _review_fine_plan(self, cycle: int, sample: Sample):
        advice = self._cycle_data["advice"]
        decision = {
            "approved": True,
            "source": "xtalyst_scan_advisor",
            "reason": "Xtalyst fine-scan parameters accepted by policy",
            "advice": advice.to_dict(),
        }
        self._cycle_data["fine_plan_review"] = decision
        return decision

    def _configure_fine(self, cycle: int, sample: Sample):
        return self._configure(cycle, "fine", self._cycle_data["fine_params"])

    def _verify_fine(self, cycle: int, sample: Sample):
        return self._verify(cycle, "fine", self._cycle_data["fine_params"])

    def _run_fine(self, cycle: int, sample: Sample):
        return self._run_scan(cycle, sample, "fine", self._cycle_data["fine_params"])

    def _wait_fine(self, cycle: int, sample: Sample):
        found = self.scan_monitor.wait_for_output(
            self._cycle_data["fine_params"].output_file,
            timeout=self.scan_timeout,
            run_id=f"{self.run_id}:cycle_{cycle:02d}",
            phase="fine",
        )
        self._cycle_data["fine_file"] = found
        return str(found)

    def _analyze(self, cycle: int, sample: Sample):
        result = self.xtalyst.analyze(Path(self._cycle_data["coarse_file"]), Path(self._cycle_data["fine_file"]), sample)
        if result.status.casefold() not in {"completed", "complete", "failed", "error", "cancelled"}:
            result = self.xtalyst.wait(result.job_id, timeout=self.xtalyst_timeout, poll_interval=self.xtalyst_poll_interval)
        if result.status.casefold() in {"failed", "error", "cancelled"}:
            raise RuntimeError(f"Xtalyst analysis failed: {result.job_id} ({result.status})")
        self._cycle_data["analysis"] = result
        return result.to_dict()

    def _review_analysis(self, cycle: int, sample: Sample):
        decision = self.analysis_reviewer.review(self._cycle_data["analysis"].to_dict())
        self._cycle_data["analysis_review"] = decision
        return decision

    def _configure(self, cycle: int, phase: str, params: ScanParameters):
        if self.measurement_table is not None:
            setup = None
            setup_steps = 0
            for attempt in range(1, 3):
                setup = self.ui_loop.run(
                    run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:setup:{attempt}",
                    goal=(
                        "Prepare SmartLab General Measurement for a scan. If it is not open, open it. "
                        "Ensure Manual exchange slit and Detector conditions are enabled, Save measured data is enabled, "
                        "and the scan mode is 1D(scan). Do not edit Start, Stop, Step, or Speed; "
                        "those values are written by the deterministic UIA/OCR measurement-table controller. "
                        "Success requires that the General Measurement dialog remains open and its first measurement row "
                        "with Start, Stop, Step, and Speed is visibly available. "
                        "Do not click OK, Cancel, Apply, Run, Stop, or Close."
                    ),
                    max_steps=self.ui_max_steps,
                    forbidden_targets=("ok", "cancel", "apply", "run", "stop", "close"),
                )
                setup_steps += setup.steps
                if setup.status != "complete":
                    raise SafetyViolation(f"{phase} scan setup did not complete")
                try:
                    self.measurement_table.locate_visible_fields()
                    break
                except SafetyViolation:
                    if attempt == 2:
                        raise SafetyViolation(
                            f"{phase} scan setup completed without a visible General Measurement row after {attempt} attempts"
                        )
            if setup is None:
                raise SafetyViolation(f"{phase} scan setup did not run")
            table = self.measurement_table.write_parameters(
                run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:measurement_table",
                params=params,
            )
            output = None
            if self.output_file_controller is not None:
                if params.output_file is None:
                    raise SafetyViolation(f"{phase} scan has no runner-managed output file")
                output = self.output_file_controller.write(
                    run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:output_file",
                    output_file=params.output_file,
                )
                if not output.get("verified", False):
                    raise SafetyViolation(f"{phase} SmartLab output-file readback failed")
                self._cycle_data[f"{phase}_output_verified"] = True
            return {
                "status": "complete",
                "setup_steps": setup_steps,
                "parameters": params.to_dict(),
                "measurement_table": table,
                "output_file": output,
            }
        result = self.ui_loop.run(
            run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:configure",
            goal=(
                f"Configure the SmartLab {phase} scan. If General Measurement is not open, open it first. "
                "Ensure Manual exchange slit and Detector conditions are enabled, Save measured data is enabled, "
                "and the scan mode is 1D(scan). The visible fields must show "
                f"1D_scan, Start={params.start}, Stop={params.stop}, Step={params.step}, "
                f"Speed={params.speed}. Apply the configuration only after all values are correct. "
                "The output path is managed by the runner and must not be changed."
            ),
            max_steps=self.ui_max_steps,
        )
        if result.status != "complete":
            raise SafetyViolation(f"{phase} scan configuration did not complete")
        return {"status": result.status, "steps": result.steps, "parameters": params.to_dict()}

    def _verify(self, cycle: int, phase: str, params: ScanParameters):
        if self.measurement_table is not None:
            readback = self.measurement_table.verify_parameters(params)
            if not readback.get("verified", False):
                raise SafetyViolation(f"{phase} deterministic parameter readback failed: {readback.get('missing', [])}")
            self._cycle_data[f"{phase}_readback"] = readback
            self._cycle_data[f"{phase}_verified"] = True
            return {"status": "complete", "steps": 0, "verified": True, "readback": readback}
        result = self.ui_loop.run(
            run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:verify",
            goal=(
                f"Read-only verify the current SmartLab {phase} scan configuration. Confirm "
                f"1D_scan, Start={params.start}, Stop={params.stop}, Step={params.step}, "
                f"Speed={params.speed}, and that the runner-managed output path is unchanged. "
                "Do not click Run."
            ),
            max_steps=self.ui_max_steps,
        )
        if result.status != "complete":
            raise SafetyViolation(f"{phase} scan configuration verification did not complete")
        if self.configuration_readback is not None:
            readback = self.configuration_readback.verify(self.runtime.observe(), params)
            if not readback.get("verified", False):
                raise SafetyViolation(f"{phase} deterministic parameter readback failed: {readback.get('missing', [])}")
            self._cycle_data[f"{phase}_readback"] = readback
        self._cycle_data[f"{phase}_verified"] = True
        return {"status": result.status, "steps": result.steps, "verified": True, "readback": self._cycle_data.get(f"{phase}_readback")}

    def _run_scan(self, cycle: int, sample: Sample, phase: str, params: ScanParameters):
        if self._cycle_data.get(f"{phase}_verified") is not True:
            raise SafetyViolation(f"{phase} scan cannot run before visual verification")
        if self.output_file_controller is not None and self._cycle_data.get(f"{phase}_output_verified") is not True:
            raise SafetyViolation(f"{phase} scan cannot run before SmartLab output-file verification")
        if self.dialog_actions is not None:
            return self._run_scoped_dialog_scan(cycle, sample, phase, params)
        run_goal = (
            f"Locate only the Run button corresponding to the current SmartLab {phase} scan configuration. "
            "Do not click any other control. Return exactly one click action."
        )
        run_started_effect = (
            "The SmartLab Hardware Control dialog is visible and presents an enabled Stop control, "
            "or the General Measurement dialog visibly changes from Run to Stop, confirming the current scan started."
        )
        before, plan = self.ui_loop.plan_action(
            run_goal,
            semantic_target=("Run", "运行"),
            expected_effect=run_started_effect,
        )
        target = str(plan.get("target", "")).casefold()
        if plan.get("action") != "click" or "point" not in plan or not ("run" in target or "运行" in target):
            raise SafetyViolation("Qwen did not provide a single Run click plan")
        self.smartlab.approve_run(sample, params, verified=True, cycle=cycle)
        receipt, verification = self.ui_loop.execute_plan(
            run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:run",
            before=before,
            plan=plan,
            permit="run_scan",
            payload_extra={"authorized": True, "verified": True, "params": params.to_dict()},
        )
        return {"receipt": receipt.to_dict(), "verification": verification}

    def _run_scoped_dialog_scan(self, cycle: int, sample: Sample, phase: str, params: ScanParameters):
        effect = (
            "The SmartLab Hardware Control dialog is visible and presents an enabled Stop control, "
            "or the General Measurement dialog visibly changes from Run to Stop, confirming the current scan started."
        )
        before = self.runtime.observe()
        plan = self.dialog_actions.plan_click(
            before,
            dialog_name="General Measurement",
            labels=("Run",),
            expected_effect=effect,
        )
        self.smartlab.approve_run(sample, params, verified=True, cycle=cycle)
        receipt, verification = self.ui_loop.execute_plan(
            run_id=f"{self.run_id}:cycle_{cycle:02d}:{phase}:run",
            before=before,
            plan=plan,
            permit="run_scan",
            payload_extra={"authorized": True, "verified": True, "params": params.to_dict()},
        )
        return {"receipt": receipt.to_dict(), "verification": verification}

    def _record(self, name: str, payload: dict[str, Any]) -> None:
        self.artifacts.append(Event(f"native_pipeline_{name}", self.run_id, payload))
        pipeline_dir = self.artifacts.root / "pipeline"
        index = len(list(pipeline_dir.glob("*.json")))
        self.artifacts.write_json(f"pipeline/{name}_{index:06d}.json", payload)


def _jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key.value if isinstance(key, PipelineState) else str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value

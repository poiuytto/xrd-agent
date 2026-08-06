from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .agents.action_loop import UIActionLoop
from .agents.analysis_review import AnalysisReviewAgent
from .agents.scan_plan_review import ScanPlanReviewAgent
from .agents.ui_locator import SmartLabLocator, SmartLabReadback
from .agents.ui_planner import UIPlannerAgent
from .agents.ui_verifier import UIVerifierAgent
from .agents.vision_state import VisionStateAgent
from .artifacts.store import ArtifactStore
from .domain.events import Event
from .domain.models import Sample, ScanParameters
from .local_xtalyst import LocalXtalystTransport
from .observability import ProgressReporter
from .orchestrator.agent import OrchestratorAgent
from .orchestrator.checkpoints import CheckpointStore
from .qwen.client import QwenClient, RecordingQwenClient
from .runtime.host import build_windows_runtime
from .runtime.ocr import RapidOCREngine
from .runtime.uia import UIAutomationProbe
from .safety.kernel import SafetyKernel
from .smartlab.goals import CyclePolicy
from .smartlab.native_pipeline import NativePipelineRunner
from .smartlab.scan_monitor import ScanMonitor
from .smartlab.workflow import SmartLabWorkflow
from .xtalyst.adapter import XtalystAdapter
from .xtalyst.jobs import JobStore


def run_local_smartlab(
    root: Path,
    *,
    endpoint: str,
    model: str,
    run_id: str = "local-smartlab-run",
    target_window: str = "SmartLab Studio II - Local Simulator",
    appointment_no: str = "A01",
    project_no: str = "P01",
    sample_no: str = "S01",
    elements: tuple[str, ...] = ("Al", "O"),
    timeout: float = 180.0,
    qwen_timeout: float = 300.0,
    ui_max_steps: int = 20,
    progress_mode: str = "text",
) -> dict[str, Any]:
    """Run the production state machine against a local SmartLab UI simulator.

    The desktop, Qwen and Xtalyst seams are real; only the instrument motion and
    remote Xtalyst HTTP server are replaced by deterministic local behavior.
    """
    root.mkdir(parents=True, exist_ok=True)
    progress = ProgressReporter(progress_mode)
    output_root = root / "outputs"
    cycle_root = output_root / sample_no / "cycle_01"
    coarse_output = cycle_root / f"{sample_no}_coarse.rasx"
    fine_output = cycle_root / f"{sample_no}_fine.rasx"
    state_path = root / "simulator" / "state.json"
    process = subprocess.Popen([
        sys.executable,
        "-m",
        "smartlab_xrd.local_smartlab",
        "--sample-no",
        sample_no,
        "--coarse-output",
        str(coarse_output),
        "--fine-output",
        str(fine_output),
        "--state-path",
        str(state_path),
    ])
    try:
        runtime = build_windows_runtime(root, title_contains=target_window)
        _wait_for_window(runtime, target_window, timeout)
        qwen = RecordingQwenClient(QwenClient(endpoint, model=model, timeout=qwen_timeout, on_complete=progress.qwen, on_start=progress.qwen_start, on_retry=progress.qwen_retry, on_error=progress.qwen_error), root / "qwen" / "calls.json")
        uia = UIAutomationProbe()
        ocr = RapidOCREngine()
        locator = SmartLabLocator(uia, ocr, target_window=target_window)
        ui_loop = UIActionLoop(
            runtime,
            VisionStateAgent(qwen),
            UIPlannerAgent(qwen),
            UIVerifierAgent(qwen),
            locator=locator,
            on_action=progress.action,
        )
        safety = SafetyKernel(max_cycles=1)
        artifacts = ArtifactStore(root, event_sink=progress.emit)
        xtalyst_transport = LocalXtalystTransport(trace_path=root / "xtalyst" / "calls.json")
        xtalyst = XtalystAdapter(xtalyst_transport, JobStore(root / "xtalyst" / "jobs.json"))
        runner = NativePipelineRunner(
            run_id=run_id,
            runtime=runtime,
            ui_loop=ui_loop,
            smartlab=SmartLabWorkflow(runtime, safety),
            scan_monitor=ScanMonitor(),
            xtalyst=xtalyst,
            plan_reviewer=ScanPlanReviewAgent(qwen),
            analysis_reviewer=AnalysisReviewAgent(qwen),
            safety=safety,
            artifacts=artifacts,
            output_root=output_root,
            coarse_parameters=ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0),
            scan_timeout=timeout,
            xtalyst_timeout=timeout,
            xtalyst_poll_interval=0.2,
            ui_max_steps=ui_max_steps,
            configuration_readback=SmartLabReadback(uia, ocr, target_window=target_window, state_path=state_path),
        )
        sample = Sample(appointment_no, project_no, sample_no, elements, "trigonal")
        orchestrator = OrchestratorAgent(safety, artifacts, CheckpointStore(root / "checkpoints"), CyclePolicy(max_cycles=1))
        outcome = orchestrator.run_sample(run_id, sample, runner)
        result = {
            "status": "complete" if outcome.get("state") == "COMPLETE" else "incomplete",
            "mode": "local_smartlab_qwen",
            "target_window": target_window,
            "endpoint": endpoint,
            "model": model,
            "outcome": outcome,
            "qwen_trace": str(root / "qwen" / "calls.json"),
            "xtalyst_trace": str(root / "xtalyst" / "calls.json"),
        }
        artifacts.write_json("local_smartlab/result.json", result)
        artifacts.append(Event("local_smartlab_completed", run_id, result))
        return result
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


def _wait_for_window(runtime, target: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            runtime.windows.locate(target)
            return
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"local SmartLab simulator window not found: {target}")
            time.sleep(0.2)

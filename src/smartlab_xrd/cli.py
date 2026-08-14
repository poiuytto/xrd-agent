from __future__ import annotations

import argparse
import json
from pathlib import Path

from .artifacts.store import ArtifactStore
from .benchmark import DEFAULT_SAFE_TARGETS, native_ui_benchmark
from .agents.analysis_review import AnalysisReviewAgent
from .domain.events import Event
from .agents.action_loop import UIActionLoop
from .agents.dialog_actions import DialogActionAgent, DialogLayoutAgent
from .agents.ui_locator import SmartLabLocator, SmartLabReadback
from .agents.ui_planner import UIPlannerAgent
from .agents.ui_verifier import UIVerifierAgent
from .agents.vision_state import VisionStateAgent
from .domain.models import AnalysisResult, Sample, ScanParameters
from .orchestrator.agent import CycleOutput, OrchestratorAgent
from .orchestrator.checkpoints import CheckpointStore
from .runtime.capture import CaptureProvider
from .runtime.executor import DryRunBackend, RuntimeV2
from .runtime.host import build_windows_runtime
from .runtime.leases import InstrumentProcessLease
from .runtime.ocr import RapidOCREngine
from .runtime.uia import UIAutomationProbe
from .qwen.client import DEFAULT_QWEN_ENDPOINT, DEFAULT_QWEN_MODEL, QwenClient, RecordingQwenClient
from .runtime.windows import StaticWindowProvider, WindowSnapshot
from .runtime.windows import Win32WindowTransformController
from .local_closed_loop import run_local_closed_loop
from .local_smartlab_run import run_local_smartlab
from .observability import ProgressReporter
from .safety.kernel import SafetyKernel
from .smartlab.goals import CyclePolicy
from .smartlab.measurement_table import SmartLabMeasurementTable
from .smartlab.native_pipeline import NativePipelineRunner
from .smartlab.output_file import SmartLabOutputFile
from .smartlab.scan_monitor import ScanMonitor
from .smartlab.workflow import SmartLabWorkflow
from .xtalyst.adapter import XtalystAdapter, XtalystJobTimeout
from .xtalyst.jobs import JobStore
from .xtalyst.transport import HttpTransport, RetryPolicy

XTALYST_URL = "https://app.xtalyst.com"


def build_demo_runtime(root: Path) -> RuntimeV2:
    windows = StaticWindowProvider(WindowSnapshot(18613510, (352, 86, 1904, 1001)))
    capture = CaptureProvider(root, windows)
    return RuntimeV2(capture, windows, DryRunBackend())


def demo(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    runtime = build_demo_runtime(root)
    observation = runtime.observe()
    sample = Sample("A01", "P01", "S01", ("Al", "O"))
    params = {"scan_mode": "1D_scan", "start": 5.0, "stop": 40.0, "step": 0.02, "speed": 10.0}
    from .domain.models import ActionCommand, Point
    runtime.dispatch(ActionCommand("demo", "action_0001", observation.frame_id, "click", Point("frame_norm", 0.2, 0.3)))
    result = AnalysisResult("job_demo", "completed", "accepted", 8.0, "Al2O3", "R-3c", "none")
    artifacts = ArtifactStore(root)
    agent = OrchestratorAgent(SafetyKernel(), artifacts, CheckpointStore(root / "checkpoints"))

    def cycle_runner(cycle: int, current: Sample, state) -> CycleOutput:
        cycle_dir = root / current.sample_no / f"cycle_{cycle:02d}"
        cycle_dir.mkdir(parents=True, exist_ok=True)
        coarse = cycle_dir / f"{current.sample_no}_coarse.rasx"
        fine = cycle_dir / f"{current.sample_no}_fine.rasx"
        coarse.write_text(json.dumps(params), encoding="utf-8")
        fine.write_text(json.dumps(params), encoding="utf-8")
        return CycleOutput(str(coarse), str(fine), result, {"decision": "complete", "confidence": 0.99, "reason": "demo accepted"})

    return agent.run_sample("run_demo", sample, cycle_runner)


def native_check(root: Path, target_window: str) -> dict:
    runtime = build_windows_runtime(root, title_contains=target_window)
    observation = runtime.observe(target_window)
    return observation.to_dict()


def build_ui_locator(target_window: str) -> SmartLabLocator:
    return SmartLabLocator(UIAutomationProbe(), RapidOCREngine(), target_window=target_window)


def native_ui_check(root: Path, target_window: str) -> dict:
    runtime = build_windows_runtime(root, title_contains=target_window)
    observation = runtime.observe(target_window)
    uia = UIAutomationProbe()
    ocr = RapidOCREngine()
    ocr_available = ocr.available
    return {
        "observation": observation.to_dict(),
        "uia": uia.inspect(target_window),
        "ocr": [box.to_dict() for box in ocr.recognize(Path(observation.image))] if ocr_available else [],
        "ocr_available": ocr_available,
        "ocr_error": ocr.error,
    }


def native_ui_benchmark_command(args) -> dict:
    uia = UIAutomationProbe()
    runtime = build_windows_runtime(
        args.artifact_dir,
        title_contains=args.target_window,
        post_action_delay=args.ui_settle_delay,
        focus_target=uia.focus,
    )
    _prepare_native_target(runtime, uia, args.target_window)
    return native_ui_benchmark(
        args.artifact_dir,
        args.target_window,
        execute_safe_clicks=args.execute_safe_clicks,
        safe_targets=tuple(args.recognition_target or DEFAULT_SAFE_TARGETS),
        random_window_scenarios=args.random_window_scenarios,
        random_seed=args.random_seed,
        min_scale=args.min_scale,
        max_scale=args.max_scale,
        transform_settle_delay=args.transform_settle_delay,
        window_controller=Win32WindowTransformController(runtime.windows) if args.random_window_scenarios else None,
        runtime=runtime,
        uia=uia,
        ocr=RapidOCREngine(),
    )


def native_goal(root: Path, target_window: str, endpoint: str, model: str, goal: str, max_steps: int, progress_mode: str = "text", ui_settle_delay: float = 0.8) -> dict:
    progress = ProgressReporter(progress_mode)
    uia = UIAutomationProbe()
    runtime = build_windows_runtime(root, title_contains=target_window, post_action_delay=ui_settle_delay, focus_target=uia.focus)
    _prepare_native_target(runtime, uia, target_window)
    artifacts = ArtifactStore(root, event_sink=progress.emit)
    qwen_event_index = 0

    def record_qwen(kind: str, callback, info: dict) -> None:
        nonlocal qwen_event_index
        callback(info)
        qwen_event_index += 1
        payload = {"kind": kind, **info}
        artifacts.write_json(f"qwen/{qwen_event_index:06d}_{kind}.json", payload)
        artifacts.append(Event(f"qwen_{kind}", "native_goal", payload))

    qwen = QwenClient(
        endpoint,
        model=model,
        on_complete=lambda info: record_qwen("completed", progress.qwen, info),
        on_start=lambda info: record_qwen("started", progress.qwen_start, info),
        on_retry=lambda info: record_qwen("retry", progress.qwen_retry, info),
        on_error=lambda info: record_qwen("error", progress.qwen_error, info),
    )
    def on_action(record):
        progress.action(record)
        artifacts.append(Event("ui_action_progress", "native_goal", record))
    loop = UIActionLoop(
        runtime,
        VisionStateAgent(qwen),
        UIPlannerAgent(qwen),
        UIVerifierAgent(qwen),
        locator=SmartLabLocator(uia, RapidOCREngine(), target_window=target_window),
        on_action=on_action,
        on_lifecycle=lambda record: artifacts.append(Event("ui_action_lifecycle", "native_goal", record)),
    )
    result = loop.run(run_id="native_goal", goal=goal, max_steps=max_steps)
    for item in result.history:
        action_id = item["receipt"]["action_id"]
        artifacts.write_json(f"actions/{action_id}.json", item)
        artifacts.append(Event("ui_action_verified", "native_goal", item))
    return {"status": result.status, "steps": result.steps, "history": result.history}


def native_run(args) -> dict:
    with InstrumentProcessLease(args.target_window).acquire():
        return _native_run_locked(args)


def _native_run_locked(args) -> dict:
    root = args.artifact_dir
    root.mkdir(parents=True, exist_ok=True)
    progress = ProgressReporter(args.progress)
    elements = tuple(item.strip() for item in args.elements.split(",") if item.strip())
    sample = Sample(args.appointment_no, args.project_no, args.sample_no, elements, args.crystal_system or None)
    uia = UIAutomationProbe()
    runtime = build_windows_runtime(root, title_contains=args.target_window, post_action_delay=args.ui_settle_delay, focus_target=uia.focus)
    _prepare_native_target(runtime, uia, args.target_window)
    artifacts = ArtifactStore(root, event_sink=progress.emit)
    qwen_event_index = 0
    action_index = 0

    def record_qwen(kind: str, callback, info: dict) -> None:
        nonlocal qwen_event_index
        callback(info)
        qwen_event_index += 1
        payload = {"kind": kind, **info}
        artifacts.write_json(f"qwen/{qwen_event_index:06d}_{kind}.json", payload)
        artifacts.append(Event(f"qwen_{kind}", args.run_id, payload))

    raw_qwen = QwenClient(
        args.endpoint,
        model=args.model,
        timeout=args.qwen_timeout,
        on_complete=lambda info: record_qwen("completed", progress.qwen, info),
        on_start=lambda info: record_qwen("started", progress.qwen_start, info),
        on_retry=lambda info: record_qwen("retry", progress.qwen_retry, info),
        on_error=lambda info: record_qwen("error", progress.qwen_error, info),
    )
    qwen = RecordingQwenClient(raw_qwen, root / "qwen" / "calls.json")
    ocr = RapidOCREngine()

    def record_action(record: dict) -> None:
        nonlocal action_index
        progress.action(record)
        action_index += 1
        artifacts.write_json(f"actions/{action_index:06d}.json", record)
        artifacts.append(Event("ui_action_progress", args.run_id, record))

    ui_loop = UIActionLoop(
        runtime,
        VisionStateAgent(qwen),
        UIPlannerAgent(qwen),
        UIVerifierAgent(qwen),
        locator=SmartLabLocator(uia, ocr, target_window=args.target_window),
        on_action=record_action,
        on_lifecycle=lambda record: artifacts.append(Event("ui_action_lifecycle", args.run_id, record)),
    )
    dialog_actions = DialogActionAgent(
        DialogLayoutAgent(qwen),
        SmartLabLocator(uia, ocr, target_window=args.target_window),
    )
    measurement_table = SmartLabMeasurementTable(
        runtime,
        uia,
        ocr,
        target_window=args.target_window,
        on_action=record_action,
    )
    output_file = SmartLabOutputFile(
        runtime,
        ocr,
        uia=uia,
        target_window=args.target_window,
        on_action=record_action,
    )
    safety = SafetyKernel(max_cycles=args.max_cycles)
    transport = HttpTransport(
        XTALYST_URL,
        root / "xtalyst",
        RetryPolicy(attempts=args.xtalyst_attempts, timeout_seconds=args.xtalyst_timeout),
        trust_env=args.xtalyst_trust_env,
    )
    xtalyst = XtalystAdapter(transport, JobStore(root / "xtalyst" / "jobs.json"))
    runner = NativePipelineRunner(
        run_id=args.run_id,
        runtime=runtime,
        ui_loop=ui_loop,
        smartlab=SmartLabWorkflow(runtime, safety),
        scan_monitor=ScanMonitor(
            runtime=runtime,
            uia=uia,
            ocr=ocr,
            target_window=args.target_window,
            on_action=record_action,
        ),
        xtalyst=xtalyst,
        analysis_reviewer=AnalysisReviewAgent(qwen),
        safety=safety,
        artifacts=artifacts,
        output_root=root / "outputs",
        coarse_parameters=ScanParameters("1D_scan", args.coarse_start, args.coarse_stop, args.coarse_step, args.coarse_speed),
        scan_timeout=args.scan_timeout,
        xtalyst_timeout=args.xtalyst_job_timeout,
        xtalyst_poll_interval=args.xtalyst_poll_interval,
        ui_max_steps=args.ui_max_steps,
        configuration_readback=SmartLabReadback(uia, ocr, target_window=args.target_window),
        measurement_table=measurement_table,
        output_file_controller=output_file,
        dialog_actions=dialog_actions,
    )
    orchestrator = OrchestratorAgent(safety, artifacts, CheckpointStore(root / "checkpoints"), CyclePolicy(max_cycles=args.max_cycles))
    return orchestrator.run_sample(args.run_id, sample, runner)


def native_resume_analysis(args) -> dict:
    """Resume a submitted Xtalyst job without issuing any SmartLab action."""
    root = args.artifact_dir
    root.mkdir(parents=True, exist_ok=True)
    fine_file = args.fine_file.resolve()
    if not fine_file.is_file():
        raise RuntimeError(f"Fine scan file does not exist; refusing to resume analysis: {fine_file}")
    transport = HttpTransport(
        XTALYST_URL,
        root / "xtalyst",
        RetryPolicy(attempts=args.xtalyst_attempts, timeout_seconds=args.xtalyst_timeout),
        trust_env=args.xtalyst_trust_env,
    )
    xtalyst = XtalystAdapter(transport, JobStore(root / "xtalyst" / "jobs.json"))
    result = _wait_for_xtalyst_job(xtalyst, args.job_id, args)
    return {
        "mode": "resume_analysis",
        "fine_file": str(fine_file),
        "analysis": result.to_dict(),
    }


def native_resubmit_analysis(args) -> dict:
    """Submit existing scan files to Xtalyst again, after an explicit operator confirmation."""
    if not args.confirm_resubmit:
        raise RuntimeError("Refusing to submit a replacement Xtalyst job without --confirm-resubmit")
    root = args.artifact_dir
    root.mkdir(parents=True, exist_ok=True)
    coarse_file = args.coarse_file.resolve()
    fine_file = args.fine_file.resolve()
    missing = [str(path) for path in (coarse_file, fine_file) if not path.is_file()]
    if missing:
        raise RuntimeError(f"Existing scan file is missing; refusing to resubmit analysis: {', '.join(missing)}")
    elements = tuple(item.strip() for item in args.elements.split(",") if item.strip())
    sample = Sample(args.appointment_no, args.project_no, args.sample_no, elements, args.crystal_system or None)
    transport = HttpTransport(
        XTALYST_URL,
        root / "xtalyst",
        RetryPolicy(attempts=args.xtalyst_attempts, timeout_seconds=args.xtalyst_timeout),
        trust_env=args.xtalyst_trust_env,
    )
    xtalyst = XtalystAdapter(transport, JobStore(root / "xtalyst" / "jobs.json"))
    result = xtalyst.resubmit_analysis(coarse_file, fine_file, sample)
    terminal = {"done", "completed", "complete", "success", "succeeded", "failed", "error", "cancelled"}
    if result.status.casefold() not in terminal:
        result = _wait_for_xtalyst_job(xtalyst, result.job_id, args)
    return {
        "mode": "resubmit_analysis",
        "coarse_file": str(coarse_file),
        "fine_file": str(fine_file),
        "analysis": result.to_dict(),
    }


def _wait_for_xtalyst_job(xtalyst, job_id: str, args) -> AnalysisResult:
    progress = ProgressReporter(getattr(args, "progress", "text"))

    def on_status(job) -> None:
        progress.emit(Event("xtalyst_job_status", job_id, {
            "job_id": job_id,
            "status": job.status,
            "stage": job.payload.get("stage"),
            "message": job.payload.get("message"),
        }))

    try:
        return xtalyst.wait(
            job_id,
            timeout=args.job_timeout,
            poll_interval=args.poll_interval,
            on_status=on_status,
        )
    except XtalystJobTimeout as exc:
        payload = {"last_status": exc.last_status, "last_payload": exc.last_payload}
        progress.emit(Event("xtalyst_job_wait_timeout", job_id, {"job_id": job_id, **payload}))
        return AnalysisResult(job_id, "timeout_waiting", raw=payload)


def _prepare_native_target(runtime: RuntimeV2, uia: UIAutomationProbe, target_window: str) -> None:
    """Validate the native target using RuntimeV2's temporary focus lease."""
    observation = runtime.observe(target_window)
    if not observation.foreground:
        detail = uia.error or "the target window is not foreground"
        raise RuntimeError(
            f"SmartLab target window {target_window!r} is not foreground; {detail}. "
            "Bring SmartLab to the foreground and retry."
        )
    if observation.occlusion_ratio > 0:
        raise RuntimeError(
            f"SmartLab target window {target_window!r} is occluded "
            f"(occlusion_ratio={observation.occlusion_ratio:.6f}); close or move the covering window and retry."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smartlab-xrd")
    sub = parser.add_subparsers(dest="command", required=True)
    demo_parser = sub.add_parser("demo", help="run a no-hardware closed-loop demo")
    demo_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    local_parser = sub.add_parser("local-closed-loop", help="run a real local Tkinter UIA/OCR/RuntimeV2 closed loop")
    local_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts-local"))
    local_parser.add_argument("--target-window", default="LABXRD Local Target")
    local_parser.add_argument("--timeout", type=float, default=30.0)
    sim_parser = sub.add_parser("local-smartlab-run", help="run the full SmartLab UI/state-machine loop against a local simulator with real Qwen")
    sim_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts-local-smartlab"))
    sim_parser.add_argument("--endpoint", default=DEFAULT_QWEN_ENDPOINT)
    sim_parser.add_argument("--model", default=DEFAULT_QWEN_MODEL)
    sim_parser.add_argument("--run-id", default="local-smartlab-run")
    sim_parser.add_argument("--appointment-no", default="A01")
    sim_parser.add_argument("--project-no", default="P01")
    sim_parser.add_argument("--sample-no", default="S01")
    sim_parser.add_argument("--elements", default="Al,O")
    sim_parser.add_argument("--target-window", default="SmartLab Studio II - Local Simulator")
    sim_parser.add_argument("--timeout", type=float, default=180.0)
    sim_parser.add_argument("--qwen-timeout", type=float, default=300.0)
    sim_parser.add_argument("--ui-max-steps", type=int, default=20)
    sim_parser.add_argument("--progress", choices=("text", "jsonl", "none"), default="text")
    check_parser = sub.add_parser("native-check", help="capture and inspect the live SmartLab window without sending input")
    check_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    check_parser.add_argument("--target-window", default="SmartLab Studio")
    ui_check_parser = sub.add_parser("native-ui-check", help="inspect SmartLab UIA controls and OCR boxes without sending input")
    ui_check_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    ui_check_parser.add_argument("--target-window", default="SmartLab Studio")
    benchmark_parser = sub.add_parser("native-ui-benchmark", help="benchmark SmartLab UIA/OCR recognition and explicitly safe non-scan clicks")
    benchmark_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts-ui-benchmark"))
    benchmark_parser.add_argument("--target-window", default="SmartLab Studio")
    benchmark_parser.add_argument("--recognition-target", action="append", help="text/control label to benchmark; defaults to General Measurement")
    benchmark_parser.add_argument("--execute-safe-clicks", action="store_true", help="send only allowlisted non-scan double-clicks; default is recognition-only")
    benchmark_parser.add_argument("--ui-settle-delay", type=float, default=0.8)
    benchmark_parser.add_argument("--random-window-scenarios", type=int, default=0, help="random move/resize cases to run; restores SmartLab's original bounds afterward")
    benchmark_parser.add_argument("--random-seed", type=int, help="seed for reproducible window perturbations")
    benchmark_parser.add_argument("--min-scale", type=float, default=0.65)
    benchmark_parser.add_argument("--max-scale", type=float, default=0.95)
    benchmark_parser.add_argument("--transform-settle-delay", type=float, default=0.8)
    goal_parser = sub.add_parser("native-goal", help="run a low-risk Qwen observe-plan-act-verify loop on the live window")
    goal_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    goal_parser.add_argument("--target-window", default="SmartLab Studio")
    goal_parser.add_argument("--endpoint", default=DEFAULT_QWEN_ENDPOINT)
    goal_parser.add_argument("--model", default=DEFAULT_QWEN_MODEL)
    goal_parser.add_argument("--goal", required=True)
    goal_parser.add_argument("--max-steps", type=int, default=20)
    goal_parser.add_argument("--progress", choices=("text", "jsonl", "none"), default="text")
    goal_parser.add_argument("--ui-settle-delay", type=float, default=0.8)
    run_parser = sub.add_parser("native-run", help="run the real coarse -> Xtalyst -> fine -> analysis state machine")
    run_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    run_parser.add_argument("--target-window", default="SmartLab Studio")
    run_parser.add_argument("--endpoint", default=DEFAULT_QWEN_ENDPOINT)
    run_parser.add_argument("--model", default=DEFAULT_QWEN_MODEL)
    run_parser.add_argument("--run-id", required=True)
    run_parser.add_argument("--appointment-no", required=True)
    run_parser.add_argument("--project-no", required=True)
    run_parser.add_argument("--sample-no", required=True)
    run_parser.add_argument("--elements", default="")
    run_parser.add_argument("--crystal-system", default="")
    run_parser.add_argument("--coarse-start", type=float, default=5.0)
    run_parser.add_argument("--coarse-stop", type=float, default=120.0)
    run_parser.add_argument("--coarse-step", type=float, default=0.01)
    run_parser.add_argument("--coarse-speed", type=float, default=20.0)
    run_parser.add_argument("--max-cycles", type=int, default=3)
    run_parser.add_argument("--scan-timeout", type=float, default=3600.0)
    run_parser.add_argument("--xtalyst-job-timeout", type=float, default=900.0)
    run_parser.add_argument("--xtalyst-poll-interval", type=float, default=5.0)
    run_parser.add_argument("--xtalyst-attempts", type=int, default=3)
    run_parser.add_argument("--xtalyst-timeout", type=float, default=120.0)
    run_parser.add_argument("--xtalyst-trust-env", action="store_true", help="allow Xtalyst HTTP requests to inherit system proxy settings")
    run_parser.add_argument("--qwen-timeout", type=float, default=60.0)
    run_parser.add_argument("--ui-max-steps", type=int, default=30)
    run_parser.add_argument("--progress", choices=("text", "jsonl", "none"), default="text")
    run_parser.add_argument("--ui-settle-delay", type=float, default=0.8)
    dashboard_parser = sub.add_parser("agent-dashboard", help="launch and monitor a native run from one live GUI")
    dashboard_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    dashboard_parser.add_argument("--poll-ms", type=int, default=300)
    dashboard_parser.add_argument("--geometry", default="auto", help="window geometry; default auto selects and centers on a secondary monitor")
    resume_parser = sub.add_parser("native-resume-analysis", help="resume an existing Xtalyst analysis job without controlling SmartLab")
    resume_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    resume_parser.add_argument("--fine-file", type=Path, required=True)
    resume_parser.add_argument("--job-id", required=True)
    resume_parser.add_argument("--job-timeout", type=float, default=900.0)
    resume_parser.add_argument("--poll-interval", type=float, default=5.0)
    resume_parser.add_argument("--xtalyst-attempts", type=int, default=3)
    resume_parser.add_argument("--xtalyst-timeout", type=float, default=120.0)
    resume_parser.add_argument("--xtalyst-trust-env", action="store_true", help="allow Xtalyst HTTP requests to inherit system proxy settings")
    resume_parser.add_argument("--progress", choices=("text", "jsonl", "none"), default="text")
    resubmit_parser = sub.add_parser("native-resubmit-analysis", help="submit existing scan files to Xtalyst again without controlling SmartLab")
    resubmit_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    resubmit_parser.add_argument("--coarse-file", type=Path, required=True)
    resubmit_parser.add_argument("--fine-file", type=Path, required=True)
    resubmit_parser.add_argument("--appointment-no", required=True)
    resubmit_parser.add_argument("--project-no", required=True)
    resubmit_parser.add_argument("--sample-no", required=True)
    resubmit_parser.add_argument("--elements", default="")
    resubmit_parser.add_argument("--crystal-system", default="")
    resubmit_parser.add_argument("--confirm-resubmit", action="store_true", help="confirm that a replacement Xtalyst job may be created")
    resubmit_parser.add_argument("--job-timeout", type=float, default=900.0)
    resubmit_parser.add_argument("--poll-interval", type=float, default=5.0)
    resubmit_parser.add_argument("--xtalyst-attempts", type=int, default=3)
    resubmit_parser.add_argument("--xtalyst-timeout", type=float, default=120.0)
    resubmit_parser.add_argument("--xtalyst-trust-env", action="store_true", help="allow Xtalyst HTTP requests to inherit system proxy settings")
    resubmit_parser.add_argument("--progress", choices=("text", "jsonl", "none"), default="text")
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            print(json.dumps(demo(args.artifact_dir), ensure_ascii=False, indent=2))
        elif args.command == "local-closed-loop":
            print(json.dumps(run_local_closed_loop(args.artifact_dir, target_window=args.target_window, timeout=args.timeout), ensure_ascii=False, indent=2))
        elif args.command == "local-smartlab-run":
            elements = tuple(item.strip() for item in args.elements.split(",") if item.strip())
            print(json.dumps(run_local_smartlab(args.artifact_dir, endpoint=args.endpoint, model=args.model, run_id=args.run_id, target_window=args.target_window, appointment_no=args.appointment_no, project_no=args.project_no, sample_no=args.sample_no, elements=elements, timeout=args.timeout, qwen_timeout=args.qwen_timeout, ui_max_steps=args.ui_max_steps, progress_mode=args.progress), ensure_ascii=False, indent=2))
        elif args.command == "native-check":
            print(json.dumps(native_check(args.artifact_dir, args.target_window), ensure_ascii=False, indent=2))
        elif args.command == "native-ui-check":
            print(json.dumps(native_ui_check(args.artifact_dir, args.target_window), ensure_ascii=False, indent=2))
        elif args.command == "native-ui-benchmark":
            print(json.dumps(native_ui_benchmark_command(args), ensure_ascii=False, indent=2))
        elif args.command == "native-goal":
            print(json.dumps(native_goal(args.artifact_dir, args.target_window, args.endpoint, args.model, args.goal, args.max_steps, args.progress, args.ui_settle_delay), ensure_ascii=False, indent=2))
        elif args.command == "native-run":
            print(json.dumps(native_run(args), ensure_ascii=False, indent=2))
        elif args.command == "agent-dashboard":
            from .dashboard import run_dashboard

            run_dashboard(args.artifact_dir, poll_ms=args.poll_ms, geometry=args.geometry)
        elif args.command == "native-resume-analysis":
            print(json.dumps(native_resume_analysis(args), ensure_ascii=False, indent=2))
        elif args.command == "native-resubmit-analysis":
            print(json.dumps(native_resubmit_analysis(args), ensure_ascii=False, indent=2))
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

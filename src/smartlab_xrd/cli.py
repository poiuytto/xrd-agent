from __future__ import annotations

import argparse
import json
from pathlib import Path

from .artifacts.store import ArtifactStore
from .domain.events import Event
from .agents.action_loop import UIActionLoop
from .agents.ui_planner import UIPlannerAgent
from .agents.ui_verifier import UIVerifierAgent
from .agents.vision_state import VisionStateAgent
from .domain.models import AnalysisResult, Sample
from .orchestrator.agent import CycleOutput, OrchestratorAgent
from .orchestrator.checkpoints import CheckpointStore
from .runtime.capture import CaptureProvider
from .runtime.executor import DryRunBackend, RuntimeV2
from .runtime.host import build_windows_runtime
from .qwen.client import DEFAULT_QWEN_ENDPOINT, DEFAULT_QWEN_MODEL, QwenClient
from .runtime.windows import StaticWindowProvider, WindowSnapshot
from .safety.kernel import SafetyKernel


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


def native_goal(root: Path, target_window: str, endpoint: str, model: str, goal: str, max_steps: int) -> dict:
    runtime = build_windows_runtime(root, title_contains=target_window)
    qwen = QwenClient(endpoint, model=model)
    loop = UIActionLoop(runtime, VisionStateAgent(qwen), UIPlannerAgent(qwen), UIVerifierAgent(qwen))
    result = loop.run(run_id="native_goal", goal=goal, max_steps=max_steps)
    artifacts = ArtifactStore(root)
    for item in result.history:
        action_id = item["receipt"]["action_id"]
        artifacts.write_json(f"actions/{action_id}.json", item)
        artifacts.append(Event("ui_action_verified", "native_goal", item))
    return {"status": result.status, "steps": result.steps, "history": result.history}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smartlab-xrd")
    sub = parser.add_subparsers(dest="command", required=True)
    demo_parser = sub.add_parser("demo", help="run a no-hardware closed-loop demo")
    demo_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    check_parser = sub.add_parser("native-check", help="capture and inspect the live SmartLab window without sending input")
    check_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    check_parser.add_argument("--target-window", default="SmartLab Studio")
    goal_parser = sub.add_parser("native-goal", help="run a low-risk Qwen observe-plan-act-verify loop on the live window")
    goal_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    goal_parser.add_argument("--target-window", default="SmartLab Studio")
    goal_parser.add_argument("--endpoint", default=DEFAULT_QWEN_ENDPOINT)
    goal_parser.add_argument("--model", default=DEFAULT_QWEN_MODEL)
    goal_parser.add_argument("--goal", required=True)
    goal_parser.add_argument("--max-steps", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        if args.command == "demo":
            print(json.dumps(demo(args.artifact_dir), ensure_ascii=False, indent=2))
        elif args.command == "native-check":
            print(json.dumps(native_check(args.artifact_dir, args.target_window), ensure_ascii=False, indent=2))
        elif args.command == "native-goal":
            print(json.dumps(native_goal(args.artifact_dir, args.target_window, args.endpoint, args.model, args.goal, args.max_steps), ensure_ascii=False, indent=2))
    except RuntimeError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

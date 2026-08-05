from __future__ import annotations

import argparse
import json
from pathlib import Path

from .artifacts.store import ArtifactStore
from .domain.models import AnalysisResult, Sample
from .orchestrator.agent import CycleOutput, OrchestratorAgent
from .orchestrator.checkpoints import CheckpointStore
from .runtime.capture import CaptureProvider
from .runtime.executor import DryRunBackend, RuntimeV2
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smartlab-xrd")
    sub = parser.add_subparsers(dest="command", required=True)
    demo_parser = sub.add_parser("demo", help="run a no-hardware closed-loop demo")
    demo_parser.add_argument("--artifact-dir", type=Path, default=Path(".artifacts"))
    args = parser.parse_args(argv)
    if args.command == "demo":
        print(json.dumps(demo(args.artifact_dir), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

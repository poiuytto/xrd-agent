from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from .agents.ui_locator import SmartLabLocator
from .artifacts.store import ArtifactStore
from .domain.events import Event
from .domain.models import ActionCommand, Observation, Point
from .runtime.host import build_windows_runtime
from .runtime.ocr import RapidOCREngine
from .runtime.uia import UIAutomationProbe


def run_local_closed_loop(root: Path, *, target_window: str = "LABXRD Local Target", timeout: float = 30.0) -> dict:
    """Run a real local desktop loop without SmartLab, Xtalyst, or Qwen."""
    root.mkdir(parents=True, exist_ok=True)
    artifacts = ArtifactStore(root)
    process = subprocess.Popen([sys.executable, "-m", "smartlab_xrd.local_target"])
    try:
        runtime = build_windows_runtime(root, title_contains=target_window)
        _wait_for_window(runtime, target_window, timeout)
        before = runtime.observe(target_window)
        locator = SmartLabLocator(UIAutomationProbe(), RapidOCREngine(), target_window=target_window)
        plan = locator.plan_click(before, ("Run", "运行"), "local status becomes COMPLETED")
        if plan is None:
            raise RuntimeError("local target Run button was not found through UIA or RapidOCR")

        command = ActionCommand(
            "local_closed_loop",
            "local_closed_loop:click_run",
            before.frame_id,
            "click",
            Point.from_dict(plan["point"]),
            payload={"locator_source": plan.get("locator_source"), "verified": False},
        )
        receipt = runtime.dispatch(command)
        after = Observation.from_dict(receipt.evidence["after"])
        verification = _verify_completed(after, target_window, locator.ocr)
        if not verification["satisfied"]:
            raise RuntimeError(f"local target postcondition failed: {verification}")

        result = {
            "status": "complete",
            "target_window": target_window,
            "plan": plan,
            "receipt": receipt.to_dict(),
            "verification": verification,
        }
        artifacts.append(Event("local_closed_loop_completed", "local_closed_loop", result))
        artifacts.write_json("local_closed_loop/result.json", result)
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
                raise TimeoutError(f"local target window not found: {target}")
            time.sleep(0.2)


def _verify_completed(observation: Observation, target_window: str, ocr: RapidOCREngine) -> dict:
    uia = UIAutomationProbe()
    inspection = uia.inspect(target_window)
    names = [str(control.get("name", "")) for control in inspection.get("controls", [])]
    for name in names:
        if "COMPLETED" in name.upper():
            return {"satisfied": True, "source": "uia", "status": name, "confidence": 0.99}

    if ocr.available:
        for box in ocr.recognize(Path(observation.image)):
            if "COMPLETED" in box.text.upper():
                return {"satisfied": True, "source": "rapidocr", "status": box.text, "confidence": box.confidence}
    return {"satisfied": False, "source": "uia+rapidocr", "status": names}

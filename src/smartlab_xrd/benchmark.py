"""Non-scan SmartLab recognition and safe-click benchmark."""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .artifacts.store import ArtifactStore
from .domain.errors import SafetyViolation, StaleActionError
from .domain.models import ActionCommand, Point


DEFAULT_SAFE_TARGETS = ("General Measurement",)
_FORBIDDEN_TARGET_WORDS = frozenset({"run", "start", "stop", "ok", "cancel", "apply", "shutdown", "startup"})


@dataclass(frozen=True)
class WindowPerturbation:
    index: int
    scale: float
    rect_px: tuple[int, int, int, int]


def native_ui_benchmark(
    artifact_dir: Path,
    target_window: str,
    *,
    execute_safe_clicks: bool = False,
    safe_targets: tuple[str, ...] = DEFAULT_SAFE_TARGETS,
    random_window_scenarios: int = 0,
    random_seed: int | None = None,
    min_scale: float = 0.65,
    max_scale: float = 0.95,
    transform_settle_delay: float = 0.8,
    window_controller=None,
    runtime=None,
    uia=None,
    ocr=None,
) -> dict[str, Any]:
    """Benchmark recognition and, optionally, safe non-scan dialog opening.

    No scan command is ever constructed. The optional input path allows only
    an allowlisted target and dispatches a double-click with an explicit
    ``benchmark_no_scan`` marker.
    """
    if random_window_scenarios < 0:
        raise ValueError("random_window_scenarios must be non-negative")
    if not 0 < min_scale <= max_scale <= 1:
        raise ValueError("window scales must satisfy 0 < min_scale <= max_scale <= 1")
    if transform_settle_delay < 0:
        raise ValueError("transform_settle_delay must be non-negative")
    if not safe_targets:
        raise ValueError("at least one safe benchmark target is required")
    for target in safe_targets:
        _validate_safe_target(target)
        if execute_safe_clicks and _normalized(target) not in {_normalized(item) for item in DEFAULT_SAFE_TARGETS}:
            raise ValueError(f"benchmark click target {target!r} is not allowlisted")
    if runtime is None or uia is None or ocr is None:
        raise ValueError("runtime, uia, and ocr are required")
    if random_window_scenarios and window_controller is None:
        raise ValueError("window_controller is required for random window scenarios")

    artifacts = ArtifactStore(artifact_dir)
    before = runtime.observe(target_window)
    inspection = uia.inspect(target_window)
    ocr_boxes = _recognize(ocr, Path(before.image))
    recognition = {
        "uia_controls": len(inspection.get("controls", [])),
        "ocr_boxes": len(ocr_boxes),
        "uia": inspection,
        "ocr": [box.to_dict() for box in ocr_boxes],
        "targets": [_target_report(target, inspection, ocr_boxes, before) for target in safe_targets],
    }
    report: dict[str, Any] = {
        "mode": "safe_clicks_executed" if execute_safe_clicks else "recognition_only",
        "scan_execution": False,
        "target_window": target_window,
        "observation": before.to_dict(),
        "recognition": recognition,
        "actions": [],
    }
    if execute_safe_clicks:
        for index, target in enumerate(safe_targets, start=1):
            plan = _plan_safe_double_click(target, inspection, ocr_boxes, before)
            action, dispatched = _execute_safe_click(runtime, before, target, plan, f"benchmark_safe_click_{index:03d}")
            if dispatched:
                before = runtime.observe(target_window)
                inspection = uia.inspect(target_window)
                ocr_boxes = _recognize(ocr, Path(before.image))
            report["actions"].append(action)
    if random_window_scenarios:
        original = window_controller.current(target_window)
        perturbations = _random_perturbations(
            original.rect_px,
            window_controller.virtual_desktop_rect(),
            count=random_window_scenarios,
            seed=random_seed,
            min_scale=min_scale,
            max_scale=max_scale,
        )
        scenarios = []
        report["window_perturbation"] = {
            "original_rect_px": original.rect_px,
            "original_normal_rect_px": original.normal_rect_px,
            "original_maximized": original.maximized,
            "virtual_desktop_rect_px": window_controller.virtual_desktop_rect(),
            "seed": random_seed,
            "min_scale": min_scale,
            "max_scale": max_scale,
            "settle_delay_seconds": transform_settle_delay,
            "scenarios": scenarios,
        }
        try:
            for perturbation in perturbations:
                window_controller.move_resize(original, perturbation.rect_px)
                if transform_settle_delay:
                    time.sleep(transform_settle_delay)
                observation = runtime.observe(target_window)
                scenario_inspection = uia.inspect(target_window)
                scenario_ocr = _recognize(ocr, Path(observation.image))
                scenario = {
                    "index": perturbation.index,
                    "scale": perturbation.scale,
                    "rect_px": perturbation.rect_px,
                    "observation": observation.to_dict(),
                    "recognition": {
                        "uia_controls": len(scenario_inspection.get("controls", [])),
                        "ocr_boxes": len(scenario_ocr),
                        "targets": [_target_report(target, scenario_inspection, scenario_ocr, observation) for target in safe_targets],
                    },
                    "actions": [],
                }
                if execute_safe_clicks:
                    for target_index, target in enumerate(safe_targets, start=1):
                        plan = _plan_safe_double_click(target, scenario_inspection, scenario_ocr, observation)
                        action, dispatched = _execute_safe_click(
                            runtime,
                            observation,
                            target,
                            plan,
                            f"benchmark_scenario_{perturbation.index:03d}_safe_click_{target_index:03d}",
                        )
                        if dispatched:
                            observation = runtime.observe(target_window)
                        scenario["actions"].append(action)
                scenarios.append(scenario)
        finally:
            window_controller.restore(original)
            report["window_perturbation"]["restored_rect_px"] = original.rect_px
    artifacts.write_json("benchmark/report.json", report)
    return report


def _target_report(target: str, inspection: dict[str, Any], ocr_boxes, observation) -> dict[str, Any]:
    return {
        "target": target,
        "uia_matches": [item for item in inspection.get("controls", []) if _exact_match(str(item.get("name", "")), target)],
        "ocr_matches": [box.to_dict() for box in ocr_boxes if _exact_match(box.text, target)],
        "planned_action": _plan_safe_double_click(target, inspection, ocr_boxes, observation),
    }


def _plan_safe_double_click(target: str, inspection: dict[str, Any], ocr_boxes, observation) -> dict[str, Any] | None:
    uia_matches = [item for item in inspection.get("controls", []) if item.get("enabled", False) and _exact_match(str(item.get("name", "")), target)]
    if len(uia_matches) == 1:
        point = _uia_point(uia_matches[0], observation)
        if point is not None:
            return {"action": "double_click", "target": target, "point": point.to_dict(), "source": "uia", "evidence": uia_matches[0]}
    if len(uia_matches) > 1:
        return None
    ocr_matches = [box for box in ocr_boxes if _exact_match(box.text, target)]
    if len(ocr_matches) != 1:
        return None
    box = ocr_matches[0]
    return {
        "action": "double_click",
        "target": target,
        "point": _ocr_point(box.bbox_px, observation).to_dict(),
        "source": "rapidocr",
        "evidence": box.to_dict(),
    }


def _recognize(ocr, image: Path):
    if not getattr(ocr, "available", False):
        return []
    try:
        return ocr.recognize(image)
    except RuntimeError:
        return []


def _uia_point(control: dict[str, Any], observation) -> Point | None:
    rect = tuple(control.get("rect_px", ()))
    if len(rect) != 4:
        return None
    left, top, right, bottom = observation.capture_rect_px
    x = ((rect[0] + rect[2]) / 2 - left) / max(1, right - left)
    y = ((rect[1] + rect[3]) / 2 - top) / max(1, bottom - top)
    return Point("frame_norm", x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None


def _ocr_point(bbox_px: tuple[float, float, float, float], observation) -> Point:
    left, top, right, bottom = bbox_px
    width = max(1, observation.capture_rect_px[2] - observation.capture_rect_px[0])
    height = max(1, observation.capture_rect_px[3] - observation.capture_rect_px[1])
    return Point("frame_norm", ((left + right) / 2) / width, ((top + bottom) / 2) / height)


def _validate_safe_target(target: str) -> None:
    words = set(re.findall(r"[a-z0-9]+", target.casefold()))
    if not target.strip() or words & _FORBIDDEN_TARGET_WORDS:
        raise ValueError(f"benchmark target {target!r} is not permitted")


def _exact_match(actual: str, expected: str) -> bool:
    return _normalized(actual) == _normalized(expected)


def _normalized(value: str) -> str:
    return "".join(value.casefold().split())


def _random_perturbations(
    original_rect_px: tuple[int, int, int, int],
    virtual_desktop_rect_px: tuple[int, int, int, int],
    *,
    count: int,
    seed: int | None,
    min_scale: float,
    max_scale: float,
) -> list[WindowPerturbation]:
    """Generate reproducible, fully visible move/resize scenarios."""
    rng = random.Random(seed)
    original_width = original_rect_px[2] - original_rect_px[0]
    original_height = original_rect_px[3] - original_rect_px[1]
    desktop_left, desktop_top, desktop_right, desktop_bottom = virtual_desktop_rect_px
    desktop_width = desktop_right - desktop_left
    desktop_height = desktop_bottom - desktop_top
    if desktop_width < 640 or desktop_height < 480:
        raise ValueError("virtual desktop is too small for the window benchmark")
    scenarios = []
    for index in range(1, count + 1):
        scale = rng.uniform(min_scale, max_scale)
        width = min(desktop_width, max(640, round(original_width * scale)))
        height = min(desktop_height, max(480, round(original_height * scale)))
        left = rng.randint(desktop_left, desktop_right - width)
        top = rng.randint(desktop_top, desktop_bottom - height)
        rect = (left, top, left + width, top + height)
        scenarios.append(WindowPerturbation(index, round(scale, 4), rect))
    return scenarios


def _dispatch_safe_click(runtime, observation, plan: dict[str, Any], action_id: str) -> dict[str, Any]:
    command = ActionCommand(
        "native_ui_benchmark",
        action_id,
        observation.frame_id,
        "double_click",
        Point.from_dict(plan["point"]),
        permit="benchmark_safe_click",
        payload={"benchmark_no_scan": True},
    )
    return runtime.dispatch(command).to_dict()


def _execute_safe_click(runtime, observation, target: str, plan: dict[str, Any] | None, action_id: str) -> tuple[dict[str, Any], bool]:
    action: dict[str, Any] = {"target": target, "plan": plan}
    if plan is None:
        action["status"] = "not_executed_no_unique_target"
        return action, False
    try:
        action["receipt"] = _dispatch_safe_click(runtime, observation, plan, action_id)
        return action, True
    except (SafetyViolation, StaleActionError) as exc:
        # RuntimeV2 rejects these before native input is injected. They are
        # benchmark observations, not a reason to stop the remaining cases.
        action["status"] = "not_executed_safety_rejection"
        action["error"] = {"type": type(exc).__name__, "message": str(exc)}
        return action, False

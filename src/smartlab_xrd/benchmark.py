"""Non-scan SmartLab recognition and safe-click benchmark."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .artifacts.store import ArtifactStore
from .domain.models import ActionCommand, Point


DEFAULT_SAFE_TARGETS = ("General Measurement",)
_FORBIDDEN_TARGET_WORDS = frozenset({"run", "start", "stop", "ok", "cancel", "apply", "shutdown", "startup"})


def native_ui_benchmark(
    artifact_dir: Path,
    target_window: str,
    *,
    execute_safe_clicks: bool = False,
    safe_targets: tuple[str, ...] = DEFAULT_SAFE_TARGETS,
    runtime=None,
    uia=None,
    ocr=None,
) -> dict[str, Any]:
    """Benchmark recognition and, optionally, safe non-scan dialog opening.

    No scan command is ever constructed. The optional input path allows only
    an allowlisted target and dispatches a double-click with an explicit
    ``benchmark_no_scan`` marker.
    """
    if not safe_targets:
        raise ValueError("at least one safe benchmark target is required")
    for target in safe_targets:
        _validate_safe_target(target)
        if execute_safe_clicks and _normalized(target) not in {_normalized(item) for item in DEFAULT_SAFE_TARGETS}:
            raise ValueError(f"benchmark click target {target!r} is not allowlisted")
    if runtime is None or uia is None or ocr is None:
        raise ValueError("runtime, uia, and ocr are required")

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
            action: dict[str, Any] = {"target": target, "plan": plan}
            if plan is not None:
                command = ActionCommand(
                    "native_ui_benchmark",
                    f"benchmark_safe_click_{index:03d}",
                    before.frame_id,
                    "double_click",
                    Point.from_dict(plan["point"]),
                    permit="benchmark_safe_click",
                    payload={"benchmark_no_scan": True},
                )
                receipt = runtime.dispatch(command)
                action["receipt"] = receipt.to_dict()
                before = runtime.observe(target_window)
                inspection = uia.inspect(target_window)
                ocr_boxes = _recognize(ocr, Path(before.image))
            else:
                action["status"] = "not_executed_no_unique_target"
            report["actions"].append(action)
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

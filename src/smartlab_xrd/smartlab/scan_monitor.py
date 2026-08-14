from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..domain.errors import SafetyViolation
from ..domain.models import ActionCommand, Point
from .output_resolver import OutputResolver


@dataclass(frozen=True)
class CompletionDialog:
    message: str
    ok_rect_px: tuple[float, float, float, float]
    source: str
    evidence: dict[str, Any]


class ScanMonitor:
    """Wait for a finalized scan file and acknowledge only a completed scan.

    SmartLab can create the output file while Hardware Control still reports
    ``General Measurement running.``.  In native mode, the file is therefore
    necessary but not sufficient: the monitor also requires the explicit
    completion dialog and clicks only that dialog's enabled ``OK`` button.

    With no runtime/UIA dependencies the monitor retains the file-only mode
    used by the local simulator.
    """

    def __init__(
        self,
        *,
        runtime=None,
        uia=None,
        ocr=None,
        target_window: str = "SmartLab Studio",
        poll_interval: float = 0.5,
        stable_polls: int = 2,
        on_action=None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if poll_interval < 0:
            raise ValueError("scan-monitor poll interval must be non-negative")
        if stable_polls < 1:
            raise ValueError("scan-monitor stable_polls must be at least one")
        self.runtime = runtime
        self.uia = uia
        self.ocr = ocr
        self.target_window = target_window
        self.poll_interval = poll_interval
        self.stable_polls = stable_polls
        self.on_action = on_action
        self.clock = clock
        self.wall_clock = wall_clock
        self.sleep = sleep
        self._action_index = 0

    def wait_for_output(
        self,
        expected: Path,
        timeout: float = 30.0,
        *,
        run_id: str = "scan-monitor",
        phase: str = "scan",
    ) -> Path:
        if self.runtime is None or self.uia is None:
            output = OutputResolver.wait_for(expected, timeout)
            if output is None:
                raise TimeoutError(f"scan output not found: {expected}")
            return output

        started_at = self.wall_clock()
        deadline = self.clock() + timeout
        stable_signature: tuple[str, int, int] | None = None
        stable_count = 0
        stable_output: Path | None = None
        last_state = "output_pending"

        while self.clock() < deadline:
            found = OutputResolver.find(expected, started_at)
            if found is not None:
                signature = _file_signature(found)
                if signature == stable_signature:
                    stable_count += 1
                else:
                    stable_signature = signature
                    stable_count = 1
                if stable_count >= self.stable_polls:
                    stable_output = found
            else:
                stable_signature = None
                stable_count = 0
                stable_output = None

            if stable_output is not None:
                observation = self.runtime.observe(self.target_window)
                state, dialog = self._detect_dialog(observation)
                last_state = state
                if state == "stopped":
                    raise SafetyViolation(
                        f"SmartLab reported that the {phase} scan stopped; refusing to acknowledge it as complete"
                    )
                if state == "completed":
                    if dialog is None:
                        raise SafetyViolation(
                            "SmartLab completion was detected, but its unique enabled OK button could not be located"
                        )
                    self._acknowledge(run_id, phase, observation, dialog)
                    return stable_output

            self.sleep(self.poll_interval)

        raise TimeoutError(
            f"scan output did not reach an acknowledged SmartLab completion dialog: {expected} "
            f"(last_state={last_state})"
        )

    def _detect_dialog(self, observation) -> tuple[str, CompletionDialog | None]:
        controls = self._uia_controls()
        state, dialog = _detect_uia_completion(observation.capture_rect_px, controls)
        if state != "unknown":
            return state, dialog
        if self.ocr is None:
            return "unknown", None
        try:
            boxes = self.ocr.recognize(Path(observation.image), min_confidence=0.7)
        except TypeError:
            boxes = self.ocr.recognize(Path(observation.image))
        except RuntimeError:
            boxes = []
        return _detect_ocr_completion(observation.capture_rect_px, boxes, controls)

    def _acknowledge(self, run_id: str, phase: str, observation, dialog: CompletionDialog) -> None:
        point = _point_for_rect(observation.capture_rect_px, dialog.ok_rect_px)
        if point is None:
            raise SafetyViolation("SmartLab completion OK button is outside the captured frame")
        self._action_index += 1
        command = ActionCommand(
            run_id,
            f"{run_id}:{phase}:completion:{self._action_index:03d}",
            observation.frame_id,
            "click",
            point,
            permit="low_risk_ui_action",
            payload={
                "scan_completion_ack": True,
                "verified_completed": True,
                "phase": phase,
                "message": dialog.message,
                "locator_source": dialog.source,
            },
        )
        receipt = self.runtime.dispatch(command)
        record = {
            "step": self._action_index,
            "status": "ok",
            "plan": {
                "action": "click",
                "target": "scan_completion.ok",
                "point": point.to_dict(),
                "expected_effect": "Completed measurement dialog is acknowledged and closes",
                "confidence": 1.0,
                "locator_source": dialog.source,
                "completion_evidence": dialog.evidence,
            },
            "receipt": receipt.to_dict(),
            "verification": {
                "satisfied": True,
                "confidence": 1.0,
                "reason": "explicit SmartLab completed dialog was detected before OK was clicked",
            },
        }
        if self.on_action is not None:
            self.on_action(record)

    def _uia_controls(self) -> list[dict[str, Any]]:
        controls = self._inspect_uia(self.target_window)
        states = {_measurement_state(item.get("name")) for item in controls}
        if "running" in states or "stopped" in states or _has_completion_container(controls):
            return controls
        # Hardware Control and the final Rigaku message box may be separate
        # top-level UIA windows rather than descendants of the SmartLab root.
        # Exact title probes avoid broad desktop-wide button matching.
        for title in ("Hardware Control", "Rigaku SmartLab Studio II"):
            controls.extend(self._inspect_uia(title))
            states = {_measurement_state(item.get("name")) for item in controls}
            if "running" in states or "stopped" in states or _has_completion_container(controls):
                break
        return controls

    def _inspect_uia(self, target: str) -> list[dict[str, Any]]:
        try:
            result = self.uia.inspect(target)
        except Exception:
            return []
        controls = result.get("controls", []) if isinstance(result, dict) else []
        return [item for item in controls if isinstance(item, dict)]


def _detect_uia_completion(
    capture_rect: tuple[int, int, int, int],
    controls: list[dict[str, Any]],
) -> tuple[str, CompletionDialog | None]:
    stopped = next((item for item in controls if _measurement_state(item.get("name")) == "stopped"), None)
    if stopped is not None:
        return "stopped", None
    running = next((item for item in controls if _measurement_state(item.get("name")) == "running"), None)
    completed = next((item for item in controls if _measurement_state(item.get("name")) == "completed"), None)
    if completed is None:
        return ("running", None) if running is not None else ("unknown", None)

    message_rect = _rect(completed.get("rect_px"))
    if message_rect is None:
        return "completed", None
    containers = [
        item
        for item in controls
        if _control_type(item) in {"window", "dialog"}
        and (container_rect := _rect(item.get("rect_px"))) is not None
        and _contains(container_rect, message_rect)
    ]
    if not containers:
        return "completed", None
    container = min(containers, key=lambda item: _area(_rect(item["rect_px"])))
    container_rect = _rect(container["rect_px"])
    ok_buttons = [
        item
        for item in controls
        if item.get("enabled", False)
        and _control_type(item) == "button"
        and _normal(item.get("name")) == "ok"
        and (button_rect := _rect(item.get("rect_px"))) is not None
        and _contains(container_rect, button_rect)
        and _point_for_rect(capture_rect, button_rect) is not None
    ]
    if len(ok_buttons) != 1:
        return "completed", None
    ok_rect = _rect(ok_buttons[0]["rect_px"])
    return "completed", CompletionDialog(
        str(completed.get("name") or "General Measurement completed."),
        ok_rect,
        "uia",
        {"message_control": completed, "dialog_control": container, "ok_control": ok_buttons[0]},
    )


def _has_completion_container(controls: list[dict[str, Any]]) -> bool:
    messages = [
        _rect(item.get("rect_px"))
        for item in controls
        if _measurement_state(item.get("name")) == "completed"
    ]
    containers = [
        _rect(item.get("rect_px"))
        for item in controls
        if _control_type(item) in {"window", "dialog"}
    ]
    return any(
        message is not None and container is not None and _contains(container, message)
        for message in messages
        for container in containers
    )


def _detect_ocr_completion(capture_rect, boxes, controls) -> tuple[str, CompletionDialog | None]:
    stopped = next((box for box in boxes if _measurement_state(getattr(box, "text", "")) == "stopped"), None)
    if stopped is not None:
        return "stopped", None
    running = next((box for box in boxes if _measurement_state(getattr(box, "text", "")) == "running"), None)
    completed = next((box for box in boxes if _measurement_state(getattr(box, "text", "")) == "completed"), None)
    if completed is None:
        return ("running", None) if running is not None else ("unknown", None)

    left, top, _, _ = capture_rect
    message_rect = tuple(float(value) for value in completed.bbox_px)
    message_screen_rect = (
        message_rect[0] + left,
        message_rect[1] + top,
        message_rect[2] + left,
        message_rect[3] + top,
    )
    uia_ok = [
        item
        for item in controls
        if item.get("enabled", False)
        and _control_type(item) == "button"
        and _normal(item.get("name")) == "ok"
        and (button_rect := _rect(item.get("rect_px"))) is not None
        and _is_plausible_ok(message_screen_rect, button_rect)
    ]
    if len(uia_ok) == 1:
        ok_rect = _rect(uia_ok[0]["rect_px"])
        return "completed", CompletionDialog(
            completed.text,
            ok_rect,
            "rapidocr+uia",
            {"message": completed.to_dict(), "ok_control": uia_ok[0]},
        )

    ocr_ok = [box for box in boxes if _normal(getattr(box, "text", "")) == "ok"]
    plausible = [box for box in ocr_ok if _is_plausible_ok(message_rect, tuple(box.bbox_px))]
    if len(plausible) != 1:
        return "completed", None
    ok = plausible[0]
    ok_screen_rect = tuple(float(value) for value in ok.bbox_px)
    ok_screen_rect = (
        ok_screen_rect[0] + left,
        ok_screen_rect[1] + top,
        ok_screen_rect[2] + left,
        ok_screen_rect[3] + top,
    )
    return "completed", CompletionDialog(
        completed.text,
        ok_screen_rect,
        "rapidocr",
        {"message": completed.to_dict(), "ok": ok.to_dict()},
    )


def _measurement_state(value: Any) -> str:
    normalized = re.sub(r"[^a-z]", "", str(value or "").casefold())
    if normalized in {"generalmeasurementstopped", "measurementstopped"}:
        return "stopped"
    if normalized in {"generalmeasurementrunning", "measurementrunning"}:
        return "running"
    if normalized in {
        "generalmeasurementcomplete",
        "generalmeasurementcompleted",
        "measurementcomplete",
        "measurementcompleted",
    }:
        return "completed"
    return "unknown"


def _file_signature(path: Path) -> tuple[str, int, int]:
    stat = path.stat()
    return str(path.resolve()), stat.st_size, stat.st_mtime_ns


def _normal(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().casefold())


def _control_type(item: dict[str, Any]) -> str:
    return _normal(item.get("control_type")).removesuffix("control")


def _rect(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return None
    try:
        rect = tuple(float(item) for item in value)
    except (TypeError, ValueError):
        return None
    return rect if rect[2] > rect[0] and rect[3] > rect[1] else None


def _contains(outer, inner) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _area(rect) -> float:
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _is_plausible_ok(message_rect, button_rect) -> bool:
    message_x = (message_rect[0] + message_rect[2]) / 2
    button_x = (button_rect[0] + button_rect[2]) / 2
    vertical_gap = button_rect[1] - message_rect[3]
    return -10 <= vertical_gap <= 220 and abs(button_x - message_x) <= 260


def _point_for_rect(capture_rect, rect) -> Point | None:
    capture_left, capture_top, capture_right, capture_bottom = capture_rect
    width, height = capture_right - capture_left, capture_bottom - capture_top
    if width <= 0 or height <= 0:
        return None
    x = ((rect[0] + rect[2]) / 2 - capture_left) / width
    y = ((rect[1] + rect[3]) / 2 - capture_top) / height
    if not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return Point("frame_norm", x, y)

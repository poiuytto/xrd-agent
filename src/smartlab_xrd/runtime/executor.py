from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Any, Callable

from ..domain.errors import SafetyViolation, StaleActionError
from ..domain.models import ActionCommand, ActionReceipt, Observation
from .capture import CaptureProvider
from .leases import ActionLease
from .windows import WindowFocusManager, WindowProvider


class RuntimeBackend:
    """Input seam. A real Windows backend can implement click/type/key events here."""

    def execute(self, command: ActionCommand, point_px: tuple[int, int] | None, *, guard: Callable[[], None] | None = None) -> None:
        raise NotImplementedError


class DryRunBackend(RuntimeBackend):
    def __init__(self) -> None:
        self.commands: list[dict[str, Any]] = []

    def execute(self, command: ActionCommand, point_px: tuple[int, int] | None, *, guard: Callable[[], None] | None = None) -> None:
        if guard is not None:
            guard()
        self.commands.append({"action_id": command.action_id, "type": command.type, "point_px": point_px, "payload": command.payload})


class RuntimeV2:
    def __init__(self, capture: CaptureProvider, windows: WindowProvider, backend: RuntimeBackend | None = None, *, allowed_region: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0), max_occlusion: float = 0.0, default_target: str = "smartlab", post_action_delay: float = 0.0, focus_target: Callable[[str], bool] | None = None, focus_manager: WindowFocusManager | None = None) -> None:
        self.capture = capture
        self.windows = windows
        self.backend = backend or DryRunBackend()
        self.allowed_region = allowed_region
        self.max_occlusion = max_occlusion
        self.default_target = default_target
        if post_action_delay < 0:
            raise ValueError("post_action_delay must be non-negative")
        self.post_action_delay = post_action_delay
        self.focus_target = focus_target
        self.focus_manager = focus_manager
        self.lease = ActionLease()
        self._receipts: dict[str, ActionReceipt] = {}
        self._lock = threading.Lock()
        self._current_observation: Observation | None = None

    def observe(self, target: str | None = None) -> Observation:
        if target is None:
            target = self._current_observation.target if self._current_observation is not None else self.default_target
        focus_lease = self.focus_manager.borrow(target) if self.focus_manager is not None else None
        try:
            if focus_lease is not None:
                focus_lease.ensure()
            self._current_observation = self.capture.observe(target)
            return self._current_observation
        finally:
            if focus_lease is not None:
                focus_lease.restore()

    def dispatch(self, command: ActionCommand) -> ActionReceipt:
        with self._lock:
            existing = self._receipts.get(command.action_id)
            if existing:
                if existing.evidence.get("command") != command.to_dict():
                    raise SafetyViolation(f"action_id {command.action_id!r} was reused with a different command")
                return ActionReceipt(**{**existing.to_dict(), "status": "duplicate"})
        with self.lease.acquire():
            before = self._current_observation or self.observe()
            focus_lease = self.focus_manager.borrow(before.target) if self.focus_manager is not None else None
            try:
                if focus_lease is not None:
                    focus_lease.ensure()
                live_window = self.windows.locate(before.target)
                if not live_window.foreground and self.focus_target is not None:
                    try:
                        if self.focus_target(before.target):
                            live_window = self.windows.locate(before.target)
                    except Exception:
                        pass
                if (live_window.handle, live_window.rect_px) != (before.window_handle, before.window_rect_px):
                    raise StaleActionError(f"target window {before.target!r} moved or resized since the planning frame")
                if not live_window.foreground:
                    raise SafetyViolation(f"target window {before.target!r} could not acquire foreground status for input")
                if live_window.occlusion_ratio > self.max_occlusion:
                    raise SafetyViolation("SmartLab became occluded after observation")
                if not before.foreground or before.occlusion_ratio != live_window.occlusion_ratio or before.window_title != live_window.title:
                    before = replace(
                        before,
                        foreground=live_window.foreground,
                        occlusion_ratio=live_window.occlusion_ratio,
                        window_title=live_window.title,
                    )
                self._validate(command, before)
                point_px = self._to_screen_point(command.point, before)

                def guard_input() -> None:
                    if focus_lease is not None and not focus_lease.ensure():
                        raise SafetyViolation(
                            f"target window {before.target!r} could not acquire foreground status immediately before input"
                        )
                    guarded_window = self.windows.locate(before.target)
                    if (guarded_window.handle, guarded_window.rect_px) != (before.window_handle, before.window_rect_px):
                        raise StaleActionError(
                            f"target window {before.target!r} moved or resized immediately before input"
                        )
                    if not guarded_window.foreground or guarded_window.occlusion_ratio > self.max_occlusion:
                        raise SafetyViolation(
                            f"target window {before.target!r} lost safe foreground status immediately before input"
                        )

                self.backend.execute(command, point_px, guard=guard_input)
                if focus_lease is not None:
                    # The input is complete. Return focus while SmartLab settles,
                    # then borrow it again only for the evidence frame.
                    focus_lease.restore()
                if self.post_action_delay:
                    time.sleep(self.post_action_delay)
                if focus_lease is not None:
                    if not focus_lease.ensure():
                        raise SafetyViolation(
                            f"target window {before.target!r} could not acquire foreground status for evidence capture"
                        )
                evidence_window = self.windows.locate(before.target)
                if not evidence_window.foreground:
                    raise SafetyViolation(
                        f"target window {before.target!r} lost foreground status before evidence capture"
                    )
                if evidence_window.occlusion_ratio > self.max_occlusion:
                    raise SafetyViolation("SmartLab became occluded before evidence capture")
                after = self.capture.observe(before.target)
                if not after.foreground or after.occlusion_ratio > self.max_occlusion:
                    raise SafetyViolation("SmartLab evidence frame was not captured from a safe foreground state")
                self._current_observation = after
                receipt = ActionReceipt(
                    action_id=command.action_id,
                    status="ok",
                    before_frame_id=before.frame_id,
                    after_frame_id=after.frame_id,
                    actual_point_px=point_px,
                    evidence={"before": before.to_dict(), "after": after.to_dict(), "command": command.to_dict()},
                )
                with self._lock:
                    self._receipts[command.action_id] = receipt
                return receipt
            finally:
                if focus_lease is not None:
                    focus_lease.restore()

    def _validate(self, command: ActionCommand, observation: Observation) -> None:
        if command.expected_frame_id != observation.frame_id:
            raise StaleActionError(f"expected frame {command.expected_frame_id}, current frame is {observation.frame_id}")
        if not observation.foreground:
            raise SafetyViolation(f"target window {observation.target!r} is not foreground")
        if observation.occlusion_ratio > self.max_occlusion:
            raise SafetyViolation(f"target window {observation.target!r} is occluded; refusing GUI input")
        if command.type not in {"click", "double_click", "type_text", "press", "hotkey"}:
            raise SafetyViolation(f"unsupported action type: {command.type}")
        if command.type in {"click", "double_click"} and command.point is None:
            raise SafetyViolation("point is required for click actions")
        if command.permit in {"high_risk_ui_action", "run_scan"} and command.payload.get("authorized") is not True:
            raise SafetyViolation(f"{command.permit} requires explicit authorization")
        if command.permit == "run_scan" and command.payload.get("verified") is not True:
            raise SafetyViolation("run_scan requires an explicitly verified configuration")

    def _to_screen_point(self, point, observation: Observation) -> tuple[int, int] | None:
        if point is None:
            return None
        left, top, right, bottom = observation.capture_rect_px
        rx, ry, rw, rh = self.allowed_region
        if not (rx <= point.x <= rx + rw and ry <= point.y <= ry + rh):
            raise SafetyViolation("point is outside the permitted frame region")
        return (round(left + point.x * (right - left)), round(top + point.y * (bottom - top)))

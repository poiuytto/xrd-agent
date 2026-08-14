from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class UIAElement:
    name: str
    control_type: str
    automation_id: str
    rect_px: tuple[int, int, int, int]
    enabled: bool
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "control_type": self.control_type,
            "automation_id": self.automation_id,
            "rect_px": self.rect_px,
            "enabled": self.enabled,
            "confidence": self.confidence,
        }


class UIAutomationProbe:
    """Optional pywinauto UIA adapter used only for semantic discovery.

    The probe never sends input. Callers turn a discovered rectangle into a
    frame-bound RuntimeV2 command so all existing safety checks still apply.
    """

    def __init__(self, *, backend: str = "uia", max_controls: int = 2000) -> None:
        self.backend = backend
        self.max_controls = max_controls
        self._desktop = None
        self.error: str | None = None

    @property
    def available(self) -> bool:
        self._load()
        return self._desktop is not None

    def inspect(self, target: str) -> dict[str, Any]:
        window = self._find_window(target)
        if window is None:
            return {"target": target, "available": self.available, "controls": [], "error": self.error}
        # Include the top-level window itself. Modal dialogs are often separate
        # UIA roots, and callers need that rectangle to scope duplicate labels
        # such as the General Measurement and completion-dialog OK buttons.
        controls = [self._describe(window), *[self._describe(control) for control in self._controls(window)]]
        return {"target": target, "available": True, "controls": [item.to_dict() for item in controls if item]}

    def focus(self, target: str) -> bool:
        """Best-effortly bring the target window to the foreground through UIA."""
        window = self._find_window(target)
        if window is None:
            return False
        try:
            window.set_focus()
            return True
        except Exception as exc:
            self.error = f"UIA could not focus target window: {exc}"
            return False

    def locate(self, target: str, labels: tuple[str, ...], *, control_types: tuple[str, ...] = ()) -> UIAElement | None:
        window = self._find_window(target)
        if window is None:
            return None
        normalized_labels = tuple(_normalize(label) for label in labels if label.strip())
        normalized_types = {_normalize_control_type(value) for value in control_types}
        best: UIAElement | None = None
        for control in self._controls(window):
            element = self._describe(control)
            if element is None or not element.enabled:
                continue
            if normalized_types and _normalize_control_type(element.control_type) not in normalized_types:
                continue
            score = _label_score(element, normalized_labels)
            if score <= 0:
                continue
            candidate = UIAElement(**{**element.to_dict(), "confidence": score})
            if best is None or candidate.confidence > best.confidence:
                best = candidate
        return best

    def _load(self) -> None:
        if self._desktop is not None or self.error is not None:
            return
        if os.name != "nt":
            self.error = "UI Automation is available only on Windows"
            return
        try:
            from pywinauto import Desktop

            self._desktop = Desktop(backend=self.backend)
        except Exception as exc:  # optional dependency or COM initialization
            self.error = f"pywinauto UIA unavailable: {exc}"

    def _find_window(self, target: str):
        self._load()
        if self._desktop is None:
            return None
        needle = (target or "").casefold()
        try:
            windows = self._desktop.windows()
        except Exception as exc:
            self.error = f"UIA window enumeration failed: {exc}"
            return None
        for window in windows:
            try:
                title = str(window.element_info.name or "")
            except Exception:
                continue
            if not needle or needle in title.casefold():
                return window
        self.error = f"UIA target window not found: {target}"
        return None

    def _controls(self, window):
        try:
            descendants = list(window.descendants())
        except Exception as exc:
            self.error = f"UIA control enumeration failed: {exc}"
            descendants = []
        return descendants[: self.max_controls]

    @staticmethod
    def _describe(control) -> UIAElement | None:
        try:
            info = control.element_info
            name = str(getattr(info, "name", "") or "")
            control_type = str(getattr(info, "control_type", "") or "")
            automation_id = str(getattr(info, "automation_id", "") or "")
            rect = control.rectangle()
            rect_px = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
            enabled = bool(control.is_enabled())
        except Exception:
            return None
        if rect_px[2] <= rect_px[0] or rect_px[3] <= rect_px[1]:
            return None
        return UIAElement(name, control_type, automation_id, rect_px, enabled, 0.0)


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().casefold())


def _normalize_control_type(value: str) -> str:
    return _normalize(value).removesuffix("control")


def _label_score(element: UIAElement, labels: tuple[str, ...]) -> float:
    candidates = (_normalize(element.name), _normalize(element.automation_id))
    for label in labels:
        if not label:
            continue
        if label in candidates:
            return 0.99
        if any(label in candidate for candidate in candidates if candidate):
            return 0.92
    return 0.0

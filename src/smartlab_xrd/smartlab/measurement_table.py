from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.errors import SafetyViolation
from ..domain.models import ActionCommand, Observation, Point, ScanParameters


_FIELDS = ("start", "stop", "step", "speed")
_FIELD_LABELS = {
    "start": ("Start", "Start, °", "Start °"),
    "stop": ("Stop", "Stop, °", "Stop °"),
    "step": ("Step", "Step, °", "Step °"),
    "speed": ("Speed", "Speed, °/min", "Speed °/min"),
}
# Measured from the visible General Measurement dialog in a maximized
# SmartLab Studio window. The coordinates are normalized to the captured
# frame, so they remain valid across DPI and display resolutions. This covers
# the table headers and the editable first row, not the unrelated toolbar.
_MEASUREMENT_TABLE_REGION = (0.18, 0.32, 0.51, 0.645)
# The Scan mode dropdown is read separately during configuration verification;
# it is intentionally outside the dense table region above.
_SCAN_MODE_REGION = (0.62, 0.19, 0.81, 0.26)


@dataclass(frozen=True)
class MeasurementField:
    name: str
    point: Point
    source: str
    evidence: dict[str, Any]


class SmartLabMeasurementTable:
    """Resolve and edit SmartLab's first measurement-condition row.

    The module is intentionally narrow: callers supply scan parameters and it
    performs only reversible, low-risk text editing. UI Automation named edit
    controls take priority; RapidOCR resolves the *currently displayed* cell
    when SmartLab exposes the grid as an inaccessible custom control.
    """

    def __init__(self, runtime, uia, ocr, *, target_window: str = "SmartLab Studio", on_action=None) -> None:
        self.runtime = runtime
        self.uia = uia
        self.ocr = ocr
        self.target_window = target_window
        self.on_action = on_action
        self._action_index = 0

    def write_parameters(self, *, run_id: str, params: ScanParameters) -> dict[str, Any]:
        """Write Start, Stop, Step, and Speed via click → Ctrl+A → text → Enter."""
        values = {
            "start": f"{params.start:.4f}",
            "stop": f"{params.stop:.4f}",
            "step": f"{params.step:.4f}",
            "speed": f"{params.speed:.1f}",
        }
        sources: dict[str, str] = {}
        locations: dict[str, dict[str, Any]] = {}
        actions: list[dict[str, Any]] = []
        before, fields = self.locate_visible_fields()
        for name in _FIELDS:
            field = fields[name]
            sources[name] = field.source
            locations[name] = {"point": field.point.to_dict(), "source": field.source, "evidence": field.evidence}
            actions.extend(self._replace_field(run_id, before, field, values[name]))
            before = self.runtime.observe(self.target_window)
        return {"status": "configured", "source": sources, "locations": locations, "actions": actions}

    def locate_visible_fields(self) -> tuple[Observation, dict[str, MeasurementField]]:
        """Read-only preflight: require the first measurement row before editing it."""
        observation = self.runtime.observe(self.target_window)
        fields = {name: self.locate_field(observation, name) for name in _FIELDS}
        return observation, fields

    def locate_field(self, observation: Observation, name: str) -> MeasurementField:
        if name not in _FIELDS:
            raise ValueError(f"unsupported SmartLab measurement field: {name}")
        labels = _FIELD_LABELS[name]
        control = self._uia_field(name)
        if control is not None:
            point = self._screen_center_to_point(control.rect_px, observation)
            if point is not None:
                return MeasurementField(name, point, "uia", control.to_dict())

        boxes = self._recognize_table(observation)
        field_box = self._ocr_value_box(boxes, name)
        if field_box is not None:
            point = self._ocr_center_to_point(field_box.bbox_px, observation)
            return MeasurementField(name, point, "rapidocr", field_box.to_dict())
        raise SafetyViolation(
            f"SmartLab measurement field {name!r} is unavailable through UIA or RapidOCR. "
            "Open General Measurement and keep its first measurement row visible."
        )

    def verify_parameters(self, params: ScanParameters) -> dict[str, Any]:
        """Read the visible row through OCR and compare it with the requested scan.

        UIA often exposes this particular SmartLab grid only as a generic
        custom control, so values are deliberately read from OCR even when
        UIA was used to locate editable cells.
        """
        observation = self.runtime.observe(self.target_window)
        boxes = self._recognize_table(observation)
        scan_mode_boxes = self._recognize_region(observation, _SCAN_MODE_REGION)
        expected = {
            "start": params.start,
            "stop": params.stop,
            "step": params.step,
            "speed": params.speed,
        }
        values: dict[str, float] = {}
        sources: dict[str, str] = {}
        missing: list[str] = []
        for name, requested in expected.items():
            control = self._uia_field(name)
            value = _uia_number(control.name) if control is not None else None
            if value is not None:
                sources[name] = "uia"
            else:
                box = self._ocr_value_box(boxes, name)
                if box is None:
                    missing.append(name)
                    continue
                try:
                    value = float(box.text)
                except ValueError:
                    missing.append(name)
                    continue
                sources[name] = "rapidocr"
            values[name] = value
            if abs(value - requested) > _tolerance(name):
                missing.append(name)
        if params.scan_mode != "1D_scan":
            missing.append("scan_mode")
        elif not any(_normal_text(box.text) in {"1dscan", "1dscanmode"} for box in scan_mode_boxes):
            missing.append("scan_mode=1D(scan)")
        else:
            sources["scan_mode"] = "rapidocr"
        return {
            "verified": not missing,
            "source": sources,
            "values": values,
            "missing": missing,
            "observation": observation.to_dict(),
        }

    def _recognize_table(self, observation: Observation):
        return self._recognize_region(observation, _MEASUREMENT_TABLE_REGION)

    def _recognize_region(self, observation: Observation, region_norm: tuple[float, float, float, float]):
        image = Path(observation.image)
        try:
            recognize_region = getattr(self.ocr, "recognize_region", None)
            if callable(recognize_region):
                return recognize_region(image, region_norm, scale=3)
            return self.ocr.recognize(image)
        except RuntimeError:
            return []

    def _replace_field(self, run_id: str, before: Observation, field: MeasurementField, value: str) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        current = before
        for action, payload, point, expected in (
            ("click", {}, field.point, f"{field.name} cell receives focus"),
            ("hotkey", {"keys": ["ctrl", "a"]}, None, f"{field.name} value is selected"),
            ("type_text", {"text": value}, None, f"{field.name} contains {value}"),
            ("press", {"key": "enter"}, None, f"{field.name} edit is committed"),
        ):
            self._action_index += 1
            plan = {
                "action": action,
                "target": f"measurement_row_1.{field.name}",
                "expected_effect": expected,
                "confidence": 1.0,
                "locator_source": field.source,
            }
            if point is not None:
                plan["point"] = point.to_dict()
            plan.update(payload)
            command = ActionCommand(
                run_id,
                f"{run_id}:measurement:{field.name}:{self._action_index:03d}",
                current.frame_id,
                action,
                point,
                permit="low_risk_ui_action",
                payload=payload,
            )
            receipt = self.runtime.dispatch(command)
            record = {
                "step": self._action_index,
                "status": "ok",
                "plan": plan,
                "receipt": receipt.to_dict(),
                "verification": {
                    "satisfied": True,
                    "confidence": 1.0,
                    "reason": "deterministic UIA/OCR-guided measurement-table action dispatched",
                },
            }
            actions.append(record)
            if self.on_action is not None:
                self.on_action(record)
            after = receipt.evidence.get("after") if isinstance(receipt.evidence, dict) else None
            current = Observation.from_dict(after) if isinstance(after, dict) else self.runtime.observe(self.target_window)
        return actions

    def _ocr_value_box(self, boxes, name: str):
        headers = [box for box in boxes if _matches_header(box.text, name)]
        values = [box for box in boxes if _looks_numeric(box.text)]
        if not headers or not values:
            return None
        header = max(headers, key=lambda box: box.confidence)
        header_x = _center_x(header.bbox_px)
        header_bottom = header.bbox_px[3]
        maximum_row_offset = max(80.0, min(300.0, (header.bbox_px[3] - header.bbox_px[1]) * 10))
        candidates = [
            box
            for box in values
            if (
                0 < _center_y(box.bbox_px) - header_bottom <= maximum_row_offset
                and abs(_center_x(box.bbox_px) - header_x) <= 90
            )
        ]
        if not candidates:
            return None
        # Keep only the first visible value row before comparing columns. A
        # tiny OCR box-height difference must not make Stop select the Step
        # value, while an exact horizontal match in a later row must not make
        # Start select its default value from row 3 or below.
        row_offsets = {id(box): _center_y(box.bbox_px) - header_bottom for box in candidates}
        first_row_limit = min(row_offsets.values()) + max(5.0, header.bbox_px[3] - header.bbox_px[1])
        first_row = [box for box in candidates if row_offsets[id(box)] <= first_row_limit]
        return min(first_row, key=lambda box: (abs(_center_x(box.bbox_px) - header_x), row_offsets[id(box)]))

    def _uia_field(self, name: str):
        control_types = ("Edit", "DataItem", "TableItem", "Custom")
        control = self.uia.locate(
            self.target_window,
            (f"Scan{name.capitalize()}",),
            control_types=control_types,
        )
        if control is not None:
            return control
        return self.uia.locate(self.target_window, _FIELD_LABELS[name], control_types=control_types)

    @staticmethod
    def _screen_center_to_point(rect_px: tuple[int, int, int, int], observation: Observation) -> Point | None:
        left, top, right, bottom = observation.capture_rect_px
        x = ((rect_px[0] + rect_px[2]) / 2 - left) / max(1, right - left)
        y = ((rect_px[1] + rect_px[3]) / 2 - top) / max(1, bottom - top)
        if not (0 <= x <= 1 and 0 <= y <= 1):
            return None
        return Point("frame_norm", x, y)

    @staticmethod
    def _ocr_center_to_point(bbox_px: tuple[float, float, float, float], observation: Observation) -> Point:
        width = max(1, observation.capture_rect_px[2] - observation.capture_rect_px[0])
        height = max(1, observation.capture_rect_px[3] - observation.capture_rect_px[1])
        return Point("frame_norm", _center_x(bbox_px) / width, _center_y(bbox_px) / height)


def _matches_header(text: str, name: str) -> bool:
    normalized = _normal_text(text)
    # SmartLab's narrow Start column is occasionally read as ``Star`` by
    # RapidOCR. Do not use a generic prefix here: the nearby Energy mode
    # value ``Standard`` would then become a false Start header.
    if name == "start":
        return normalized in {"start", "star"}
    return normalized.startswith(name)


def _normal_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _looks_numeric(text: str) -> bool:
    return bool(re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text.strip()))


def _uia_number(name: str) -> float | None:
    match = re.match(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s*,|\s|$)", str(name))
    if match is None:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _tolerance(name: str) -> float:
    return 0.051 if name == "speed" else 0.00051


def _center_x(bbox: tuple[float, float, float, float]) -> float:
    return (bbox[0] + bbox[2]) / 2


def _center_y(bbox: tuple[float, float, float, float]) -> float:
    return (bbox[1] + bbox[3]) / 2

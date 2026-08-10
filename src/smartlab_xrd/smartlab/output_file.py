from __future__ import annotations

import re
import tempfile
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ..domain.errors import SafetyViolation
from ..domain.models import ActionCommand, Point


class SmartLabOutputFile:
    """Set and verify General Measurement's visible ``File name`` field.

    SmartLab does not expose the field consistently through UIA. RapidOCR
    anchors the edit target to the *current displayed path*, which is safer
    than guessing a fixed screen coordinate.
    """

    def __init__(self, runtime, ocr, *, uia=None, target_window: str = "SmartLab Studio", on_action=None) -> None:
        self.runtime = runtime
        self.ocr = ocr
        self.uia = uia
        self.target_window = target_window
        self.on_action = on_action
        self._action_index = 0

    def write(self, *, run_id: str, output_file: Path) -> dict[str, Any]:
        output_file = output_file.resolve()
        before = self.runtime.observe(self.target_window)
        located = self._locate_uia_path(before)
        if located is None:
            point, evidence = self._locate_visible_path(before)
            source = "rapidocr"
        else:
            point, evidence = located
            source = "uia"
        records = []
        current = before
        for action, payload, point_for_action, expected in (
            ("click", {}, point, "File name field receives focus"),
            ("hotkey", {"keys": ["ctrl", "a"]}, None, "File name value is selected"),
            ("type_text", {"text": str(output_file)}, None, f"File name contains {output_file.name}"),
            ("press", {"key": "enter"}, None, "File name edit is committed"),
        ):
            self._action_index += 1
            command = ActionCommand(
                run_id,
                f"{run_id}:output_file:{self._action_index:03d}",
                current.frame_id,
                action,
                point_for_action,
                permit="low_risk_ui_action",
                payload=payload,
            )
            receipt = self.runtime.dispatch(command)
            plan = {
                "action": action,
                "target": "general_measurement.file_name",
                "expected_effect": expected,
                "confidence": 1.0,
                "locator_source": source,
            }
            if point_for_action is not None:
                plan["point"] = point_for_action.to_dict()
            plan.update(payload)
            record = {
                "step": self._action_index,
                "status": "ok",
                "plan": plan,
                "receipt": receipt.to_dict(),
                "verification": {
                    "satisfied": True,
                    "confidence": 1.0,
                    "reason": f"deterministic {source.upper()}-guided output-file action dispatched",
                },
            }
            records.append(record)
            if self.on_action is not None:
                self.on_action(record)
            current = self.runtime.observe(self.target_window)

        verified, readback = self._verify_uia_path(output_file)
        if not verified:
            verified, readback = self._verify_visible_path(current, output_file)
        if not verified:
            verified, readback = self._verify_uia_field_crop(current, output_file)
        if not verified:
            raise SafetyViolation(
                f"SmartLab File name readback did not contain {output_file.name!r}; refusing Run. "
                f"Observed: {readback!r}"
            )
        return {
            "verified": True,
            "source": source,
            "point": point.to_dict(),
            "evidence": evidence,
            "output_file": str(output_file),
            "readback": readback,
            "actions": records,
        }

    def _locate_visible_path(self, observation):
        boxes = self._recognize(observation)
        label = next((box for box in boxes if _is_file_name_label(box.text)), None)
        if label is None:
            raise SafetyViolation("SmartLab File name field is not visible through RapidOCR; refusing to change the output path")
        candidates = [
            box
            for box in boxes
            if box.bbox_px[0] >= label.bbox_px[2]
            and abs(_center_y(box.bbox_px) - _center_y(label.bbox_px)) <= 24
            and _looks_like_path(box.text)
            and box.confidence >= 0.85
        ]
        if not candidates:
            raise SafetyViolation("SmartLab File name field has no visible existing path; refusing to change the output path")
        path_box = max(candidates, key=lambda box: box.confidence)
        width = max(1, observation.capture_rect_px[2] - observation.capture_rect_px[0])
        height = max(1, observation.capture_rect_px[3] - observation.capture_rect_px[1])
        point = Point("frame_norm", _center_x(path_box.bbox_px) / width, _center_y(path_box.bbox_px) / height)
        return point, {"label": label.to_dict(), "path": path_box.to_dict()}

    def _verify_visible_path(self, observation, expected: Path) -> tuple[bool, str | None]:
        boxes = self._recognize(observation)
        label = next((box for box in boxes if _is_file_name_label(box.text)), None)
        if label is None:
            return False, None
        candidates = [
            box.text
            for box in boxes
            if box.bbox_px[0] >= label.bbox_px[2]
            and abs(_center_y(box.bbox_px) - _center_y(label.bbox_px)) <= 24
            and _looks_like_path(box.text)
            and box.confidence >= 0.85
        ]
        expected_name = expected.name.casefold()
        match = next((text for text in candidates if expected_name in text.casefold()), None)
        return match is not None, match

    def _recognize(self, observation):
        return self._recognize_path(Path(observation.image), min_confidence=0.5)

    def _recognize_path(self, image: Path, *, min_confidence: float):
        try:
            # A label is only an anchor.  Permit a slightly weaker label only
            # when the same row contains a high-confidence existing .rasx path.
            try:
                return self.ocr.recognize(image, min_confidence=min_confidence)
            except TypeError:  # Small test doubles and third-party adapters.
                return self.ocr.recognize(image)
        except RuntimeError as exc:
            raise SafetyViolation("RapidOCR is unavailable; cannot safely set SmartLab File name") from exc

    def _locate_uia_path(self, observation):
        controls = self._uia_controls()
        candidates = [item for item in controls if _is_uia_path_control(item)]
        if not candidates:
            return None
        control = max(candidates, key=lambda item: float(item.get("confidence", 0.0)))
        point = _point_for_rect(observation.capture_rect_px, control["rect_px"])
        if point is None:
            return None
        return point, {"control": control}

    def _verify_uia_path(self, expected: Path) -> tuple[bool, str | None]:
        expected_name = expected.name.casefold()
        for control in self._uia_controls():
            text = str(control.get("name") or "")
            if expected_name in text.casefold() and _is_uia_path_control(control):
                return True, text
        return False, None

    def _verify_uia_field_crop(self, observation, expected: Path) -> tuple[bool, str | None]:
        """Read a textless UIA Edit by OCRing only its enlarged screen region."""
        control = next((item for item in self._uia_controls() if _is_uia_path_control(item)), None)
        if control is None:
            return False, None
        crop = _upscaled_control_crop(
            Path(observation.image),
            observation.capture_rect_px,
            control["rect_px"],
        )
        if crop is None:
            return False, None
        try:
            boxes = self._recognize_path(crop, min_confidence=0.85)
        finally:
            crop.unlink(missing_ok=True)
        expected_name = expected.name.casefold()
        match = next((box.text for box in boxes if expected_name in box.text.casefold()), None)
        return match is not None, match

    def _uia_controls(self) -> list[dict[str, Any]]:
        if self.uia is None:
            return []
        try:
            result = self.uia.inspect(self.target_window)
        except Exception:
            return []
        controls = result.get("controls", []) if isinstance(result, dict) else []
        return [item for item in controls if isinstance(item, dict)]


def _normal(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.casefold())


def _is_file_name_label(text: str) -> bool:
    normalized = _normal(text)
    return normalized == "filename" or (
        normalized.startswith("file")
        and SequenceMatcher(a=normalized, b="filename").ratio() >= 0.75
    )


def _looks_like_path(text: str) -> bool:
    value = text.strip()
    return ("\\" in value or "/" in value) and ".rasx" in value.casefold()


def _center_x(bbox: tuple[float, float, float, float]) -> float:
    return (bbox[0] + bbox[2]) / 2


def _center_y(bbox: tuple[float, float, float, float]) -> float:
    return (bbox[1] + bbox[3]) / 2


def _is_uia_path_control(control: dict[str, Any]) -> bool:
    if not control.get("enabled", False):
        return False
    rect = control.get("rect_px")
    if not isinstance(rect, (tuple, list)) or len(rect) != 4:
        return False
    name = str(control.get("name") or "")
    automation_id = _normal(str(control.get("automation_id") or ""))
    control_type = _normal(str(control.get("control_type") or ""))
    if _looks_like_path(name):
        return control_type in {"edit", "combobox", "custom"}
    return control_type in {"edit", "combobox"} and "filename" in automation_id


def _point_for_rect(capture_rect: tuple[int, int, int, int], rect: tuple[int, int, int, int] | list[int]) -> Point | None:
    left, top, right, bottom = (float(value) for value in rect)
    capture_left, capture_top, capture_right, capture_bottom = capture_rect
    width, height = capture_right - capture_left, capture_bottom - capture_top
    if width <= 0 or height <= 0 or right <= left or bottom <= top:
        return None
    x = (left + right) / 2 - capture_left
    y = (top + bottom) / 2 - capture_top
    if not (0 <= x <= width and 0 <= y <= height):
        return None
    return Point("frame_norm", x / width, y / height)


def _upscaled_control_crop(
    image_path: Path,
    capture_rect: tuple[int, int, int, int],
    rect: tuple[int, int, int, int] | list[int],
) -> Path | None:
    """Return a temporary 3x crop of a UIA control, in screenshot coordinates."""
    try:
        from PIL import Image

        capture_left, capture_top, _, _ = capture_rect
        left, top, right, bottom = (int(value) for value in rect)
        padding_x, padding_y = 12, 6
        with Image.open(image_path) as image:
            crop_left = max(0, left - capture_left - padding_x)
            crop_top = max(0, top - capture_top - padding_y)
            crop_right = min(image.width, right - capture_left + padding_x)
            crop_bottom = min(image.height, bottom - capture_top + padding_y)
            if crop_right <= crop_left or crop_bottom <= crop_top:
                return None
            crop = image.crop((crop_left, crop_top, crop_right, crop_bottom))
            enlarged = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
        with tempfile.NamedTemporaryFile(prefix="smartlab-file-name-", suffix=".png", delete=False) as handle:
            result = Path(handle.name)
        enlarged.save(result)
        return result
    except (OSError, ValueError):
        return None

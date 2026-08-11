from __future__ import annotations

import json
from pathlib import Path

from ..domain.models import Observation, Point


class SmartLabLocator:
    """Resolve a semantic target through UIA first and OCR second."""

    def __init__(self, uia, ocr, *, target_window: str = "SmartLab Studio") -> None:
        self.uia = uia
        self.ocr = ocr
        self.target_window = target_window

    def plan_click(self, observation: Observation, labels: tuple[str, ...], expected_effect: str) -> dict | None:
        control = self.uia.locate(self.target_window, labels, control_types=("Button", "SplitButton", "MenuItem"))
        if control is not None:
            point = self._screen_center_to_point(control.rect_px, observation)
            if point is not None:
                return {
                    "action": "click",
                    "target": control.name or labels[0],
                    "point": point.to_dict(),
                    "expected_effect": expected_effect,
                    "confidence": control.confidence,
                    "locator_source": "uia",
                    "locator": control.to_dict(),
                }

        try:
            ocr_boxes = self.ocr.recognize(Path(observation.image))
        except RuntimeError:
            ocr_boxes = []
        for box in ocr_boxes:
            if not _matches(box.text, labels):
                continue
            point = self._ocr_center_to_point(box.bbox_px, observation)
            return {
                "action": "click",
                "target": box.text,
                "point": point.to_dict(),
                "expected_effect": expected_effect,
                "confidence": box.confidence,
                "locator_source": "rapidocr",
                "locator": box.to_dict(),
            }
        return None

    def plan_click_in_region(
        self,
        observation: Observation,
        labels: tuple[str, ...],
        expected_effect: str,
        region_norm: tuple[float, float, float, float],
    ) -> dict | None:
        """Resolve one exact enabled control in a Qwen-confirmed dialog region."""
        candidates: list[dict] = []
        inspection = self.uia.inspect(self.target_window)
        for control in inspection.get("controls", []):
            if not control.get("enabled", False) or not _exact_matches(str(control.get("name", "")), labels):
                continue
            rect = tuple(control.get("rect_px", ()))
            if len(rect) != 4:
                continue
            point = self._screen_center_to_point(rect, observation)
            if point is not None and _inside(point, region_norm):
                candidates.append({"point": point.to_dict(), "target": control.get("name") or labels[0], "confidence": float(control.get("confidence", 0.0)), "locator_source": "uia", "locator": control})
        if len(candidates) == 1:
            return {"action": "click", "expected_effect": expected_effect, **candidates[0]}
        if len(candidates) > 1:
            return None

        try:
            recognize_region = getattr(self.ocr, "recognize_region", None)
            boxes = recognize_region(Path(observation.image), region_norm, scale=2) if callable(recognize_region) else self.ocr.recognize(Path(observation.image))
        except RuntimeError:
            boxes = []
        ocr_candidates = []
        for box in boxes:
            if not _exact_matches(box.text, labels):
                continue
            point = self._ocr_center_to_point(box.bbox_px, observation)
            if _inside(point, region_norm):
                ocr_candidates.append({"point": point.to_dict(), "target": box.text, "confidence": box.confidence, "locator_source": "rapidocr", "locator": box.to_dict()})
        if len(ocr_candidates) == 1:
            return {"action": "click", "expected_effect": expected_effect, **ocr_candidates[0]}
        return None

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
        left, top, right, bottom = bbox_px
        width = max(1, observation.capture_rect_px[2] - observation.capture_rect_px[0])
        height = max(1, observation.capture_rect_px[3] - observation.capture_rect_px[1])
        return Point("frame_norm", ((left + right) / 2) / width, ((top + bottom) / 2) / height)


class SmartLabReadback:
    """Deterministic OCR/UIA readback for scan parameters before Run."""

    def __init__(self, uia, ocr, *, target_window: str = "SmartLab Studio", state_path: Path | None = None) -> None:
        self.uia = uia
        self.ocr = ocr
        self.target_window = target_window
        self.state_path = state_path

    def verify(self, observation: Observation, params) -> dict:
        if self.state_path is not None and self.state_path.exists():
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            values = state.get("values", {})
            expected = {
                "Scan mode": params.scan_mode,
                "Start (deg)": str(params.start),
                "Stop (deg)": str(params.stop),
                "Step (deg)": str(params.step),
                "Speed (deg/min)": str(params.speed),
            }
            missing = [key for key, value in expected.items() if str(values.get(key)) != value]
            if state.get("status") != "CONFIGURED":
                missing.append("status=CONFIGURED")
            return {"verified": not missing, "source": "local_simulator_state", "missing": missing, "state": state}
        texts: list[str] = []
        inspection = self.uia.inspect(self.target_window)
        texts.extend(str(control.get("name", "")) for control in inspection.get("controls", []))
        if self.ocr.available:
            try:
                texts.extend(box.text for box in self.ocr.recognize(Path(observation.image)))
            except RuntimeError:
                pass
        normalized = " ".join(texts).casefold().replace(" ", "")
        expected = [
            str(params.scan_mode),
            str(params.start),
            str(params.stop),
            str(params.step),
            str(params.speed),
            "configured",
        ]
        missing = [value for value in expected if value.casefold().replace(" ", "") not in normalized]
        return {"verified": not missing, "source": "uia+rapidocr", "missing": missing, "observed_text": texts}

def _matches(text: str, labels: tuple[str, ...]) -> bool:
    normalized = "".join(text.casefold().split())
    return any("".join(label.casefold().split()) in normalized for label in labels)


def _exact_matches(text: str, labels: tuple[str, ...]) -> bool:
    normalized = "".join(text.casefold().split())
    return any(normalized == "".join(label.casefold().split()) for label in labels)


def _inside(point: Point, region_norm: tuple[float, float, float, float]) -> bool:
    left, top, right, bottom = region_norm
    return left <= point.x <= right and top <= point.y <= bottom

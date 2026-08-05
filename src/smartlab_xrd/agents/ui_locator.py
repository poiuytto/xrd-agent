from __future__ import annotations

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


def _matches(text: str, labels: tuple[str, ...]) -> bool:
    normalized = "".join(text.casefold().split())
    return any("".join(label.casefold().split()) in normalized for label in labels)

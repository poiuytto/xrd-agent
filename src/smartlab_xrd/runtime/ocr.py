from __future__ import annotations

from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any


@dataclass(frozen=True)
class OCRBox:
    text: str
    bbox_px: tuple[float, float, float, float]
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "bbox_px": self.bbox_px, "confidence": self.confidence}


class RapidOCREngine:
    """Lazy, offline RapidOCR adapter with no hard import-time dependency."""

    def __init__(self, engine=None, *, min_confidence: float = 0.65) -> None:
        self.engine = engine
        self.min_confidence = min_confidence
        self.error: str | None = None

    @property
    def available(self) -> bool:
        if self.engine is not None:
            return True
        try:
            self._load()
        except RuntimeError:
            return False
        return self.engine is not None

    def recognize(self, image: Path, *, min_confidence: float | None = None) -> list[OCRBox]:
        self._load()
        if self.engine is None:
            return []
        try:
            result = self.engine(str(image))
            boxes, texts, scores = _unpack_result(result)
        except Exception as exc:
            self.error = f"RapidOCR inference failed: {exc}"
            return []
        threshold = self.min_confidence if min_confidence is None else min_confidence
        output: list[OCRBox] = []
        for box, text, score in zip(boxes, texts, scores):
            try:
                confidence = float(score)
                bbox = _bbox(box)
                label = str(text).strip()
            except (TypeError, ValueError):
                continue
            if label and confidence >= threshold and bbox[2] > bbox[0] and bbox[3] > bbox[1]:
                output.append(OCRBox(label, bbox, confidence))
        return output

    def _load(self) -> None:
        if self.engine is not None:
            return
        try:
            from rapidocr import RapidOCR

            with redirect_stdout(sys.stderr):
                self.engine = RapidOCR()
        except Exception as exc:
            self.error = f"RapidOCR unavailable: {exc}; install rapidocr and onnxruntime"
            raise RuntimeError(self.error) from exc


def _unpack_result(result: Any) -> tuple[list[Any], list[Any], list[Any]]:
    if hasattr(result, "boxes") and hasattr(result, "txts") and hasattr(result, "scores"):
        return list(result.boxes), list(result.txts), list(result.scores)
    if isinstance(result, tuple) and len(result) >= 3:
        return list(result[0] or []), list(result[1] or []), list(result[2] or [])
    if isinstance(result, list):
        boxes, texts, scores = [], [], []
        for item in result:
            if isinstance(item, (list, tuple)) and len(item) >= 3:
                boxes.append(item[0])
                texts.append(item[1])
                scores.append(item[2])
        return boxes, texts, scores
    return [], [], []


def _bbox(value: Any) -> tuple[float, float, float, float]:
    points = list(value)
    if len(points) == 4 and all(isinstance(item, (int, float)) for item in points):
        return tuple(float(item) for item in points)  # type: ignore[return-value]
    flat = [(float(point[0]), float(point[1])) for point in points]
    return min(point[0] for point in flat), min(point[1] for point in flat), max(point[0] for point in flat), max(point[1] for point in flat)

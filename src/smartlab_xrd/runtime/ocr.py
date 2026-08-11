from __future__ import annotations

from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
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

    def recognize_region(
        self,
        image: Path,
        region_norm: tuple[float, float, float, float],
        *,
        scale: int = 1,
        min_confidence: float | None = None,
    ) -> list[OCRBox]:
        """Recognize a normalized subregion and return source-frame coordinates.

        SmartLab uses small, dense grid headers. Cropping the known control
        region before OCR is both faster and less ambiguous than searching the
        complete application frame. The returned bounding boxes are mapped
        back to the original frame, so existing frame-bound action safeguards
        remain unchanged.
        """
        if scale < 1:
            raise ValueError("OCR region scale must be at least 1")
        left_norm, top_norm, right_norm, bottom_norm = region_norm
        if not (0 <= left_norm < right_norm <= 1 and 0 <= top_norm < bottom_norm <= 1):
            raise ValueError("OCR region must be an in-frame normalized rectangle")
        try:
            from PIL import Image
        except Exception:
            # Pillow is optional for the generic adapter. Falling back keeps
            # non-Windows/test installations functional, albeit less precise.
            return self.recognize(image, min_confidence=min_confidence)

        with Image.open(image) as source:
            width, height = source.size
            left, top, right, bottom = (
                round(left_norm * width),
                round(top_norm * height),
                round(right_norm * width),
                round(bottom_norm * height),
            )
            if right <= left or bottom <= top:
                return []
            crop = source.crop((left, top, right, bottom))
            if scale > 1:
                crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
            with TemporaryDirectory(prefix="smartlab-ocr-") as directory:
                cropped_path = Path(directory) / "region.png"
                crop.save(cropped_path)
                boxes = self.recognize(cropped_path, min_confidence=min_confidence)

        return [
            OCRBox(
                box.text,
                (
                    left + box.bbox_px[0] / scale,
                    top + box.bbox_px[1] / scale,
                    left + box.bbox_px[2] / scale,
                    top + box.bbox_px[3] / scale,
                ),
                box.confidence,
            )
            for box in boxes
        ]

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

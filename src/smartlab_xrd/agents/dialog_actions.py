from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..domain.errors import SafetyViolation
from ..qwen.contracts import DIALOG_LAYOUT_SCHEMA


@dataclass(frozen=True)
class DialogLayout:
    name: str
    region_norm: tuple[float, float, float, float]
    confidence: float
    coordinate_unit: str = "frame_norm"


class DialogLayoutAgent:
    """Qwen agent for semantic dialog geometry, never for click coordinates."""

    def __init__(self, qwen, *, min_confidence: float = 0.9) -> None:
        self.qwen = qwen
        self.min_confidence = min_confidence

    def locate(self, observation, dialog_name: str, *, required_labels: tuple[str, ...] = ()) -> DialogLayout:
        label_requirement = ""
        if required_labels:
            quoted_labels = ", ".join(repr(label) for label in required_labels)
            label_requirement = (
                f" The region must include the visible control labels: {quoted_labels}. "
                "Include the complete dialog through its bottom command buttons, not only its table or content area."
            )
        result = self.qwen.complete(
            prompt=(
                "Inspect the SmartLab screenshot and locate the visible modal dialog named "
                f"{dialog_name!r}. Return its frame-normalized bounding region only. "
                "Exclude the application ribbon, toolbar, and all content outside that dialog. "
                "Do not propose an action or a click point. region must be an object with left, top, right, bottom, "
                "where every value is a decimal from 0 to 1 (for example left=0.184, never left=184)."
                f"{label_requirement}"
            ),
            image=Path(observation.image),
            schema=DIALOG_LAYOUT_SCHEMA,
            context={"agent": "DialogLayoutAgent", "dialog": dialog_name},
        )
        if str(result["dialog"]).strip().casefold() != dialog_name.casefold():
            raise SafetyViolation(f"Qwen did not confirm the expected dialog {dialog_name!r}")
        confidence = float(result["confidence"])
        if confidence < self.min_confidence:
            raise SafetyViolation(f"Qwen dialog layout confidence is below {self.min_confidence:.2f}")
        region = result["region"]
        try:
            values = tuple(float(region[name]) for name in ("left", "top", "right", "bottom"))
        except (KeyError, TypeError, ValueError) as exc:
            raise SafetyViolation("Qwen dialog region must contain numeric left, top, right, and bottom") from exc
        values, coordinate_unit = _normalize_region(values)
        left, top, right, bottom = values
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise SafetyViolation("Qwen dialog region is outside the captured frame")
        return DialogLayout(dialog_name, values, confidence, coordinate_unit)


class DialogActionAgent:
    """Deep module combining semantic layout with exact scoped control lookup."""

    def __init__(self, layout_agent: DialogLayoutAgent, locator) -> None:
        self.layout_agent = layout_agent
        self.locator = locator

    def plan_click(self, observation, *, dialog_name: str, labels: tuple[str, ...], expected_effect: str) -> dict:
        layout = self.layout_agent.locate(observation, dialog_name)
        plan = self.locator.plan_click_in_region(observation, labels, expected_effect, layout.region_norm)
        layouts = [layout]
        if plan is None:
            # Qwen sometimes frames only the measurement grid and omits the
            # dialog footer. A second, label-constrained layout request keeps
            # the recovery semantic and scoped rather than widening blindly.
            layout = self.layout_agent.locate(observation, dialog_name, required_labels=labels)
            layouts.append(layout)
            plan = self.locator.plan_click_in_region(observation, labels, expected_effect, layout.region_norm)
        if plan is None:
            raise SafetyViolation(f"No unique {labels[0]!r} control was found inside {dialog_name!r}")
        plan["dialog_layout"] = {
            "dialog": layout.name,
            "region_norm": {"left": layout.region_norm[0], "top": layout.region_norm[1], "right": layout.region_norm[2], "bottom": layout.region_norm[3]},
            "confidence": layout.confidence,
            "coordinate_unit": layout.coordinate_unit,
            "attempts": [
                {
                    "region_norm": {"left": item.region_norm[0], "top": item.region_norm[1], "right": item.region_norm[2], "bottom": item.region_norm[3]},
                    "confidence": item.confidence,
                    "coordinate_unit": item.coordinate_unit,
                }
                for item in layouts
            ],
        }
        return plan


def _normalize_region(values: tuple[float, float, float, float]) -> tuple[tuple[float, float, float, float], str]:
    """Accept documented frame fractions and a narrow per-mille recovery form.

    Qwen occasionally emits ``184`` for the requested ``0.184``. Accept this
    only when the entire rectangle fits the 0..1000 per-mille convention; do
    not guess from screen-pixel coordinates.
    """
    if all(0 <= value <= 1 for value in values):
        return values, "frame_norm"
    if all(0 <= value <= 1000 for value in values) and any(value > 1 for value in values):
        return tuple(value / 1000 for value in values), "per_mille_recovered"
    return values, "invalid"

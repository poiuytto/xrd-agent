from pathlib import Path

import pytest

from smartlab_xrd.agents.dialog_actions import DialogActionAgent, DialogLayoutAgent
from smartlab_xrd.agents.ui_locator import SmartLabLocator
from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.domain.models import Observation
from smartlab_xrd.runtime.ocr import OCRBox


def observation() -> Observation:
    return Observation("frame-38", "frame.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0)


class FakeQwen:
    def __init__(self, response: dict | list[dict]) -> None:
        self.responses = list(response) if isinstance(response, list) else [response]
        self.calls: list[dict] = []

    def complete(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        return self.responses.pop(0)


class FakeUIA:
    def __init__(self, controls: list[dict]) -> None:
        self.controls = controls

    def inspect(self, target: str) -> dict:
        return {"controls": self.controls}


class FakeOCR:
    def __init__(self, boxes: list[OCRBox]) -> None:
        self.boxes = boxes
        self.regions: list[tuple[float, float, float, float]] = []

    def recognize_region(self, image: Path, region_norm, *, scale: int) -> list[OCRBox]:
        self.regions.append(region_norm)
        return self.boxes


def dialog_layout() -> dict:
    return {
        "dialog": "General Measurement",
        "region": {"left": 0.2, "top": 0.1, "right": 0.8, "bottom": 0.95},
        "confidence": 0.98,
    }


def test_dialog_action_uses_qwen_region_to_exclude_same_named_toolbar_button():
    qwen = FakeQwen(dialog_layout())
    locator = SmartLabLocator(
        FakeUIA([
            {"name": "Run", "control_type": "Button", "rect_px": (220, 40, 280, 80), "enabled": True, "confidence": 0.99},
            {"name": "Run", "control_type": "Button", "rect_px": (400, 850, 500, 890), "enabled": True, "confidence": 0.99},
        ]),
        FakeOCR([]),
    )

    plan = DialogActionAgent(DialogLayoutAgent(qwen), locator).plan_click(
        observation(), dialog_name="General Measurement", labels=("Run",), expected_effect="scan starts"
    )

    assert plan["locator_source"] == "uia"
    assert plan["point"] == {"space": "frame_norm", "x": 0.45, "y": 0.87}
    assert plan["dialog_layout"]["dialog"] == "General Measurement"
    assert qwen.calls[0]["context"] == {"agent": "DialogLayoutAgent", "dialog": "General Measurement"}


def test_dialog_action_refuses_ambiguous_exact_controls_inside_the_dialog():
    locator = SmartLabLocator(
        FakeUIA([
            {"name": "Run", "rect_px": (400, 850, 500, 890), "enabled": True},
            {"name": "Run", "rect_px": (520, 850, 620, 890), "enabled": True},
        ]),
        FakeOCR([]),
    )

    with pytest.raises(SafetyViolation, match="No unique 'Run' control"):
        DialogActionAgent(DialogLayoutAgent(FakeQwen([dialog_layout(), dialog_layout()])), locator).plan_click(
            observation(), dialog_name="General Measurement", labels=("Run",), expected_effect="scan starts"
        )


def test_dialog_action_uses_region_scoped_ocr_when_uia_has_no_candidate():
    ocr = FakeOCR([OCRBox("Run", (400, 850, 500, 890), 0.97)])
    locator = SmartLabLocator(FakeUIA([]), ocr)

    plan = DialogActionAgent(DialogLayoutAgent(FakeQwen(dialog_layout())), locator).plan_click(
        observation(), dialog_name="General Measurement", labels=("Run",), expected_effect="scan starts"
    )

    assert plan["locator_source"] == "rapidocr"
    assert ocr.regions == [(0.2, 0.1, 0.8, 0.95)]


def test_dialog_action_retries_layout_when_the_first_region_omits_the_bottom_run_button():
    first_layout = dialog_layout() | {"region": {"left": 0.183, "top": 0.147, "right": 0.803, "bottom": 0.761}}
    complete_layout = dialog_layout() | {"region": {"left": 0.183, "top": 0.09, "right": 0.803, "bottom": 0.93}}
    qwen = FakeQwen([first_layout, complete_layout])
    ocr = FakeOCR([OCRBox("Run", (397, 891, 429, 911), 0.99994)])
    locator = SmartLabLocator(FakeUIA([]), ocr)

    plan = DialogActionAgent(DialogLayoutAgent(qwen), locator).plan_click(
        observation(), dialog_name="General Measurement", labels=("Run",), expected_effect="scan starts"
    )

    assert plan["point"] == {"space": "frame_norm", "x": 0.413, "y": 0.901}
    assert plan["dialog_layout"]["region_norm"]["bottom"] == 0.93
    assert len(qwen.calls) == 2
    assert "must include the visible control labels" in qwen.calls[1]["prompt"]


def test_layout_agent_normalizes_qwen_per_mille_dialog_coordinates():
    response = dialog_layout() | {"region": {"left": 184, "top": 86, "right": 804, "bottom": 874}}

    layout = DialogLayoutAgent(FakeQwen(response)).locate(observation(), "General Measurement")

    assert layout.region_norm == (0.184, 0.086, 0.804, 0.874)


def test_layout_agent_rejects_coordinates_that_are_not_normalized_or_per_mille():
    response = dialog_layout() | {"region": {"left": 1840, "top": 86, "right": 8040, "bottom": 874}}

    with pytest.raises(SafetyViolation, match="outside the captured frame"):
        DialogLayoutAgent(FakeQwen(response)).locate(observation(), "General Measurement")


def test_layout_agent_rejects_low_confidence_or_a_wrong_dialog():
    response = dialog_layout() | {"dialog": "Hardware Control", "confidence": 0.5}

    with pytest.raises(SafetyViolation, match="expected dialog"):
        DialogLayoutAgent(FakeQwen(response)).locate(observation(), "General Measurement")

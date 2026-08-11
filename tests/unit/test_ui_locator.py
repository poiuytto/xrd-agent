from pathlib import Path

from smartlab_xrd.agents.ui_locator import SmartLabLocator
from smartlab_xrd.domain.models import Observation
from smartlab_xrd.runtime.ocr import OCRBox, RapidOCREngine
from smartlab_xrd.runtime.uia import UIAElement


class FakeUIA:
    def __init__(self, element=None):
        self.element = element

    def locate(self, target, labels, *, control_types=()):
        return self.element


class FakeOCR:
    def __init__(self, boxes):
        self.boxes = boxes

    def recognize(self, image: Path):
        return self.boxes


def observation():
    return Observation("frame-1", "frame.png", (100, 200, 1100, 1000), 1, (100, 200, 1100, 1000), 96, True, 0.0)


def test_locator_prefers_uia_and_returns_frame_normalized_point():
    locator = SmartLabLocator(
        FakeUIA(UIAElement("Run", "Button", "runButton", (300, 400, 500, 600), True, 0.99)),
        FakeOCR([]),
        target_window="SmartLab Studio",
    )

    plan = locator.plan_click(observation(), ("Run", "运行"), "start scan")

    assert plan["locator_source"] == "uia"
    assert plan["point"] == {"space": "frame_norm", "x": 0.3, "y": 0.375}


def test_locator_falls_back_to_rapidocr():
    locator = SmartLabLocator(
        FakeUIA(),
        FakeOCR([OCRBox("Run", (300, 400, 500, 600), 0.9)]),
        target_window="SmartLab Studio",
    )

    plan = locator.plan_click(observation(), ("Run", "运行"), "start scan")

    assert plan["locator_source"] == "rapidocr"
    assert plan["point"]["x"] == 0.4
    assert plan["point"]["y"] == 0.625


def test_rapidocr_adapter_parses_object_result(tmp_path: Path):
    class Result:
        boxes = [[(10, 20), (30, 20), (30, 40), (10, 40)]]
        txts = ["Run"]
        scores = [0.91]

    boxes = RapidOCREngine(lambda image: Result()).recognize(tmp_path / "frame.png")

    assert boxes[0].text == "Run"
    assert boxes[0].bbox_px == (10.0, 20.0, 30.0, 40.0)


def test_rapidocr_region_maps_scaled_boxes_back_to_the_source_frame(tmp_path: Path):
    from PIL import Image

    source = tmp_path / "frame.png"
    Image.new("RGB", (100, 200), "white").save(source)

    class Result:
        boxes = [[(20, 40), (60, 40), (60, 80), (20, 80)]]
        txts = ["Start"]
        scores = [0.99]

    boxes = RapidOCREngine(lambda image: Result()).recognize_region(
        source,
        (0.1, 0.2, 0.6, 0.7),
        scale=2,
    )

    assert boxes == [OCRBox("Start", (20.0, 60.0, 40.0, 80.0), 0.99)]

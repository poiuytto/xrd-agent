from pathlib import Path

import pytest

from smartlab_xrd.domain.models import ActionReceipt, Observation, ScanParameters
from smartlab_xrd.runtime.ocr import OCRBox
from smartlab_xrd.runtime.uia import UIAElement
from smartlab_xrd.smartlab.measurement_table import SmartLabMeasurementTable


def observation(frame_id: str = "frame-1") -> Observation:
    return Observation(frame_id, "frame.png", (100, 200, 1100, 1000), 1, (100, 200, 1100, 1000), 96, True, 0.0, "SmartLab Studio")


class FakeRuntime:
    def __init__(self):
        self.commands = []
        self.frame = 0

    def observe(self, target=None):
        return observation(f"frame-{self.frame + 1}")

    def dispatch(self, command):
        self.commands.append(command)
        self.frame += 1
        after = observation(f"frame-{self.frame + 1}")
        return ActionReceipt(command.action_id, "ok", command.expected_frame_id, after.frame_id, None, evidence={"after": after.to_dict()})


class FakeUIA:
    def __init__(self, elements):
        self.elements = elements

    def locate(self, target, labels, *, control_types=()):
        field = labels[0].casefold()
        return self.elements.get(field)


class FakeOCR:
    def __init__(self, boxes):
        self.boxes = boxes

    def recognize(self, image: Path):
        return self.boxes


class RegionFakeOCR(FakeOCR):
    def __init__(self, boxes):
        super().__init__(boxes)
        self.regions = []

    def recognize_region(self, image: Path, region_norm, *, scale=1):
        self.regions.append((image, region_norm, scale))
        return self.boxes


def test_measurement_table_writes_all_scan_parameters_through_uia():
    runtime = FakeRuntime()
    elements = {
        "start": UIAElement("Start", "Edit", "start", (300, 400, 340, 420), True, 0.99),
        "stop": UIAElement("Stop", "Edit", "stop", (400, 400, 440, 420), True, 0.99),
        "step": UIAElement("Step", "Edit", "step", (500, 400, 540, 420), True, 0.99),
        "speed": UIAElement("Speed", "Edit", "speed", (600, 400, 640, 420), True, 0.99),
    }

    result = SmartLabMeasurementTable(runtime, FakeUIA(elements), FakeOCR([]), target_window="SmartLab Studio").write_parameters(
        run_id="run-1", params=ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
    )

    assert result["source"] == {"start": "uia", "stop": "uia", "step": "uia", "speed": "uia"}
    assert [command.type for command in runtime.commands] == [
        "click", "hotkey", "type_text", "press",
    ] * 4
    assert [command.payload.get("text") for command in runtime.commands if command.type == "type_text"] == [
        "5.0000", "120.0000", "0.0100", "20.0",
    ]
    assert all(command.permit == "low_risk_ui_action" for command in runtime.commands)


def test_measurement_table_uses_ocr_headers_and_current_values_when_uia_has_no_edit_controls():
    runtime = FakeRuntime()
    boxes = [
        OCRBox("Start, °", (290, 300, 350, 320), 0.99),
        OCRBox("Stop, °", (390, 300, 450, 320), 0.99),
        OCRBox("Step, °", (490, 300, 550, 320), 0.99),
        OCRBox("Speed, °/min", (590, 300, 670, 320), 0.99),
        OCRBox("20.0000", (300, 340, 340, 360), 0.99),
        OCRBox("60.0000", (400, 340, 440, 360), 0.99),
        OCRBox("0.0100", (500, 340, 540, 360), 0.99),
        OCRBox("3.0", (600, 340, 640, 360), 0.99),
    ]

    result = SmartLabMeasurementTable(runtime, FakeUIA({}), FakeOCR(boxes), target_window="SmartLab Studio").write_parameters(
        run_id="run-1", params=ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
    )

    assert result["source"] == {"start": "rapidocr", "stop": "rapidocr", "step": "rapidocr", "speed": "rapidocr"}
    click_points = [command.point.to_dict() for command in runtime.commands if command.type == "click"]
    assert click_points[0] == {"space": "frame_norm", "x": 0.32, "y": 0.4375}
    assert click_points[-1] == {"space": "frame_norm", "x": 0.62, "y": 0.4375}


def test_measurement_table_prefers_the_value_aligned_with_the_header_column():
    boxes = [
        OCRBox("Stop,", (390, 300, 450, 320), 0.99),
        OCRBox("60.0000", (400, 341, 440, 360), 0.99),
        # A slightly higher Step value must not win solely on y distance.
        OCRBox("0.0100", (500, 340, 540, 359), 0.99),
    ]

    field = SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), FakeOCR(boxes), target_window="SmartLab Studio").locate_field(
        observation(), "stop"
    )

    assert field.evidence["text"] == "60.0000"


def test_measurement_table_accepts_the_smartlab_start_header_ocr_alias_without_matching_standard():
    boxes = [
        OCRBox("Standard", (800, 150, 880, 170), 0.99),
        OCRBox(". Star", (620, 372, 675, 395), 0.71),
        OCRBox("5.0000", (620, 408, 664, 426), 0.99),
    ]

    field = SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), FakeOCR(boxes), target_window="SmartLab Studio").locate_field(
        observation(), "start"
    )

    assert field.source == "rapidocr"
    assert field.evidence["text"] == "5.0000"


def test_measurement_table_uses_the_dedicated_measurement_table_ocr_region_when_available():
    boxes = [
        OCRBox("Start,", (290, 300, 350, 320), 0.99),
        OCRBox("5.0000", (300, 340, 340, 360), 0.99),
    ]
    ocr = RegionFakeOCR(boxes)

    field = SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), ocr, target_window="SmartLab Studio").locate_field(
        observation(), "start"
    )

    assert field.evidence["text"] == "5.0000"
    assert ocr.regions == [(Path("frame.png"), (0.18, 0.32, 0.51, 0.645), 3)]


def test_measurement_table_reads_scan_mode_from_its_dedicated_ocr_region():
    boxes = [
        OCRBox("1D(scan)", (100, 200, 180, 220), 0.99),
        OCRBox("Start,", (290, 300, 350, 320), 0.99),
        OCRBox("5.0000", (300, 340, 340, 360), 0.99),
        OCRBox("Stop,", (390, 300, 450, 320), 0.99),
        OCRBox("120.0000", (400, 340, 450, 360), 0.99),
        OCRBox("Step,", (490, 300, 550, 320), 0.99),
        OCRBox("0.0100", (500, 340, 540, 360), 0.99),
        OCRBox("Speed, /min", (590, 300, 670, 320), 0.99),
        OCRBox("20.0", (600, 340, 640, 360), 0.99),
    ]
    ocr = RegionFakeOCR(boxes)

    result = SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), ocr, target_window="SmartLab Studio").verify_parameters(
        ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
    )

    assert result["verified"] is True
    assert [region for _, region, _ in ocr.regions] == [(0.18, 0.32, 0.51, 0.645), (0.62, 0.19, 0.81, 0.26)]


def test_measurement_table_verifies_displayed_parameters_through_ocr():
    boxes = [
        OCRBox("1D(scan)", (100, 200, 180, 220), 0.99),
        OCRBox("Start, °", (290, 300, 350, 320), 0.99),
        OCRBox("Stop, °", (390, 300, 450, 320), 0.99),
        OCRBox("Step, °", (490, 300, 550, 320), 0.99),
        OCRBox("Speed, °/min", (590, 300, 670, 320), 0.99),
        OCRBox("5.0000", (300, 340, 340, 360), 0.99),
        OCRBox("120.0000", (400, 340, 450, 360), 0.99),
        OCRBox("0.0100", (500, 340, 540, 360), 0.99),
        OCRBox("20.0", (600, 340, 640, 360), 0.99),
    ]

    result = SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), FakeOCR(boxes), target_window="SmartLab Studio").verify_parameters(
        ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
    )

    assert result["verified"] is True
    assert result["values"] == {"start": 5.0, "stop": 120.0, "step": 0.01, "speed": 20.0}


def test_measurement_table_reads_uia_cell_values_before_using_ocr_for_readback():
    elements = {
        "start": UIAElement("5.0000, Item: MeasurementConditions", "Custom", "ScanStart", (300, 400, 340, 420), True, 0.99),
        "stop": UIAElement("120.0000, Item: MeasurementConditions", "Custom", "ScanStop", (400, 400, 440, 420), True, 0.99),
        "step": UIAElement("0.0100, Item: MeasurementConditions", "Custom", "ScanStep", (500, 400, 540, 420), True, 0.99),
        "speed": UIAElement("20.0, Item: MeasurementConditions", "Custom", "ScanSpeed", (600, 400, 640, 420), True, 0.99),
    }
    ocr = FakeOCR([OCRBox("1D(scan)", (100, 200, 180, 220), 0.99)])

    result = SmartLabMeasurementTable(FakeRuntime(), FakeUIA(elements), ocr, target_window="SmartLab Studio").verify_parameters(
        ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
    )

    assert result["verified"] is True
    assert result["source"] == {"start": "uia", "stop": "uia", "step": "uia", "speed": "uia", "scan_mode": "rapidocr"}


def test_measurement_table_resolves_every_field_before_sending_any_input():
    runtime = FakeRuntime()
    elements = {
        "start": UIAElement("Start", "Edit", "start", (300, 400, 340, 420), True, 0.99),
        "stop": UIAElement("Stop", "Edit", "stop", (400, 400, 440, 420), True, 0.99),
    }

    with pytest.raises(Exception, match="field 'step' is unavailable"):
        SmartLabMeasurementTable(runtime, FakeUIA(elements), FakeOCR([]), target_window="SmartLab Studio").write_parameters(
            run_id="run-1", params=ScanParameters("1D_scan", 5.0, 120.0, 0.01, 20.0)
        )

    assert runtime.commands == []


def test_measurement_table_rejects_an_ocr_number_far_below_the_header():
    boxes = [
        OCRBox("Start, °", (290, 300, 350, 320), 0.99),
        OCRBox("5.0000", (300, 880, 340, 900), 0.99),
    ]

    with pytest.raises(Exception, match="field 'start' is unavailable"):
        SmartLabMeasurementTable(FakeRuntime(), FakeUIA({}), FakeOCR(boxes), target_window="SmartLab Studio").locate_field(
            observation(), "start"
        )

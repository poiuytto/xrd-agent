from pathlib import Path

from smartlab_xrd.domain.models import ActionReceipt, Observation
from smartlab_xrd.runtime.ocr import OCRBox
from smartlab_xrd.runtime.uia import UIAElement
from smartlab_xrd.smartlab.output_file import SmartLabOutputFile


class FakeRuntime:
    def __init__(self, image="frame.png"):
        self.commands = []
        self.frame = 0
        self.image = image

    def observe(self, target=None):
        return Observation(
            f"frame-{self.frame + 1}",
            self.image,
            (0, 0, 1000, 800),
            1,
            (0, 0, 1000, 800),
            96,
            True,
            0.0,
            target or "SmartLab Studio",
        )

    def dispatch(self, command):
        self.commands.append(command)
        self.frame += 1
        after = self.observe(command.run_id)
        return ActionReceipt(command.action_id, "ok", command.expected_frame_id, after.frame_id, None, evidence={"after": after.to_dict()})


class FakeOCR:
    def __init__(self, responses):
        self.responses = list(responses)

    def recognize(self, image: Path):
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


class FakeUIA:
    def __init__(self, controls):
        self.controls = controls

    def inspect(self, target):
        return {"target": target, "available": True, "controls": self.controls}


def _boxes(path: str):
    return [
        OCRBox("File name:", (380, 724, 443, 744), 0.99),
        OCRBox(path, (459, 722, 851, 744), 0.99),
    ]


def test_output_file_replaces_the_visible_file_name_and_verifies_the_new_name():
    runtime = FakeRuntime()
    target = Path(r"D:\AutoXRD\smartlab-xrd-agent\artifacts\outputs\S01\cycle_01\S01_coarse.rasx")
    output = SmartLabOutputFile(runtime, FakeOCR([_boxes(r"D:\old\invalid.rasx"), _boxes(str(target))]))

    result = output.write(run_id="run-1", output_file=target)

    assert result["verified"] is True
    assert result["source"] == "rapidocr"
    assert [command.type for command in runtime.commands] == ["click", "hotkey", "type_text", "press"]
    assert runtime.commands[0].point.to_dict() == {"space": "frame_norm", "x": 0.655, "y": 0.91625}
    assert runtime.commands[2].payload["text"] == str(target)


def test_output_file_refuses_to_send_input_without_a_visible_existing_file_value():
    runtime = FakeRuntime()
    output = SmartLabOutputFile(runtime, FakeOCR([[OCRBox("File name:", (380, 724, 443, 744), 0.99)]]))

    try:
        output.write(run_id="run-1", output_file=Path(r"D:\output\S01_coarse.rasx"))
    except Exception as exc:
        assert "File name field" in str(exc)
    else:
        raise AssertionError("expected output-file location to fail")
    assert runtime.commands == []


def test_output_file_prefers_uia_path_control_over_ocr():
    runtime = FakeRuntime()
    target = Path(r"D:\output\S01_coarse.rasx")
    uia = FakeUIA([
        UIAElement(str(target), "Edit", "MeasurementFileName", (460, 725, 1500, 746), True, 0.99).to_dict(),
    ])
    output = SmartLabOutputFile(runtime, FakeOCR([[]]), uia=uia)

    result = output.write(run_id="run-1", output_file=target)

    assert result["source"] == "uia"
    assert runtime.commands[0].point.to_dict() == {"space": "frame_norm", "x": 0.98, "y": 0.919375}


def test_output_file_accepts_noisy_low_confidence_file_name_label_when_the_path_is_clear():
    runtime = FakeRuntime()
    target = Path(r"D:\output\S01_coarse.rasx")
    before = [
        OCRBox("Filea ne:", (380, 724, 443, 744), 0.61),
        OCRBox(r"D:\old\invalid.rasx", (459, 722, 851, 744), 0.99),
    ]
    after = [
        OCRBox("Filea ne:", (380, 724, 443, 744), 0.61),
        OCRBox(str(target), (459, 722, 851, 744), 0.99),
    ]
    output = SmartLabOutputFile(runtime, FakeOCR([before, after]))

    result = output.write(run_id="run-1", output_file=target)

    assert result["verified"] is True
    assert result["source"] == "rapidocr"


def test_output_file_rejects_a_weak_ocr_path_even_with_a_plausible_label():
    runtime = FakeRuntime()
    output = SmartLabOutputFile(runtime, FakeOCR([[
        OCRBox("Filea ne:", (380, 724, 443, 744), 0.61),
        OCRBox(r"D:\old\invalid.rasx", (459, 722, 851, 744), 0.55),
    ]]))

    try:
        output.write(run_id="run-1", output_file=Path(r"D:\output\S01_coarse.rasx"))
    except Exception as exc:
        assert "no visible existing path" in str(exc)
    else:
        raise AssertionError("expected weak OCR path to be rejected")
    assert runtime.commands == []


def test_output_file_uses_an_upscaled_uia_field_crop_for_readback(tmp_path: Path):
    from PIL import Image

    image = tmp_path / "frame.png"
    Image.new("RGB", (1000, 800), "white").save(image)
    runtime = FakeRuntime(str(image))
    target = Path(r"D:\output\S01_coarse.rasx")
    uia = FakeUIA([
        UIAElement("", "Edit", "fileName", (450, 710, 950, 740), True, 0.99).to_dict(),
    ])
    full_frame = [
        OCRBox("File name:", (380, 724, 443, 744), 0.99),
        OCRBox(r"D:\corrupted\path", (459, 722, 851, 744), 0.51),
    ]
    crop = [OCRBox(str(target), (10, 10, 800, 80), 0.99)]
    output = SmartLabOutputFile(runtime, FakeOCR([full_frame, crop]), uia=uia)

    result = output.write(run_id="run-1", output_file=target)

    assert result["verified"] is True
    assert result["readback"] == str(target)

from pathlib import Path

from smartlab_xrd.domain.models import ActionReceipt, Observation
from smartlab_xrd.runtime.ocr import OCRBox
from smartlab_xrd.smartlab.output_file import SmartLabOutputFile


class FakeRuntime:
    def __init__(self):
        self.commands = []
        self.frame = 0

    def observe(self, target=None):
        return Observation(
            f"frame-{self.frame + 1}",
            "frame.png",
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

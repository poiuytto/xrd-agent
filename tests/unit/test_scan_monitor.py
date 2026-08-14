from pathlib import Path

import pytest

from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.domain.models import ActionReceipt, Observation
from smartlab_xrd.runtime.ocr import OCRBox
from smartlab_xrd.runtime.uia import UIAElement
from smartlab_xrd.smartlab.scan_monitor import ScanMonitor


class FakeClock:
    def __init__(self):
        self.value = 0.0

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.value += max(float(seconds), 0.01)


class FakeRuntime:
    def __init__(self):
        self.frame = 0
        self.commands = []

    def observe(self, target=None):
        self.frame += 1
        return Observation(
            f"frame-{self.frame}",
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
        return ActionReceipt(
            command.action_id,
            "ok",
            command.expected_frame_id,
            "frame-after",
            (500, 400),
            evidence={"command": command.to_dict()},
        )


class SequencedUIA:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def inspect(self, target):
        index = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return {"target": target, "available": True, "controls": self.responses[index]}


class FakeOCR:
    def recognize(self, image, min_confidence=0.7):
        return [
            OCRBox("General Measurement completed.", (380, 310, 620, 350), 0.99),
            OCRBox("OK", (535, 390, 620, 425), 0.99),
        ]


def control(name, control_type, rect, *, enabled=True):
    return UIAElement(name, control_type, "", rect, enabled, 0.99).to_dict()


RUNNING = [
    control("Move to home position after the measurement completed.", "CheckBox", (120, 650, 600, 680)),
    control("Hardware Control", "Window", (300, 200, 700, 500)),
    control("General Measurement running.", "Text", (330, 240, 670, 280)),
    control("Stop", "Button", (460, 440, 540, 475)),
]

COMPLETED = [
    control("General Measurement", "Window", (100, 100, 900, 700)),
    control("OK", "Button", (800, 640, 870, 675)),
    control("Rigaku SmartLab Studio II", "Window", (350, 250, 650, 450)),
    control("General Measurement completed.", "Text", (380, 310, 620, 350)),
    control("OK", "Button", (535, 390, 620, 425)),
]

STOPPED = [
    control("Rigaku SmartLab Studio II", "Window", (350, 250, 650, 450)),
    control("General Measurement stopped.", "Text", (380, 310, 620, 350)),
    control("OK", "Button", (535, 390, 620, 425)),
]


def test_scan_monitor_waits_past_a_stable_file_until_completed_dialog_then_clicks_its_ok(tmp_path: Path):
    output = tmp_path / "S01_coarse.rasx"
    output.write_bytes(b"stable-rasx")
    runtime = FakeRuntime()
    uia = SequencedUIA([RUNNING, COMPLETED, []])
    clock = FakeClock()
    records = []
    monitor = ScanMonitor(
        runtime=runtime,
        uia=uia,
        target_window="SmartLab Studio",
        poll_interval=0.1,
        stable_polls=1,
        clock=clock.monotonic,
        wall_clock=lambda: output.stat().st_mtime,
        sleep=clock.sleep,
        on_action=records.append,
    )

    found = monitor.wait_for_output(output, timeout=2, run_id="run-1", phase="coarse")

    assert found == output.resolve()
    assert len(runtime.commands) == 1
    command = runtime.commands[0]
    assert command.type == "click"
    assert command.payload == {
        "scan_completion_ack": True,
        "verified_completed": True,
        "phase": "coarse",
        "message": "General Measurement completed.",
        "locator_source": "uia",
    }
    assert command.point.to_dict() == {"space": "frame_norm", "x": 0.5775, "y": 0.509375}
    assert all("stop" not in str(item).casefold() for item in runtime.commands)
    assert records[0]["plan"]["target"] == "scan_completion.ok"


def test_scan_monitor_does_not_treat_stopped_dialog_as_completion(tmp_path: Path):
    output = tmp_path / "S01_coarse.rasx"
    output.write_bytes(b"stable-rasx")
    runtime = FakeRuntime()
    clock = FakeClock()
    monitor = ScanMonitor(
        runtime=runtime,
        uia=SequencedUIA([STOPPED]),
        poll_interval=0.1,
        stable_polls=1,
        clock=clock.monotonic,
        wall_clock=lambda: output.stat().st_mtime,
        sleep=clock.sleep,
    )

    with pytest.raises(SafetyViolation, match="reported that the coarse scan stopped"):
        monitor.wait_for_output(output, timeout=0.25, run_id="run-1", phase="coarse")

    assert runtime.commands == []


def test_scan_monitor_uses_ocr_only_as_a_scoped_completion_fallback(tmp_path: Path):
    output = tmp_path / "S01_fine.rasx"
    output.write_bytes(b"stable-rasx")
    runtime = FakeRuntime()
    clock = FakeClock()
    monitor = ScanMonitor(
        runtime=runtime,
        uia=SequencedUIA([[]]),
        ocr=FakeOCR(),
        poll_interval=0.1,
        stable_polls=1,
        clock=clock.monotonic,
        wall_clock=lambda: output.stat().st_mtime,
        sleep=clock.sleep,
    )

    assert monitor.wait_for_output(output, timeout=1, run_id="run-1", phase="fine") == output.resolve()
    assert len(runtime.commands) == 1
    assert runtime.commands[0].payload["locator_source"] == "rapidocr"


def test_scan_monitor_keeps_file_only_mode_for_the_local_simulator(tmp_path: Path):
    output = tmp_path / "S01_coarse.rasx"
    output.write_bytes(b"rasx")

    assert ScanMonitor().wait_for_output(output, timeout=1) == output.resolve()

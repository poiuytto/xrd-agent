from pathlib import Path

import pytest

from smartlab_xrd.domain.models import ActionReceipt, Observation


class FakeRuntime:
    def __init__(self) -> None:
        self.observations = [
            Observation("before", "before.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0),
            Observation("after", "after.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0),
        ]
        self.commands = []

    def observe(self, target=None):
        return self.observations.pop(0)

    def dispatch(self, command):
        self.commands.append(command)
        return ActionReceipt(command.action_id, "ok", command.expected_frame_id, "after", (400, 700))


class FakeUIA:
    def inspect(self, target):
        return {
            "target": target,
            "controls": [
                {"name": "General Measurement", "control_type": "Custom", "rect_px": (300, 600, 500, 700), "enabled": True},
                {"name": "Run", "control_type": "Button", "rect_px": (200, 40, 260, 80), "enabled": True},
            ],
        }


class FakeOCR:
    available = True
    error = None

    def recognize(self, image: Path):
        return []


def test_native_ui_benchmark_reports_recognition_without_sending_input(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    runtime = FakeRuntime()
    result = native_ui_benchmark(
        tmp_path,
        "SmartLab Studio",
        execute_safe_clicks=False,
        safe_targets=("General Measurement",),
        runtime=runtime,
        uia=FakeUIA(),
        ocr=FakeOCR(),
    )

    assert result["mode"] == "recognition_only"
    assert result["recognition"]["uia_controls"] == 2
    assert result["recognition"]["uia"]["controls"][0]["name"] == "General Measurement"
    assert runtime.commands == []
    assert (tmp_path / "benchmark" / "report.json").exists()


def test_native_ui_benchmark_only_executes_allowlisted_non_scan_target(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    runtime = FakeRuntime()
    result = native_ui_benchmark(
        tmp_path,
        "SmartLab Studio",
        execute_safe_clicks=True,
        safe_targets=("General Measurement",),
        runtime=runtime,
        uia=FakeUIA(),
        ocr=FakeOCR(),
    )

    assert result["mode"] == "safe_clicks_executed"
    assert len(runtime.commands) == 1
    assert runtime.commands[0].type == "double_click"
    assert runtime.commands[0].payload == {"benchmark_no_scan": True}
    assert runtime.commands[0].permit == "benchmark_safe_click"


def test_native_ui_benchmark_rejects_scan_controls_even_when_explicitly_requested(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    with pytest.raises(ValueError, match="not permitted"):
        native_ui_benchmark(
            tmp_path,
            "SmartLab Studio",
            execute_safe_clicks=True,
            safe_targets=("Run",),
            runtime=FakeRuntime(),
            uia=FakeUIA(),
            ocr=FakeOCR(),
        )


def test_native_ui_benchmark_rejects_non_allowlisted_click_targets(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    with pytest.raises(ValueError, match="not allowlisted"):
        native_ui_benchmark(
            tmp_path,
            "SmartLab Studio",
            execute_safe_clicks=True,
            safe_targets=("Data Browser",),
            runtime=FakeRuntime(),
            uia=FakeUIA(),
            ocr=FakeOCR(),
        )

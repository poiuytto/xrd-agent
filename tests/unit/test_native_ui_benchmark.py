from pathlib import Path

import pytest

from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.domain.models import ActionReceipt, Observation
from smartlab_xrd.runtime.windows import WindowSnapshot


class FakeRuntime:
    def __init__(self) -> None:
        self.observations = [
            Observation("before", "before.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0),
            Observation("after", "after.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0),
        ]
        self.commands = []

    def observe(self, target=None):
        return self.observations.pop(0) if self.observations else Observation("repeat", "repeat.png", (0, 0, 1000, 1000), 1, (0, 0, 1000, 1000), 96, True, 0.0)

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


class FakeWindowController:
    def __init__(self) -> None:
        self.original = WindowSnapshot(1, (0, 0, 1000, 1000), title="SmartLab Studio", maximized=True)
        self.moves = []
        self.restored = None

    def current(self, target: str) -> WindowSnapshot:
        return self.original

    def virtual_desktop_rect(self) -> tuple[int, int, int, int]:
        return (0, 0, 1600, 1200)

    def move_resize(self, snapshot: WindowSnapshot, rect_px: tuple[int, int, int, int]) -> None:
        self.moves.append((snapshot, rect_px))

    def restore(self, snapshot: WindowSnapshot) -> None:
        self.restored = snapshot


class RejectSecondDispatchRuntime(FakeRuntime):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    def dispatch(self, command):
        self.attempts += 1
        if self.attempts == 2:
            raise SafetyViolation("SmartLab became occluded after observation")
        return super().dispatch(command)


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


def test_native_ui_benchmark_restores_window_after_seeded_random_transforms(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    controller = FakeWindowController()
    result = native_ui_benchmark(
        tmp_path,
        "SmartLab Studio",
        safe_targets=("General Measurement",),
        random_window_scenarios=3,
        random_seed=17,
        window_controller=controller,
        runtime=FakeRuntime(),
        uia=FakeUIA(),
        ocr=FakeOCR(),
    )

    assert len(controller.moves) == 3
    assert controller.restored == controller.original
    assert result["window_perturbation"]["original_maximized"] is True
    assert len(result["window_perturbation"]["scenarios"]) == 3
    assert all(item[1] != controller.original.rect_px for item in controller.moves)


def test_native_ui_benchmark_can_execute_the_allowlisted_click_in_every_transform_case(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    runtime = FakeRuntime()
    result = native_ui_benchmark(
        tmp_path,
        "SmartLab Studio",
        execute_safe_clicks=True,
        safe_targets=("General Measurement",),
        random_window_scenarios=2,
        random_seed=23,
        window_controller=FakeWindowController(),
        runtime=runtime,
        uia=FakeUIA(),
        ocr=FakeOCR(),
    )

    assert len(runtime.commands) == 3  # baseline plus two transformed cases
    assert all(command.payload == {"benchmark_no_scan": True} for command in runtime.commands)
    assert all(len(scenario["actions"]) == 1 for scenario in result["window_perturbation"]["scenarios"])


def test_native_ui_benchmark_records_safety_rejection_and_continues_random_cases(tmp_path: Path):
    from smartlab_xrd.benchmark import native_ui_benchmark

    runtime = RejectSecondDispatchRuntime()
    controller = FakeWindowController()
    result = native_ui_benchmark(
        tmp_path,
        "SmartLab Studio",
        execute_safe_clicks=True,
        safe_targets=("General Measurement",),
        random_window_scenarios=2,
        random_seed=23,
        window_controller=controller,
        runtime=runtime,
        uia=FakeUIA(),
        ocr=FakeOCR(),
    )

    rejected = result["window_perturbation"]["scenarios"][0]["actions"][0]
    assert rejected["status"] == "not_executed_safety_rejection"
    assert rejected["error"]["type"] == "SafetyViolation"
    assert len(runtime.commands) == 2  # baseline and the later scenario; rejected input was not sent
    assert controller.restored == controller.original
    assert (tmp_path / "benchmark" / "report.json").exists()

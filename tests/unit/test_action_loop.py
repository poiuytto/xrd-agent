from pathlib import Path
from types import SimpleNamespace

import pytest

from smartlab_xrd.agents.action_loop import UIActionLoop
from smartlab_xrd.agents.ui_planner import UIPlannerAgent
from smartlab_xrd.agents.ui_verifier import UIVerifierAgent
from smartlab_xrd.domain.models import ActionCommand, Observation
from smartlab_xrd.qwen.client import StaticQwenClient
from smartlab_xrd.runtime.capture import CaptureProvider
from smartlab_xrd.runtime.executor import DryRunBackend, RuntimeV2
from smartlab_xrd.runtime.windows import StaticWindowProvider, WindowSnapshot


class StaticVision:
    def observe(self, observation):
        return {"screen": "general_measurement", "controls": {}, "blocking_modal": None, "confidence": 0.99}


class StaticVerifier:
    def verify(self, before, after, expected_effect):
        return {"satisfied": True, "confidence": 0.99, "reason": expected_effect}


def test_qwen_action_loop_dispatches_and_verifies_one_action(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())
    qwen = StaticQwenClient([
        {"action": "click", "target": "save", "point": {"space": "frame_norm", "x": 0.1, "y": 0.2}, "expected_effect": "save checked", "confidence": 0.99},
        {"action": "complete", "target": "goal", "expected_effect": "done", "confidence": 0.99},
    ])
    lifecycle = []
    result = UIActionLoop(
        runtime,
        StaticVision(),
        UIPlannerAgent(qwen),
        StaticVerifier(),
        on_lifecycle=lifecycle.append,
    ).run(run_id="run", goal="check save")
    assert result.status == "complete"
    assert result.steps == 1
    assert result.history[0]["receipt"]["status"] == "ok"
    assert [item["stage"] for item in lifecycle[:5]] == [
        "planning", "planned", "dispatching", "verifying", "completed",
    ]
    assert lifecycle[3]["after"]["image"].endswith("frame_000002.png")


def test_planner_retries_click_without_point(tmp_path: Path):
    qwen = StaticQwenClient([
        {"action": "click", "target": "Start", "expected_effect": "button clicked", "confidence": 0.99},
        {
            "action": "click",
            "target": "Start",
            "point": {"space": "frame_norm", "x": 0.4, "y": 0.5},
            "expected_effect": "button clicked",
            "confidence": 0.99,
        },
    ])

    result = UIPlannerAgent(qwen).plan(SimpleNamespace(image=str(tmp_path / "frame.png")), "click Start", {})

    assert result["point"]["space"] == "frame_norm"


def test_planner_keeps_general_measurement_open_as_single_click(tmp_path: Path):
    qwen = StaticQwenClient([
        {
            "action": "click",
            "target": "General Measurement",
            "point": {"space": "frame_norm", "x": 0.4, "y": 0.5},
            "expected_effect": "General Measurement configuration is open",
            "confidence": 0.99,
        }
    ])

    result = UIPlannerAgent(qwen).plan(
        SimpleNamespace(image=str(tmp_path / "frame.png")),
        "If General Measurement is not open, open it first",
        {},
    )

    assert result["action"] == "click"


def test_action_loop_uses_semantic_locator_before_qwen(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())

    class Locator:
        def plan_click(self, observation, labels, expected_effect):
            return {
                "action": "click",
                "target": "Run",
                "point": {"space": "frame_norm", "x": 0.5, "y": 0.5},
                "expected_effect": expected_effect,
                "confidence": 0.99,
            }

    before, plan = UIActionLoop(runtime, StaticVision(), StaticQwenClient([]), StaticVerifier(), locator=Locator()).plan_action(
        "locate scan start control",
        semantic_target=("Run", "运行"),
        expected_effect="Hardware Control is visible and Stop is available",
    )

    assert before.frame_id == "frame_000001"
    assert plan["target"] == "Run"
    assert plan["point"]["space"] == "frame_norm"
    assert plan["expected_effect"] == "Hardware Control is visible and Stop is available"


def test_action_loop_replans_after_an_unverified_low_risk_ui_action(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())

    class Planner:
        def __init__(self):
            self.plans = iter([
                {"action": "click", "target": "row", "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "field focused", "confidence": 0.99},
                {"action": "click", "target": "cell", "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "field focused", "confidence": 0.99},
                {"action": "complete", "target": "goal", "expected_effect": "done", "confidence": 0.99},
            ])

        def plan(self, observation, goal, state):
            return next(self.plans)

    class Verifier:
        def __init__(self):
            self.results = iter([
                {"satisfied": False, "confidence": 0.95, "reason": "row selected"},
                {"satisfied": True, "confidence": 0.99, "reason": "field focused"},
            ])

        def verify(self, before, after, expected_effect):
            return next(self.results)

    result = UIActionLoop(runtime, StaticVision(), Planner(), Verifier()).run(run_id="run", goal="focus field")

    assert result.status == "complete"
    assert result.steps == 2
    assert [item["status"] for item in result.history] == ["retry", "ok"]


def test_action_loop_supplies_recent_unverified_actions_to_the_next_plan(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())

    class Planner:
        def __init__(self):
            self.states = []
            self.plans = iter([
                {"action": "click", "target": "Start", "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "field focused", "confidence": 0.99},
                {"action": "complete", "target": "goal", "expected_effect": "done", "confidence": 0.99},
            ])

        def plan(self, observation, goal, state):
            self.states.append(state)
            return next(self.plans)

    class Verifier:
        def verify(self, before, after, expected_effect):
            return {"satisfied": False, "confidence": 0.95, "reason": "row selected"}

    planner = Planner()
    result = UIActionLoop(runtime, StaticVision(), planner, Verifier()).run(run_id="run", goal="focus Start")

    assert result.status == "complete"
    assert planner.states[1]["recent_actions"] == [{
        "action": "click", "target": "Start", "status": "retry", "verification_reason": "row selected",
    }]


def test_action_loop_stops_before_repeating_the_same_unverified_click_a_third_time(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())

    class Planner:
        def __init__(self):
            self.targets = iter(["Start", "row_1.Start", "Start field"])

        def plan(self, observation, goal, state):
            return {"action": "click", "target": next(self.targets), "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "field focused", "confidence": 0.99}

    class Verifier:
        def verify(self, before, after, expected_effect):
            return {"satisfied": False, "confidence": 0.95, "reason": "row selected"}

    with pytest.raises(Exception, match="repeated the same unverified action"):
        UIActionLoop(runtime, StaticVision(), Planner(), Verifier()).run(run_id="run", goal="focus Start")


def test_action_loop_rejects_a_forbidden_setup_target_before_dispatching(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 1000, 800)))
    runtime = RuntimeV2(CaptureProvider(tmp_path, windows), windows, DryRunBackend())

    class Planner:
        def __init__(self):
            self.plans = iter([
                {"action": "click", "target": "OK button", "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "dialog closes", "confidence": 0.99},
                {"action": "click", "target": "General Measurement", "point": {"space": "frame_norm", "x": 0.4, "y": 0.5}, "expected_effect": "dialog opens", "confidence": 0.99},
                {"action": "complete", "target": "goal", "expected_effect": "done", "confidence": 0.99},
            ])

        def plan(self, observation, goal, state):
            return next(self.plans)

    result = UIActionLoop(runtime, StaticVision(), Planner(), StaticVerifier()).run(
        run_id="run",
        goal="open General Measurement",
        forbidden_targets=("ok", "cancel", "apply", "run", "close"),
    )

    assert [item["status"] for item in result.history] == ["retry", "ok"]
    assert result.history[0]["verification"]["reason"] == "plan target is forbidden for this goal"


def test_ui_verifier_converts_observation_image_to_path(tmp_path: Path):
    class Qwen:
        image = None
        images = None

        def complete(self, *, prompt, image=None, images=None, schema, context=None):
            self.image = image
            self.images = images
            return {"satisfied": True, "confidence": 0.99, "reason": "ok"}

    qwen = Qwen()
    result = UIVerifierAgent(qwen).verify(None, SimpleNamespace(image=str(tmp_path / "after.png")), "done")

    assert result["satisfied"] is True
    assert qwen.images == [tmp_path / "after.png"]

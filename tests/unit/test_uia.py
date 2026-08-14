from types import SimpleNamespace

import pytest

from smartlab_xrd.cli import _prepare_native_target
from smartlab_xrd.domain.models import Observation
from smartlab_xrd.runtime.uia import UIAElement, UIAutomationProbe


def test_uia_focus_uses_the_target_window_focus_method():
    focused = []
    probe = UIAutomationProbe()
    probe._find_window = lambda target: SimpleNamespace(set_focus=lambda: focused.append(target))

    assert probe.focus("SmartLab Studio") is True
    assert focused == ["SmartLab Studio"]


def test_uia_focus_reports_missing_target_without_throwing():
    probe = UIAutomationProbe()
    probe._find_window = lambda target: None

    assert probe.focus("SmartLab Studio") is False


def test_uia_inspect_includes_the_top_level_window_for_modal_scoping():
    root = object()
    child = object()
    probe = UIAutomationProbe()
    probe._find_window = lambda target: root
    probe._controls = lambda window: [child]
    elements = {
        root: UIAElement("Rigaku SmartLab Studio II", "Window", "", (100, 100, 500, 400), True, 0.0),
        child: UIAElement("OK", "Button", "", (400, 340, 480, 380), True, 0.0),
    }
    probe._describe = lambda control: elements[control]

    result = probe.inspect("Rigaku SmartLab Studio II")

    assert [item["control_type"] for item in result["controls"]] == ["Window", "Button"]


def test_native_target_preflight_rejects_a_terminal_or_occluded_target():
    observation = Observation(
        frame_id="frame_1",
        image="frame.png",
        capture_rect_px=(0, 0, 100, 100),
        window_handle=1,
        window_rect_px=(0, 0, 100, 100),
        dpi=96,
        foreground=False,
        occlusion_ratio=1.0,
        target="SmartLab Studio",
    )
    runtime = SimpleNamespace(observe=lambda target: observation)
    probe = UIAutomationProbe()
    probe.focus = lambda target: False

    with pytest.raises(RuntimeError, match="not foreground"):
        _prepare_native_target(runtime, probe, "SmartLab Studio")


def test_native_target_preflight_does_not_permanently_focus_before_runtime_observation():
    observation = Observation(
        frame_id="frame_1",
        image="frame.png",
        capture_rect_px=(0, 0, 100, 100),
        window_handle=1,
        window_rect_px=(0, 0, 100, 100),
        dpi=96,
        foreground=True,
        occlusion_ratio=0.0,
        target="SmartLab Studio",
    )
    runtime = SimpleNamespace(observe=lambda target: observation)
    probe = UIAutomationProbe()
    probe.focus = lambda target: (_ for _ in ()).throw(AssertionError("preflight must use the runtime focus lease"))

    _prepare_native_target(runtime, probe, "SmartLab Studio")

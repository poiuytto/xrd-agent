from types import SimpleNamespace

import pytest

from smartlab_xrd.cli import _prepare_native_target
from smartlab_xrd.domain.models import Observation
from smartlab_xrd.runtime.uia import UIAutomationProbe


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

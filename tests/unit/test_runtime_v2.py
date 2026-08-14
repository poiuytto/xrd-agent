from pathlib import Path

import pytest

from smartlab_xrd.domain.errors import SafetyViolation, StaleActionError
from smartlab_xrd.domain.models import ActionCommand, Point
from smartlab_xrd.runtime.capture import CaptureProvider
from smartlab_xrd.runtime.executor import DryRunBackend, RuntimeV2
from smartlab_xrd.runtime.windows import StaticWindowProvider, WindowProvider, WindowSnapshot


def runtime(tmp_path: Path, *, foreground=True, occlusion=0.0):
    windows = StaticWindowProvider(WindowSnapshot(1, (100, 200, 1100, 1000), foreground, 96, occlusion))
    capture = CaptureProvider(tmp_path, windows)
    backend = DryRunBackend()
    return RuntimeV2(capture, windows, backend), backend


def test_frame_norm_is_converted_using_current_window_capture(tmp_path):
    runtime_v2, backend = runtime(tmp_path)
    observation = runtime_v2.observe()
    receipt = runtime_v2.dispatch(ActionCommand("run", "a1", observation.frame_id, "click", Point("frame_norm", 0.25, 0.5)))
    assert receipt.status == "ok"
    assert receipt.actual_point_px == (350, 600)
    assert backend.commands[0]["point_px"] == (350, 600)
    assert receipt.before_frame_id == observation.frame_id
    assert receipt.after_frame_id != observation.frame_id


def test_stale_frame_is_rejected(tmp_path):
    runtime_v2, _ = runtime(tmp_path)
    old = runtime_v2.observe()
    runtime_v2.observe()
    with pytest.raises(StaleActionError):
        runtime_v2.dispatch(ActionCommand("run", "a1", old.frame_id, "click", Point("frame_norm", 0.1, 0.1)))


def test_action_id_is_idempotent_but_not_reusable_for_other_command(tmp_path):
    runtime_v2, backend = runtime(tmp_path)
    observation = runtime_v2.observe()
    command = ActionCommand("run", "a1", observation.frame_id, "click", Point("frame_norm", 0.1, 0.1))
    first = runtime_v2.dispatch(command)
    duplicate = runtime_v2.dispatch(command)
    assert duplicate.status == "duplicate"
    assert len(backend.commands) == 1
    with pytest.raises(SafetyViolation):
        runtime_v2.dispatch(ActionCommand("run", "a1", observation.frame_id, "click", Point("frame_norm", 0.2, 0.2)))


def test_occlusion_and_unverified_run_are_blocked(tmp_path):
    runtime_v2, _ = runtime(tmp_path, occlusion=0.25)
    observation = runtime_v2.observe()
    with pytest.raises(SafetyViolation):
        runtime_v2.dispatch(ActionCommand("run", "a1", observation.frame_id, "click", Point("frame_norm", 0.1, 0.1)))

    visible, _ = runtime(tmp_path)
    observation = visible.observe()
    with pytest.raises(SafetyViolation):
        visible.dispatch(ActionCommand("run", "run1", observation.frame_id, "click", permit="run_scan", payload={"verified": False, "authorized": True}))


def test_window_move_invalidates_planned_action(tmp_path):
    windows = StaticWindowProvider(WindowSnapshot(1, (100, 200, 1100, 1000)))
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows)
    observation = runtime_v2.observe()
    windows.snapshot = WindowSnapshot(1, (120, 200, 1120, 1000))
    with pytest.raises(StaleActionError):
        runtime_v2.dispatch(ActionCommand("run", "a1", observation.frame_id, "click", Point("frame_norm", 0.1, 0.1)))


def test_dispatch_preserves_non_smartlab_target_for_after_observation(tmp_path):
    runtime_v2, _ = runtime(tmp_path)
    observation = runtime_v2.observe("local-target")

    receipt = runtime_v2.dispatch(ActionCommand("run", "local-click", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5)))

    assert receipt.evidence["after"]["target"] == "local-target"


def test_runtime_uses_configured_default_target_for_unqualified_observe(tmp_path: Path):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 100, 100), title="SmartLab Studio"))
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows, default_target="SmartLab Studio")

    observation = runtime_v2.observe()

    assert observation.target == "SmartLab Studio"
    assert observation.window_title == "SmartLab Studio"


def test_runtime_waits_for_ui_to_settle_before_capturing_after_frame(tmp_path: Path, monkeypatch):
    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 100, 100)))
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows, post_action_delay=0.25)
    sleeps = []
    monkeypatch.setattr("smartlab_xrd.runtime.executor.time.sleep", sleeps.append)
    observation = runtime_v2.observe()

    runtime_v2.dispatch(ActionCommand("run", "settle", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5)))

    assert sleeps == [0.25]


def test_runtime_recovers_focus_loss_before_dispatching(tmp_path: Path):
    class FocusFlappingWindow(WindowProvider):
        def __init__(self):
            self.calls = 0
            self.focused = False

        def locate(self, target):
            self.calls += 1
            if self.calls in {1, 2}:
                return WindowSnapshot(1, (0, 0, 100, 100), foreground=False)
            return WindowSnapshot(1, (0, 0, 100, 100), foreground=self.focused)

    windows = FocusFlappingWindow()
    runtime_v2 = RuntimeV2(
        CaptureProvider(tmp_path, windows),
        windows,
        focus_target=lambda target: setattr(windows, "focused", True) or True,
    )
    observation = runtime_v2.observe()

    receipt = runtime_v2.dispatch(ActionCommand("run", "focus-recovery", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5)))

    assert receipt.status == "ok"


def test_observe_temporarily_borrows_target_focus_and_restores_user_window(tmp_path: Path):
    class FocusAwareWindow(WindowProvider):
        active = False

        def locate(self, target):
            return WindowSnapshot(
                1,
                (0, 0, 100, 100),
                foreground=self.active,
                occlusion_ratio=0.0 if self.active else 1.0,
            )

    class Lease:
        def __init__(self, windows):
            self.windows = windows
            self.ensure_calls = 0
            self.restore_calls = 0

        def ensure(self):
            self.ensure_calls += 1
            self.windows.active = True
            return True

        def restore(self):
            self.restore_calls += 1
            self.windows.active = False

    class FocusManager:
        def __init__(self, windows):
            self.windows = windows
            self.leases = []

        def borrow(self, target):
            lease = Lease(self.windows)
            self.leases.append((target, lease))
            return lease

    windows = FocusAwareWindow()
    manager = FocusManager(windows)
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows, focus_manager=manager)

    observation = runtime_v2.observe("SmartLab Studio")

    assert observation.foreground is True
    assert observation.occlusion_ratio == 0.0
    assert windows.active is False
    assert manager.leases[0][0] == "SmartLab Studio"
    assert manager.leases[0][1].ensure_calls == 1
    assert manager.leases[0][1].restore_calls == 1


def test_dispatch_reacquires_focus_for_verification_then_restores_latest_user_window(tmp_path: Path, monkeypatch):
    class FocusAwareWindow(WindowProvider):
        active = False

        def locate(self, target):
            return WindowSnapshot(
                1,
                (0, 0, 100, 100),
                foreground=self.active,
                occlusion_ratio=0.0 if self.active else 1.0,
            )

    class Lease:
        def __init__(self, windows):
            self.windows = windows
            self.ensure_calls = 0
            self.restore_calls = 0

        def ensure(self):
            self.ensure_calls += 1
            self.windows.active = True
            return True

        def restore(self):
            self.restore_calls += 1
            self.windows.active = False

    class FocusManager:
        def __init__(self, windows):
            self.windows = windows
            self.leases = []

        def borrow(self, target):
            lease = Lease(self.windows)
            self.leases.append(lease)
            return lease

    windows = FocusAwareWindow()
    manager = FocusManager(windows)
    runtime_v2 = RuntimeV2(
        CaptureProvider(tmp_path, windows),
        windows,
        post_action_delay=0.25,
        focus_manager=manager,
    )
    observation = runtime_v2.observe()
    manager.leases.clear()

    # Simulate the user selecting another application while SmartLab is settling.
    def settle(_delay):
        assert windows.active is False

    monkeypatch.setattr("smartlab_xrd.runtime.executor.time.sleep", settle)
    receipt = runtime_v2.dispatch(
        ActionCommand("run", "borrow-focus", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5))
    )

    assert receipt.status == "ok"
    assert receipt.evidence["after"]["foreground"] is True
    assert len(manager.leases) == 1
    assert manager.leases[0].ensure_calls == 3
    assert manager.leases[0].restore_calls == 2
    assert windows.active is False


def test_dispatch_rejects_failed_focus_reacquisition_for_evidence(tmp_path: Path):
    class Windows(WindowProvider):
        active = False

        def locate(self, target):
            return WindowSnapshot(1, (0, 0, 100, 100), foreground=self.active, occlusion_ratio=0.0 if self.active else 1.0)

    class Lease:
        ensure_calls = 0

        def ensure(self):
            self.ensure_calls += 1
            windows.active = self.ensure_calls < 3
            return windows.active

        def restore(self):
            windows.active = False

    class Manager:
        def borrow(self, target):
            return Lease()

    windows = Windows()
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows, focus_manager=Manager())
    observation = runtime_v2.observe()
    # Dispatch focus and the send-time guard succeed; evidence reacquisition fails.
    with pytest.raises(SafetyViolation, match="evidence capture"):
        runtime_v2.dispatch(ActionCommand("run", "failed-evidence-focus", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5)))


def test_dispatch_backend_guard_refuses_input_if_target_focus_is_lost_at_send_time(tmp_path: Path):
    class Lease:
        calls = 0

        def ensure(self):
            self.calls += 1
            return self.calls < 2

        def restore(self):
            pass

    class Manager:
        def borrow(self, target):
            return Lease()

    windows = StaticWindowProvider(WindowSnapshot(1, (0, 0, 100, 100)))
    backend = DryRunBackend()
    runtime_v2 = RuntimeV2(CaptureProvider(tmp_path, windows), windows, backend, focus_manager=Manager())
    observation = runtime_v2.observe()

    with pytest.raises(SafetyViolation, match="immediately before input"):
        runtime_v2.dispatch(ActionCommand("run", "guard-failed", observation.frame_id, "click", Point("frame_norm", 0.5, 0.5)))

    assert backend.commands == []

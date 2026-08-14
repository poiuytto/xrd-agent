from __future__ import annotations

from pathlib import Path

from .executor import RuntimeV2
from .native_capture import WindowsCaptureProvider
from .native_input import WindowsInputBackend
from .windows import Win32FocusManager, Win32WindowProvider


def build_windows_runtime(artifact_dir: Path, *, title_contains: str = "SmartLab Studio", max_occlusion: float = 0.0, post_action_delay: float = 0.8, focus_target=None) -> RuntimeV2:
    """Build the real instrument-host runtime; it never starts the legacy runtime."""
    windows = Win32WindowProvider(title_contains=title_contains)
    capture = WindowsCaptureProvider(artifact_dir, windows)
    backend = WindowsInputBackend()
    focus_manager = Win32FocusManager(windows, focus_target=focus_target)
    return RuntimeV2(
        capture,
        windows,
        backend,
        max_occlusion=max_occlusion,
        default_target=title_contains,
        post_action_delay=post_action_delay,
        focus_target=focus_target,
        focus_manager=focus_manager,
    )

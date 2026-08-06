from __future__ import annotations

import os
from pathlib import Path

from ..domain.models import Observation
from .capture import CaptureProvider
from .windows import WindowProvider


class WindowsCaptureProvider(CaptureProvider):
    """Capture the live SmartLab window, including any visible local obstruction."""

    def __init__(self, artifact_dir: Path, windows: WindowProvider) -> None:
        if os.name != "nt":
            raise RuntimeError("WindowsCaptureProvider is available only on Windows")
        super().__init__(artifact_dir, windows)

    def observe(self, target: str = "smartlab") -> Observation:
        window = self.windows.locate(target)
        self._counter += 1
        frame_id = f"frame_{self._counter:06d}"
        frame_dir = self.artifact_dir / "frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        image = frame_dir / f"{frame_id}.png"
        self._capture_window(window.rect_px, image)
        return Observation(
            frame_id=frame_id,
            image=str(image),
            capture_rect_px=window.rect_px,
            window_handle=window.handle,
            window_rect_px=window.rect_px,
            dpi=window.dpi,
            foreground=window.foreground,
            occlusion_ratio=window.occlusion_ratio,
            target=target,
            window_title=window.title,
        )

    @staticmethod
    def _capture_window(rect: tuple[int, int, int, int], destination: Path) -> None:
        try:
            from PIL import ImageGrab
        except ImportError as exc:
            raise RuntimeError("real Windows capture requires Pillow; install smartlab-xrd-agent[windows]") from exc
        left, top, right, bottom = rect
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True, include_layered_windows=True)
        image.save(destination, format="PNG")

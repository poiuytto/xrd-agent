from __future__ import annotations

from pathlib import Path
from typing import Callable

from ..domain.models import Observation
from .windows import WindowProvider


class CaptureProvider:
    """Capture seam. The default implementation writes a tiny replay placeholder."""

    def __init__(self, artifact_dir: Path, windows: WindowProvider, image_factory: Callable[[Path], None] | None = None) -> None:
        self.artifact_dir = artifact_dir
        self.windows = windows
        self.image_factory = image_factory or self._placeholder
        self._counter = 0

    def observe(self, target: str = "smartlab") -> Observation:
        window = self.windows.locate(target)
        self._counter += 1
        frame_id = f"frame_{self._counter:06d}"
        frame_dir = self.artifact_dir / "frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        image = frame_dir / f"{frame_id}.png"
        self.image_factory(image)
        left, top, right, bottom = window.rect_px
        return Observation(
            frame_id=frame_id,
            image=str(image),
            capture_rect_px=(left, top, right, bottom),
            window_handle=window.handle,
            window_rect_px=window.rect_px,
            dpi=window.dpi,
            foreground=window.foreground,
            occlusion_ratio=window.occlusion_ratio,
            target=target,
            window_title=window.title,
        )

    @staticmethod
    def _placeholder(path: Path) -> None:
        # A valid 1x1 transparent PNG keeps dry-run/replay artifacts inspectable without PIL.
        path.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"))

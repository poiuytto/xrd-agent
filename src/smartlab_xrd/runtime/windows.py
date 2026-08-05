from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WindowSnapshot:
    handle: int | None
    rect_px: tuple[int, int, int, int]
    foreground: bool = True
    dpi: int = 96
    occlusion_ratio: float = 0.0


class WindowProvider:
    """Small seam for native window enumeration; production adapters can use Win32/UIA."""

    def locate(self, target: str) -> WindowSnapshot:
        raise NotImplementedError


class StaticWindowProvider(WindowProvider):
    def __init__(self, snapshot: WindowSnapshot) -> None:
        self.snapshot = snapshot

    def locate(self, target: str) -> WindowSnapshot:
        return self.snapshot

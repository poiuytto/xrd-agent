from __future__ import annotations

from .executor import RuntimeV2


class RuntimeServer:
    """Thin seam for a future local HTTP process; business code uses the same methods."""

    def __init__(self, runtime: RuntimeV2) -> None:
        self.runtime = runtime

    def observe(self, target: str = "smartlab"):
        return self.runtime.observe(target)

    def dispatch(self, command):
        return self.runtime.dispatch(command)

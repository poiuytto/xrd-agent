from __future__ import annotations

from typing import Any


class UIAutomationProbe:
    """Optional UI Automation seam; unavailable platforms return no controls."""

    def inspect(self, target: str) -> dict[str, Any]:
        return {"target": target, "available": False, "controls": []}

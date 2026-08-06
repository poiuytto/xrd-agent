from __future__ import annotations

from pathlib import Path
from typing import Any

from ..qwen.contracts import UI_STATE_SCHEMA


class VisionStateAgent:
    def __init__(self, qwen) -> None:
        self.qwen = qwen

    def observe(self, observation) -> dict[str, Any]:
        return self.qwen.complete(
            prompt=(
                "Inspect the current SmartLab UI screenshot. Return only structured UI state. "
                "Identify the current screen, visible controls and values, any blocking modal, "
                "and your confidence. Do not propose an action."
            ),
            image=Path(observation.image),
            schema=UI_STATE_SCHEMA,
            context={"agent": "VisionStateAgent"},
        )

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..qwen.contracts import UI_STATE_SCHEMA


class VisionStateAgent:
    def __init__(self, qwen) -> None:
        self.qwen = qwen

    def observe(self, observation) -> dict[str, Any]:
        return self.qwen.complete(prompt="识别 SmartLab 当前界面，只输出结构化 UI 状态。", image=Path(observation.image), schema=UI_STATE_SCHEMA)

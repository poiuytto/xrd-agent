from __future__ import annotations

from pathlib import Path

from ..qwen.contracts import ACTION_SCHEMA


class UIPlannerAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def plan(self, observation, goal: str, state: dict) -> dict:
        result = self.qwen.complete(prompt=f"目标：{goal}\n当前状态：{state}\n只规划一个原子 GUI 动作。", image=Path(observation.image), schema=ACTION_SCHEMA)
        if float(result["confidence"]) < self.min_confidence:
            raise ValueError("planner confidence is below the configured threshold")
        if result["action"] in {"click", "double_click"} and "point" not in result:
            raise ValueError("click plans must include a frame_norm point")
        return result

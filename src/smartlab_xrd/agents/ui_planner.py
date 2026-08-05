from __future__ import annotations

from pathlib import Path

from ..qwen.contracts import ACTION_SCHEMA


class UIPlannerAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def plan(self, observation, goal: str, state: dict) -> dict:
        prompt = (
            f"目标：{goal}\n当前状态：{state}\n只规划一个原子 GUI 动作。"
            "必须返回 action、target、expected_effect、confidence。"
            "click 或 double_click 必须额外返回 point，point.space 必须是 frame_norm，x/y 必须在 0 到 1 之间。"
            "只输出 JSON，不要输出解释或 Markdown。"
        )
        for attempt in range(2):
            result = self.qwen.complete(prompt=prompt, image=Path(observation.image), schema=ACTION_SCHEMA)
            if float(result["confidence"]) < self.min_confidence:
                raise ValueError("planner confidence is below the configured threshold")
            if result["action"] in {"click", "double_click"} and "point" not in result:
                if attempt == 0:
                    prompt += " 上一条 click 动作缺少 point；请重新输出，并给出按钮中心的 frame_norm 坐标。"
                    continue
                raise ValueError("click plans must include a frame_norm point after retry")
            return result
        raise ValueError("planner did not produce an action")

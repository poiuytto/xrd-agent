from __future__ import annotations

from pathlib import Path

from ..qwen.contracts import ACTION_SCHEMA


class UIPlannerAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def plan(self, observation, goal: str, state: dict) -> dict:
        prompt = (
            f"Goal: {goal}\nCurrent structured state: {state}\n"
            "Plan exactly one atomic GUI action. Prefer an existing visible control. "
            "If the goal is already satisfied, return action=complete instead of repeating a button click. "
            "Return action, target, expected_effect, and confidence. "
            "For click or double_click, also return a point with space=frame_norm and x/y in [0,1]. "
            "For type_text, return text. Before type_text, the target field must already be focused; "
            "if it is not focused, plan a click on that field first. For press, return one key name. "
            "For hotkey, return keys as a non-empty array using only letters, digits, or named keys "
            "ctrl, alt, shift, win, tab, enter, esc, space, arrows, home, end, delete, or f1-f12; "
            "do not include punctuation characters or comma separators as array items. "
            "Return only JSON, without Markdown or explanation."
        )
        for attempt in range(2):
            result = self.qwen.complete(
                prompt=prompt,
                image=Path(observation.image),
                schema=ACTION_SCHEMA,
                context={"agent": "UIPlannerAgent"},
            )
            if float(result["confidence"]) < self.min_confidence:
                raise ValueError("planner confidence is below the configured threshold")
            if result["action"] in {"click", "double_click"} and "point" not in result:
                if attempt == 0:
                    prompt += " The previous click action was missing point. Retry with the button center as normalized frame_norm x/y."
                    continue
                raise ValueError("click plans must include a frame_norm point after retry")
            if _should_open_general_measurement(goal, result):
                result = {
                    **result,
                    "action": "double_click",
                    "expected_effect": result.get(
                        "expected_effect", "General Measurement configuration is open"
                    ),
                }
            return result
        raise ValueError("planner did not produce an action")


def _should_open_general_measurement(goal: str, plan: dict) -> bool:
    target = str(plan.get("target", "")).casefold()
    goal_text = str(goal).casefold()
    effect = str(plan.get("expected_effect", "")).casefold()
    return (
        plan.get("action") == "click"
        and "general measurement" in target
        and any(token in f"{goal_text} {effect}" for token in ("open", "打开", "configure", "配置"))
    )

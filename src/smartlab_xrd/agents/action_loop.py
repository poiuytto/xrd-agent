from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..domain.errors import SafetyViolation
from ..domain.models import ActionCommand, Observation, Point


@dataclass(frozen=True)
class UIActionLoopResult:
    status: str
    steps: int
    history: list[dict[str, Any]] = field(default_factory=list)


class UIActionLoop:
    """Execute one Qwen-planned atomic action per observation/verification cycle."""

    def __init__(self, runtime, vision, planner, verifier) -> None:
        self.runtime = runtime
        self.vision = vision
        self.planner = planner
        self.verifier = verifier

    def run(self, *, run_id: str, goal: str, max_steps: int = 20) -> UIActionLoopResult:
        history: list[dict[str, Any]] = []
        for step in range(1, max_steps + 1):
            before = self.runtime.observe()
            state = self.vision.observe(before)
            plan = self.planner.plan(before, goal, state)
            if plan["action"] == "complete":
                return UIActionLoopResult("complete", step - 1, history)
            command = self._command(run_id, step, before, plan)
            receipt = self.runtime.dispatch(command)
            after = Observation.from_dict(receipt.evidence["after"])
            verification = self.verifier.verify(before, after, plan["expected_effect"])
            record = {"step": step, "plan": plan, "receipt": receipt.to_dict(), "verification": verification}
            history.append(record)
            if not verification.get("satisfied", False):
                raise SafetyViolation(f"UI postcondition failed: {verification.get('reason', 'unknown reason')}")
        raise SafetyViolation(f"UI action loop exceeded max_steps={max_steps}")

    @staticmethod
    def _command(run_id: str, step: int, observation: Observation, plan: dict[str, Any]) -> ActionCommand:
        point = Point.from_dict(plan["point"]) if "point" in plan else None
        action = plan["action"]
        payload: dict[str, Any] = {}
        for key in ("text", "key", "keys"):
            if key in plan:
                payload[key] = plan[key]
        return ActionCommand(run_id, f"action_{step:06d}", observation.frame_id, action, point, payload=payload)

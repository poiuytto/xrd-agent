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

    def __init__(self, runtime, vision, planner, verifier, locator=None, *, locator_min_confidence: float = 0.8, on_action=None) -> None:
        self.runtime = runtime
        self.vision = vision
        self.planner = planner
        self.verifier = verifier
        self.locator = locator
        self.locator_min_confidence = locator_min_confidence
        self.on_action = on_action

    def run(self, *, run_id: str, goal: str, max_steps: int = 20, semantic_target: tuple[str, ...] | None = None) -> UIActionLoopResult:
        history: list[dict[str, Any]] = []
        for step in range(1, max_steps + 1):
            plan = {}
            try:
                before, plan = self.plan_action(goal, semantic_target=semantic_target)
                if plan["action"] == "complete":
                    return UIActionLoopResult("complete", step - 1, history)
                receipt, verification = self.execute_plan(
                    run_id=f"{run_id}:action_{step:06d}",
                    before=before,
                    plan=plan,
                    require_satisfied=False,
                )
                status = "ok" if verification.get("satisfied", False) else "retry"
                record = {"step": step, "status": status, "plan": plan, "receipt": receipt.to_dict(), "verification": verification}
                history.append(record)
                if self.on_action is not None:
                    self.on_action(record)
                if not verification.get("satisfied", False):
                    continue
            except Exception as exc:
                if self.on_action is not None:
                    self.on_action({"step": step, "status": "failed", "plan": plan, "error": str(exc)})
                raise
        raise SafetyViolation(f"UI action loop exceeded max_steps={max_steps}")

    def plan_action(self, goal: str, *, semantic_target: tuple[str, ...] | None = None):
        before = self.runtime.observe()
        if semantic_target and self.locator is not None:
            located_plan = self.locator.plan_click(before, semantic_target, goal)
            if located_plan is not None and float(located_plan.get("confidence", 0.0)) >= self.locator_min_confidence:
                return before, located_plan
        state = self.vision.observe(before)
        return before, self.planner.plan(before, goal, state)

    def execute_plan(self, *, run_id: str, before: Observation, plan: dict[str, Any], permit: str = "low_risk_ui_action", payload_extra: dict[str, Any] | None = None, require_satisfied: bool = True):
        if plan["action"] == "complete":
            raise SafetyViolation("cannot execute a complete plan")
        command = self._command(run_id, before, plan, permit=permit, payload_extra=payload_extra)
        receipt = self.runtime.dispatch(command)
        after = Observation.from_dict(receipt.evidence["after"])
        verification = self.verifier.verify(before, after, plan["expected_effect"])
        if require_satisfied and not verification.get("satisfied", False):
            raise SafetyViolation(f"UI postcondition failed: {verification.get('reason', 'unknown reason')}")
        return receipt, verification

    @staticmethod
    def _command(run_id: str, observation: Observation, plan: dict[str, Any], *, permit: str, payload_extra: dict[str, Any] | None = None) -> ActionCommand:
        point = Point.from_dict(plan["point"]) if "point" in plan else None
        action = plan["action"]
        payload: dict[str, Any] = {}
        for key in ("text", "key", "keys"):
            if key in plan:
                payload[key] = plan[key]
        payload.update(payload_extra or {})
        return ActionCommand(run_id, run_id, observation.frame_id, action, point, permit=permit, payload=payload)

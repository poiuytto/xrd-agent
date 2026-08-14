from __future__ import annotations

import re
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

    def __init__(
        self,
        runtime,
        vision,
        planner,
        verifier,
        locator=None,
        *,
        locator_min_confidence: float = 0.8,
        max_repeated_unverified_action: int = 2,
        on_action=None,
        on_lifecycle=None,
    ) -> None:
        self.runtime = runtime
        self.vision = vision
        self.planner = planner
        self.verifier = verifier
        self.locator = locator
        self.locator_min_confidence = locator_min_confidence
        self.max_repeated_unverified_action = max_repeated_unverified_action
        self.on_action = on_action
        self.on_lifecycle = on_lifecycle

    def run(
        self,
        *,
        run_id: str,
        goal: str,
        max_steps: int = 20,
        semantic_target: tuple[str, ...] | None = None,
        forbidden_targets: tuple[str, ...] = (),
    ) -> UIActionLoopResult:
        history: list[dict[str, Any]] = []
        for step in range(1, max_steps + 1):
            plan = {}
            try:
                self._emit_lifecycle({"stage": "planning", "step": step, "goal": goal})
                before, plan = self.plan_action(goal, semantic_target=semantic_target, history=history)
                self._emit_lifecycle({"stage": "planned", "step": step, "plan": plan, "observation": before.to_dict()})
                if plan["action"] == "complete":
                    return UIActionLoopResult("complete", step - 1, history)
                if _targets_forbidden(plan.get("target"), forbidden_targets):
                    self._reject_stalled_plan(plan, history)
                    record = {
                        "step": step,
                        "status": "retry",
                        "plan": plan,
                        "verification": {
                            "satisfied": False,
                            "confidence": 1.0,
                            "reason": "plan target is forbidden for this goal",
                        },
                    }
                    history.append(record)
                    if self.on_action is not None:
                        self.on_action(record)
                    continue
                self._reject_stalled_plan(plan, history)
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
                self._emit_lifecycle({"stage": "failed", "step": step, "plan": plan, "error": str(exc)})
                if self.on_action is not None:
                    self.on_action({"step": step, "status": "failed", "plan": plan, "error": str(exc)})
                raise
        raise SafetyViolation(f"UI action loop exceeded max_steps={max_steps}")

    def plan_action(
        self,
        goal: str,
        *,
        semantic_target: tuple[str, ...] | None = None,
        expected_effect: str | None = None,
        history: list[dict[str, Any]] | None = None,
    ):
        before = self.runtime.observe()
        if semantic_target and self.locator is not None:
            located_plan = self.locator.plan_click(before, semantic_target, expected_effect or goal)
            if located_plan is not None and float(located_plan.get("confidence", 0.0)) >= self.locator_min_confidence:
                return before, located_plan
        state = dict(self.vision.observe(before))
        recent_actions = self._recent_actions(history or [])
        if recent_actions:
            state["recent_actions"] = recent_actions
        return before, self.planner.plan(before, goal, state)

    def execute_plan(self, *, run_id: str, before: Observation, plan: dict[str, Any], permit: str = "low_risk_ui_action", payload_extra: dict[str, Any] | None = None, require_satisfied: bool = True):
        if plan["action"] == "complete":
            raise SafetyViolation("cannot execute a complete plan")
        command = self._command(run_id, before, plan, permit=permit, payload_extra=payload_extra)
        self._emit_lifecycle({"stage": "dispatching", "run_id": run_id, "plan": plan, "before": before.to_dict()})
        receipt = self.runtime.dispatch(command)
        after = Observation.from_dict(receipt.evidence["after"])
        self._emit_lifecycle({
            "stage": "verifying",
            "run_id": run_id,
            "plan": plan,
            "before": before.to_dict(),
            "after": after.to_dict(),
        })
        verification = self.verifier.verify(before, after, plan["expected_effect"])
        self._emit_lifecycle({
            "stage": "completed",
            "run_id": run_id,
            "plan": plan,
            "after": after.to_dict(),
            "verification": verification,
        })
        if require_satisfied and not verification.get("satisfied", False):
            raise SafetyViolation(f"UI postcondition failed: {verification.get('reason', 'unknown reason')}")
        return receipt, verification

    def _emit_lifecycle(self, record: dict[str, Any]) -> None:
        if self.on_lifecycle is not None:
            try:
                self.on_lifecycle(record)
            except Exception:
                pass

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

    def _reject_stalled_plan(self, plan: dict[str, Any], history: list[dict[str, Any]]) -> None:
        """Fail closed when a vision-only plan keeps repeating a known non-result."""
        if plan.get("action") not in {"click", "double_click", "press", "hotkey"}:
            return
        signature = self._plan_signature(plan)
        repeated = sum(
            1
            for item in history
            if item.get("status") == "retry" and self._plan_signature(item.get("plan", {})) == signature
        )
        if repeated >= self.max_repeated_unverified_action:
            raise SafetyViolation(
                "UI planner repeated the same unverified action "
                f"{repeated + 1} times: action={plan.get('action')!r}, target={plan.get('target')!r}. "
                "Stopping before additional input; inspect the saved action artifacts and use UIA/OCR evidence to define the next edit gesture."
            )

    @staticmethod
    def _recent_actions(history: list[dict[str, Any]], limit: int = 4) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in history[-limit:]:
            plan = item.get("plan", {})
            verification = item.get("verification", {})
            result.append({
                "action": plan.get("action"),
                "target": plan.get("target"),
                "status": item.get("status"),
                "verification_reason": verification.get("reason"),
            })
        return result

    @staticmethod
    def _plan_signature(plan: dict[str, Any]) -> tuple[Any, ...]:
        point = plan.get("point") or {}
        if plan.get("action") in {"click", "double_click"}:
            # Model wording for a cell varies ("Start", "row_1.Start",
            # "Start field") even when it is clicking the same pixels.
            return (
                plan.get("action"),
                point.get("space"),
                round(float(point.get("x", -1)), 3),
                round(float(point.get("y", -1)), 3),
            )
        return (
            plan.get("action"),
            str(plan.get("target", "")).strip().casefold(),
            point.get("space"),
            round(float(point.get("x", -1)), 3),
            round(float(point.get("y", -1)), 3),
            plan.get("key"),
            tuple(plan.get("keys", [])) if isinstance(plan.get("keys"), list) else None,
        )


def _targets_forbidden(target: Any, forbidden_targets: tuple[str, ...]) -> bool:
    words = set(re.findall(r"[a-z0-9]+", str(target or "").casefold()))
    return any(str(value).casefold() in words for value in forbidden_targets)

from __future__ import annotations

from ..qwen.contracts import SCAN_PLAN_REVIEW_SCHEMA


class ScanPlanReviewAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def review(self, *, sample: dict, advice: dict) -> dict:
        decision = self.qwen.complete(
            prompt=(
                "Review whether the Xtalyst Scan Advisor fine-scan parameters are safe and "
                f"consistent with the sample and measurement goal. Sample: {sample}. Advice: {advice}. "
                "Return only JSON with approved, confidence, and reason."
            ),
            schema=SCAN_PLAN_REVIEW_SCHEMA,
            context={"agent": "ScanPlanReviewAgent"},
        )
        if float(decision["confidence"]) < self.min_confidence:
            return {**decision, "approved": False, "reason": "review confidence below threshold"}
        return decision

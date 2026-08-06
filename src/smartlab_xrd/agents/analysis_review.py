from __future__ import annotations

from ..qwen.contracts import ANALYSIS_REVIEW_SCHEMA


class AnalysisReviewAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def review(self, result: dict) -> dict:
        decision = self.qwen.complete(
            prompt=(
                "Review the Xtalyst analysis result and choose exactly one decision: "
                f"complete, repeat_cycle, or manual_review. Result: {result}. Return only JSON."
            ),
            schema=ANALYSIS_REVIEW_SCHEMA,
            context={"agent": "AnalysisReviewAgent"},
        )
        if float(decision["confidence"]) < self.min_confidence:
            decision = {**decision, "decision": "manual_review", "reason": "review confidence below threshold"}
        return decision

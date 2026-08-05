from __future__ import annotations

from ..qwen.contracts import SCAN_PLAN_REVIEW_SCHEMA


class ScanPlanReviewAgent:
    def __init__(self, qwen, min_confidence: float = 0.8) -> None:
        self.qwen, self.min_confidence = qwen, min_confidence

    def review(self, *, sample: dict, advice: dict) -> dict:
        decision = self.qwen.complete(
            prompt=f"审核 Xtalyst Scan Advisor 精扫参数是否符合样品和测量目标。样品：{sample}。建议：{advice}。只输出 JSON。",
            schema=SCAN_PLAN_REVIEW_SCHEMA,
        )
        if float(decision["confidence"]) < self.min_confidence:
            return {**decision, "approved": False, "reason": "review confidence below threshold"}
        return decision

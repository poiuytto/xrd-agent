from pathlib import Path


class UIVerifierAgent:
    def __init__(self, qwen) -> None:
        self.qwen = qwen

    def verify(self, before, after, expected_effect: str) -> dict:
        return self.qwen.complete(prompt=f"比较动作前后 frame，判断后置条件是否满足：{expected_effect}", image=Path(after.image), schema={"type": "object", "required": ["satisfied", "confidence", "reason"], "properties": {"satisfied": {"type": "boolean"}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}, "reason": {"type": "string"}}})

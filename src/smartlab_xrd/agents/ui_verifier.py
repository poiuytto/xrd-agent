from pathlib import Path


class UIVerifierAgent:
    def __init__(self, qwen) -> None:
        self.qwen = qwen

    def verify(self, before, after, expected_effect: str) -> dict:
        return self.qwen.complete(
            prompt=(
                "Compare the action result screenshot with the expected postcondition. "
                f"Determine whether this condition is satisfied: {expected_effect}. "
                "Return only JSON with satisfied, confidence, and reason."
            ),
            images=[Path(before.image), Path(after.image)] if before is not None else [Path(after.image)],
            schema={
                "type": "object",
                "required": ["satisfied", "confidence", "reason"],
                "properties": {
                    "satisfied": {"type": "boolean"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "reason": {"type": "string"},
                },
            },
            context={"agent": "UIVerifierAgent"},
        )

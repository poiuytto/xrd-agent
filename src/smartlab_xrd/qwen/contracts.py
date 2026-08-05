from __future__ import annotations

from typing import Any

from ..domain.errors import SafetyViolation

UI_STATE_SCHEMA = {
    "type": "object",
    "required": ["screen", "controls", "blocking_modal", "confidence"],
    "properties": {"screen": {"type": "string"}, "controls": {"type": "object"}, "blocking_modal": {}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
}
ACTION_SCHEMA = {
    "type": "object",
    "required": ["action", "target", "expected_effect", "confidence"],
    "properties": {"action": {"type": "string", "enum": ["click", "double_click", "type_text", "press", "hotkey", "complete"]}, "target": {"type": "string"}, "point": {"type": "object"}, "expected_effect": {"type": "string"}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}, "text": {"type": "string"}, "key": {"type": "string"}, "keys": {"type": "array"}},
}
ANALYSIS_REVIEW_SCHEMA = {
    "type": "object",
    "required": ["decision", "confidence", "reason"],
    "properties": {"decision": {"type": "string", "enum": ["complete", "repeat_cycle", "manual_review"]}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}, "reason": {"type": "string"}},
}
SCAN_PLAN_REVIEW_SCHEMA = {
    "type": "object",
    "required": ["approved", "confidence", "reason"],
    "properties": {"approved": {"type": "boolean"}, "confidence": {"type": "number", "minimum": 0, "maximum": 1}, "reason": {"type": "string"}},
}


def validate_contract(payload: dict[str, Any], schema: dict[str, Any]) -> None:
    missing = [key for key in schema.get("required", []) if key not in payload]
    if missing:
        raise SafetyViolation(f"Qwen contract missing required fields: {missing}")
    properties = schema.get("properties", {})
    for key, rule in properties.items():
        if key not in payload or not isinstance(rule, dict):
            continue
        value = payload[key]
        kind = rule.get("type")
        if kind == "string" and not isinstance(value, str):
            raise SafetyViolation(f"Qwen field {key} must be a string")
        if kind == "number" and (not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 1):
            raise SafetyViolation(f"Qwen field {key} must be a confidence number")
        if "enum" in rule and value not in rule["enum"]:
            raise SafetyViolation(f"Qwen field {key} has an unsupported value")
    if "point" in payload:
        point = payload["point"]
        if not isinstance(point, dict) or point.get("space") != "frame_norm" or not all(0 <= float(point.get(name, -1)) <= 1 for name in ("x", "y")):
            raise SafetyViolation("Qwen point must be frame_norm and normalized")

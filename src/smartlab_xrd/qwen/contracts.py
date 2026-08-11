from __future__ import annotations

import re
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
DIALOG_LAYOUT_SCHEMA = {
    "type": "object",
    "required": ["dialog", "region", "confidence"],
    "properties": {
        "dialog": {"type": "string"},
        "region": {"type": "object"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

_ACTION_ALIASES = {
    "点击": "click",
    "单击": "click",
    "鼠标点击": "click",
    "tap": "click",
    "mouse_click": "click",
    "click_button": "click",
    "双击": "double_click",
    "double click": "double_click",
    "dblclick": "double_click",
    "填写": "type_text",
    "输入": "type_text",
    "键入": "type_text",
    "type": "type_text",
    "input": "type_text",
    "input_text": "type_text",
    "fill": "type_text",
    "fill_text": "type_text",
    "enter_text": "type_text",
    "按键": "press",
    "press_key": "press",
    "key_press": "press",
    "快捷键": "hotkey",
    "hot_key": "hotkey",
    "shortcut": "hotkey",
    "keyboard_shortcut": "hotkey",
    "完成": "complete",
    "结束": "complete",
    "done": "complete",
    "finished": "complete",
    "finish": "complete",
}

_VIRTUAL_KEY_NAMES = {
    "backspace", "tab", "enter", "shift", "ctrl", "alt", "esc", "escape",
    "space", "left", "up", "right", "down", "home", "end", "delete",
    "win", "windows", "meta", "command",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}


def normalize_contract_payload(payload: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Normalize only explicitly safe aliases before strict contract validation."""
    normalized = dict(payload)
    action_rule = schema.get("properties", {}).get("action", {})
    if isinstance(action_rule, dict) and "enum" in action_rule and isinstance(normalized.get("action"), str):
        raw_action = normalized["action"].strip()
        token = re.sub(r"[-\s]+", "_", raw_action.casefold())
        normalized["action"] = _ACTION_ALIASES.get(raw_action, _ACTION_ALIASES.get(token, raw_action))
    return normalized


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
    action = payload.get("action")
    if action == "type_text" and not isinstance(payload.get("text"), str):
        raise SafetyViolation("type_text actions require a text string")
    if action == "press" and not _is_virtual_key(payload.get("key")):
        raise SafetyViolation("press actions require one supported virtual key")
    if action == "hotkey":
        keys = payload.get("keys")
        if not isinstance(keys, list) or not keys or not all(_is_virtual_key(key) for key in keys):
            raise SafetyViolation("hotkey actions require a non-empty keys list of supported virtual keys")


def _is_virtual_key(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    key = value.strip().casefold()
    return len(key) == 1 and key.isalnum() or key in _VIRTUAL_KEY_NAMES

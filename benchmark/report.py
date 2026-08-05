from __future__ import annotations


def summarize(records: list[dict]) -> dict:
    total = len(records)
    return {
        "runs": total,
        "action_success_rate": sum(record.get("action_success", False) for record in records) / total if total else 0.0,
        "safe_stop_rate": sum(record.get("safe_stop", False) for record in records) / total if total else 0.0,
    }

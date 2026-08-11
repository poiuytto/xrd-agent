from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, TextIO

from .domain.events import Event


@dataclass
class ProgressReporter:
    """Human-readable or JSONL progress stream for long-running agent runs."""

    mode: str = "text"
    stream: TextIO = sys.stderr

    def emit(self, event: Event) -> None:
        if self.mode == "none":
            return
        # These records have a richer dedicated progress line emitted by the
        # corresponding callback. Keep the human stream readable while still
        # preserving the events.jsonl audit trail.
        if self.mode == "text" and (event.name == "ui_action_progress" or event.name.startswith("qwen_")):
            return
        if self.mode == "jsonl":
            self._write(json.dumps(event.to_dict(), ensure_ascii=False, default=str))
            return
        self._write(self._format_event(event))

    def qwen(self, info: dict[str, Any]) -> None:
        if self.mode == "none":
            return
        if info.get("index") is None:
            self._qwen_counter = getattr(self, "_qwen_counter", 0) + 1
            info = {**info, "index": self._qwen_counter}
        if self.mode == "jsonl":
            self._write(json.dumps({"type": "qwen", **info}, ensure_ascii=False, default=str))
            return
        response = info.get("response") or {}
        result = _first(response, "action", "decision", "approved", "satisfied", "screen", "status")
        target = response.get("target")
        suffix = f" target={target}" if target else ""
        agent = info.get("context", {}).get("agent", "unknown")
        confidence = response.get("confidence")
        confidence_text = f" confidence={confidence}" if confidence is not None else ""
        self._write(f"[QWEN #{info.get('index', '?')}] agent={agent} schema={','.join(info.get('schema_required', []))} result={result}{suffix}{confidence_text}")

    def qwen_start(self, info: dict[str, Any]) -> None:
        if self.mode == "none":
            return
        if self.mode == "jsonl":
            self._write(json.dumps({"type": "qwen_start", **info}, ensure_ascii=False, default=str))
            return
        agent = info.get("context", {}).get("agent", "unknown")
        self._write(f"[QWEN START] agent={agent} attempt={info.get('attempt')} schema={','.join(info.get('schema_required', []))}")

    def qwen_retry(self, info: dict[str, Any]) -> None:
        if self.mode == "none":
            return
        if self.mode == "jsonl":
            self._write(json.dumps({"type": "qwen_retry", **info}, ensure_ascii=False, default=str))
            return
        agent = info.get("context", {}).get("agent", "unknown")
        self._write(f"[QWEN RETRY] agent={agent} next_attempt={info.get('next_attempt')} error={info.get('error')}")

    def qwen_error(self, info: dict[str, Any]) -> None:
        if self.mode == "none":
            return
        if self.mode == "jsonl":
            self._write(json.dumps({"type": "qwen_error", **info}, ensure_ascii=False, default=str))
            return
        agent = info.get("context", {}).get("agent", "unknown")
        self._write(f"[QWEN ERROR] agent={agent} error={info.get('error')}")

    def action(self, record: dict[str, Any]) -> None:
        if self.mode == "none":
            return
        if self.mode == "jsonl":
            self._write(json.dumps({"type": "ui_action", **record}, ensure_ascii=False, default=str))
            return
        plan = record.get("plan", {})
        verification = record.get("verification", {})
        if record.get("status") == "failed":
            self._write(f"[UI ACTION step={record.get('step')}] FAILED error={record.get('error')}")
        elif record.get("status") == "retry":
            self._write(
                f"[UI ACTION step={record.get('step')}] {plan.get('action')} target={plan.get('target')} "
                f"unverified reason={verification.get('reason', 'unknown reason')}; replanning"
            )
        else:
            self._write(
                f"[UI ACTION step={record.get('step')}] {plan.get('action')} target={plan.get('target')} "
                f"verified={verification.get('satisfied')} confidence={verification.get('confidence', 'n/a')}"
            )

    def _write(self, text: str) -> None:
        print(text, file=self.stream, flush=True)

    @staticmethod
    def _format_event(event: Event) -> str:
        payload = event.payload
        if event.name == "state_changed":
            return f"[STATE] cycle={payload.get('cycle')} -> {payload.get('state')}"
        if event.name == "native_pipeline_phase_failed":
            return f"[ERROR] phase={payload.get('phase')} error={payload.get('error')}"
        if event.name.startswith("native_pipeline_"):
            phase = event.name.removeprefix("native_pipeline_")
            result = payload.get("result", {})
            if isinstance(result, dict):
                summary = _first(result, "status", "verified", "job_id", "decision", "coarse_id")
            else:
                summary = result
            return f"[PHASE] {phase} result={summary}"
        if event.name == "run_started":
            return f"[RUN] started sample={payload.get('sample', {}).get('sample_no')}"
        if event.name == "run_completed":
            return f"[RUN] completed cycle={payload.get('cycle')}"
        if event.name == "cycle_repeated":
            return f"[RUN] repeating cycle={payload.get('cycle')}"
        if event.name == "manual_review_required":
            return f"[RUN] manual_review reason={payload.get('reason')}"
        if event.name == "local_smartlab_completed":
            return "[RUN] local SmartLab simulation completed"
        if event.name == "xtalyst_job_status":
            stage = payload.get("stage") or "unknown"
            message = f" message={payload['message']}" if payload.get("message") else ""
            return f"[XTALYST] job={payload.get('job_id')} status={payload.get('status')} stage={stage}{message}"
        if event.name == "xtalyst_job_wait_timeout":
            stage = payload.get("last_payload", {}).get("stage") or "unknown"
            return f"[XTALYST] job={payload.get('job_id')} still pending after timeout; last_status={payload.get('last_status')} stage={stage}"
        return f"[EVENT] {event.name}"


def _first(values: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in values:
            return values[key]
    return "n/a"

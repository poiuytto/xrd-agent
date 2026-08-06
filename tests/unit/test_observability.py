import io
import json
from pathlib import Path

from smartlab_xrd.artifacts.store import ArtifactStore
from smartlab_xrd.domain.events import Event
from smartlab_xrd.observability import ProgressReporter


def test_text_progress_reports_state_qwen_and_ui_action():
    stream = io.StringIO()
    reporter = ProgressReporter(stream=stream)
    reporter.emit(Event("state_changed", "run-1", {"cycle": 1, "state": "CONFIGURE_COARSE"}))
    reporter.qwen({"index": 1, "schema_required": ["action"], "response": {"action": "click", "target": "Run"}, "context": {"agent": "UIPlannerAgent"}})
    reporter.action({"step": 1, "plan": {"action": "click", "target": "Run"}, "verification": {"satisfied": True}})

    output = stream.getvalue()
    assert "[STATE] cycle=1 -> CONFIGURE_COARSE" in output
    assert "[QWEN #1]" in output
    assert "agent=UIPlannerAgent" in output
    assert "[UI ACTION step=1] click target=Run verified=True" in output


def test_jsonl_progress_and_artifact_sink_are_machine_readable(tmp_path: Path):
    stream = io.StringIO()
    reporter = ProgressReporter("jsonl", stream)
    artifacts = ArtifactStore(tmp_path, event_sink=reporter.emit)
    artifacts.append(Event("run_started", "run-1", {"sample": {"sample_no": "S01"}}))

    line = json.loads(stream.getvalue())
    assert line["name"] == "run_started"
    assert json.loads((tmp_path / "events.jsonl").read_text(encoding="utf-8"))["name"] == "run_started"


def test_text_progress_reports_qwen_failures_and_failed_actions():
    stream = io.StringIO()
    reporter = ProgressReporter(stream=stream)
    reporter.qwen_start({"attempt": 1, "schema_required": ["action"], "context": {"agent": "UIPlannerAgent"}})
    reporter.qwen_retry({"next_attempt": 2, "error": "bad JSON", "context": {"agent": "UIPlannerAgent"}})
    reporter.qwen_error({"error": "endpoint unavailable", "context": {"agent": "UIPlannerAgent"}})
    reporter.action({"step": 1, "status": "retry", "plan": {"action": "click", "target": "Start"}, "verification": {"reason": "row selected"}})
    reporter.action({"step": 1, "status": "failed", "error": "postcondition failed"})

    output = stream.getvalue()
    assert "[QWEN START] agent=UIPlannerAgent attempt=1" in output
    assert "[QWEN RETRY] agent=UIPlannerAgent next_attempt=2" in output
    assert "[QWEN ERROR] agent=UIPlannerAgent error=endpoint unavailable" in output
    assert "unverified reason=row selected; replanning" in output
    assert "[UI ACTION step=1] FAILED error=postcondition failed" in output

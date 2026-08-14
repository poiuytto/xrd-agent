import json
from pathlib import Path

import pytest

from smartlab_xrd.dashboard import DashboardModel, EventTailReader, resolve_image_path, run_dashboard
from smartlab_xrd import cli


def event(name, payload, *, timestamp="2026-08-14T12:00:00+00:00"):
    return {"name": name, "run_id": "run-1", "payload": payload, "timestamp": timestamp}


def test_dashboard_model_tracks_state_qwen_image_response_and_actions():
    model = DashboardModel()
    model.apply(event("state_changed", {"cycle": 1, "state": "CONFIGURE_COARSE"}))
    model.apply(event("qwen_started", {
        "kind": "started",
        "attempt": 1,
        "context": {"agent": "VisionStateAgent"},
        "image": r"artifacts\frames\frame_000012.png",
        "images": [],
        "schema_required": ["screen", "controls"],
    }))

    assert model.state == "CONFIGURE_COARSE"
    assert model.cycle == 1
    assert model.agent == "VisionStateAgent"
    assert model.qwen_status == "识别中"
    assert model.current_image == Path(r"artifacts\frames\frame_000012.png")

    model.apply(event("qwen_completed", {
        "kind": "completed",
        "context": {"agent": "VisionStateAgent"},
        "image": r"artifacts\frames\frame_000012.png",
        "images": [],
        "response": {"screen": "General Measurement", "confidence": 0.98},
    }))
    assert model.qwen_status == "完成"
    assert model.detail["screen"] == "General Measurement"

    model.apply(event("ui_action_progress", {
        "step": 2,
        "status": "ok",
        "plan": {"action": "click", "target": "Run"},
        "verification": {"satisfied": True, "confidence": 0.99},
    }))

    assert model.last_action == "click → Run"
    assert model.timeline[-1].summary == "click → Run · verified=True"


def test_dashboard_uses_latest_image_for_before_after_verification():
    model = DashboardModel()
    model.apply(event("qwen_started", {
        "context": {"agent": "UIVerifierAgent"},
        "image": None,
        "images": ["frames/before.png", "frames/after.png"],
    }))

    assert model.current_image == Path("frames/after.png")
    assert model.image_count == 2


def test_event_tail_reader_handles_incremental_and_partial_json_lines(tmp_path: Path):
    events = tmp_path / "events.jsonl"
    first = json.dumps(event("run_started", {"sample": {"sample_no": "S01"}}), ensure_ascii=False)
    second = json.dumps(event("state_changed", {"cycle": 1, "state": "RUN_COARSE"}), ensure_ascii=False)
    events.write_bytes((first + "\n" + second[:20]).encode("utf-8"))
    reader = EventTailReader(events)

    assert [item["name"] for item in reader.read_new()] == ["run_started"]

    with events.open("ab") as stream:
        stream.write((second[20:] + "\n").encode("utf-8"))

    assert [item["name"] for item in reader.read_new()] == ["state_changed"]
    assert reader.read_new() == []


def test_resolve_image_path_supports_paths_recorded_from_a_relative_artifact_dir(tmp_path: Path):
    artifact_dir = tmp_path / "artifacts"
    frame = artifact_dir / "frames" / "frame.png"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(b"png")

    assert resolve_image_path(Path(r"artifacts\frames\frame.png"), artifact_dir) == frame.resolve()


def test_agent_dashboard_cli_passes_monitor_options_without_starting_an_agent(tmp_path: Path, monkeypatch):
    calls = []
    monkeypatch.setattr("smartlab_xrd.dashboard.run_dashboard", lambda root, **kwargs: calls.append((root, kwargs)))

    assert cli.main([
        "agent-dashboard",
        "--artifact-dir", str(tmp_path),
        "--poll-ms", "500",
        "--geometry", "1200x800+1920+0",
    ]) == 0

    assert calls == [(tmp_path, {"poll_ms": 500, "geometry": "1200x800+1920+0"})]


def test_dashboard_requires_an_explicit_safe_window_position(tmp_path: Path):
    with pytest.raises(ValueError, match="explicit --geometry"):
        run_dashboard(tmp_path)

import json
from pathlib import Path

from smartlab_xrd.dashboard import (
    DashboardModel,
    EventTailReader,
    MonitorBounds,
    NativeRunRequest,
    choose_dashboard_placement,
    dashboard_min_size,
    resolve_image_path,
)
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


def test_auto_geometry_centers_dashboard_on_a_left_hand_secondary_monitor():
    placement = choose_dashboard_placement([
        MonitorBounds(0, 0, 1707, 1019, True, "DISPLAY2"),
        MonitorBounds(-2560, 271, 2560, 1392, False, "DISPLAY1"),
    ])

    assert placement.monitor == "DISPLAY1"
    assert placement.secondary is True
    assert (placement.x, placement.y, placement.width, placement.height) == (-1970, 537, 1380, 860)


def test_auto_geometry_keeps_single_monitor_fallback_visible():
    placement = choose_dashboard_placement([
        MonitorBounds(0, 0, 1366, 728, True, "DISPLAY1"),
    ])

    assert placement.secondary is False
    assert placement.x >= 0 and placement.y >= 0
    assert placement.x + placement.width <= 1366
    assert placement.y + placement.height <= 728


def test_auto_geometry_reduces_tk_minimum_size_for_a_small_work_area():
    placement = choose_dashboard_placement([
        MonitorBounds(0, 0, 1024, 600, True, "DISPLAY1"),
    ])

    assert (placement.width, placement.height) == (984, 560)
    assert dashboard_min_size(placement) == (984, 560)


def test_agent_dashboard_cli_defaults_to_auto_geometry(tmp_path: Path, monkeypatch):
    calls = []
    monkeypatch.setattr("smartlab_xrd.dashboard.run_dashboard", lambda root, **kwargs: calls.append((root, kwargs)))

    assert cli.main(["agent-dashboard", "--artifact-dir", str(tmp_path)]) == 0

    assert calls == [(tmp_path, {"poll_ms": 300, "geometry": "auto"})]


def test_native_run_request_builds_the_frontend_subprocess_arguments(tmp_path: Path):
    request = NativeRunRequest.from_strings({
        "run_id": "run_S01_001",
        "appointment_no": "A01",
        "project_no": "P01",
        "sample_no": "S01",
        "elements": "Si",
        "crystal_system": "cubic",
        "target_window": "SmartLab Studio",
        "coarse_start": "5",
        "coarse_stop": "120",
        "coarse_step": "0.01",
        "coarse_speed": "20",
        "max_cycles": "2",
    })

    assert request.cli_args(tmp_path) == [
        "native-run",
        "--run-id", "run_S01_001",
        "--appointment-no", "A01",
        "--project-no", "P01",
        "--sample-no", "S01",
        "--elements", "Si",
        "--crystal-system", "cubic",
        "--target-window", "SmartLab Studio",
        "--coarse-start", "5.0",
        "--coarse-stop", "120.0",
        "--coarse-step", "0.01",
        "--coarse-speed", "20.0",
        "--max-cycles", "2",
        "--artifact-dir", str(tmp_path.resolve()),
        "--progress", "none",
    ]


def test_native_run_request_rejects_incomplete_ids_and_invalid_scan_ranges():
    values = {
        "run_id": "",
        "appointment_no": "A01",
        "project_no": "P01",
        "sample_no": "S01",
        "elements": "Si",
        "crystal_system": "",
        "target_window": "SmartLab Studio",
        "coarse_start": "120",
        "coarse_stop": "5",
        "coarse_step": "0.01",
        "coarse_speed": "20",
        "max_cycles": "1",
    }

    try:
        NativeRunRequest.from_strings(values)
    except ValueError as exc:
        assert "run_id" in str(exc)
    else:
        raise AssertionError("missing run_id should be rejected")

    values["run_id"] = "run-1"
    try:
        NativeRunRequest.from_strings(values)
    except ValueError as exc:
        assert "coarse_stop" in str(exc)
    else:
        raise AssertionError("reversed scan range should be rejected")

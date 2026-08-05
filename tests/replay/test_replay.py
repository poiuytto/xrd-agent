from smartlab_xrd.artifacts.replay import ReplayReader
from smartlab_xrd.artifacts.store import ArtifactStore
from smartlab_xrd.domain.events import Event


def test_replay_round_trip(tmp_path):
    store = ArtifactStore(tmp_path)
    store.append(Event("frame_captured", "run-1", {"frame_id": "frame_1"}))
    events = list(ReplayReader(tmp_path / "events.jsonl").events())
    assert events[0].name == "frame_captured"
    assert events[0].payload["frame_id"] == "frame_1"

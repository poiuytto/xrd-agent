from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal


def _json(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "value"):
        return value.value
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    return value


@dataclass(frozen=True)
class Point:
    space: Literal["frame_norm"]
    x: float
    y: float

    def __post_init__(self) -> None:
        if self.space != "frame_norm" or not (0.0 <= self.x <= 1.0 and 0.0 <= self.y <= 1.0):
            raise ValueError("point must be normalized to frame_norm")

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Point":
        return cls(space=value["space"], x=float(value["x"]), y=float(value["y"]))


@dataclass(frozen=True)
class Observation:
    frame_id: str
    image: str
    capture_rect_px: tuple[int, int, int, int]
    window_handle: int | None
    window_rect_px: tuple[int, int, int, int]
    dpi: int
    foreground: bool
    occlusion_ratio: float
    target: str = "smartlab"
    window_title: str = ""

    def __post_init__(self) -> None:
        if not self.frame_id or len(self.capture_rect_px) != 4 or len(self.window_rect_px) != 4:
            raise ValueError("observation must contain frame and window geometry")
        if not 0.0 <= self.occlusion_ratio <= 1.0:
            raise ValueError("occlusion_ratio must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Observation":
        return cls(
            frame_id=str(value["frame_id"]),
            image=str(value["image"]),
            capture_rect_px=tuple(int(item) for item in value["capture_rect_px"]),
            window_handle=int(value["window_handle"]) if value.get("window_handle") is not None else None,
            window_rect_px=tuple(int(item) for item in value["window_rect_px"]),
            dpi=int(value["dpi"]),
            foreground=bool(value["foreground"]),
            occlusion_ratio=float(value["occlusion_ratio"]),
            target=str(value.get("target", "smartlab")),
            window_title=str(value.get("window_title", "")),
        )


@dataclass(frozen=True)
class ActionCommand:
    run_id: str
    action_id: str
    expected_frame_id: str
    type: str
    point: Point | None = None
    permit: str = "low_risk_ui_action"
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ActionCommand":
        point = value.get("point")
        return cls(run_id=str(value["run_id"]), action_id=str(value["action_id"]), expected_frame_id=str(value["expected_frame_id"]), type=str(value["type"]), point=Point.from_dict(point) if point else None, permit=str(value.get("permit", "low_risk_ui_action")), payload=dict(value.get("payload", {})))


@dataclass(frozen=True)
class ActionReceipt:
    action_id: str
    status: Literal["ok", "rejected", "duplicate"]
    before_frame_id: str
    after_frame_id: str | None
    actual_point_px: tuple[int, int] | None
    reason: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))


@dataclass(frozen=True)
class ScanParameters:
    scan_mode: str
    start: float
    stop: float
    step: float
    speed: float
    output_file: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))


@dataclass(frozen=True)
class Sample:
    appointment_no: str
    project_no: str
    sample_no: str
    elements: tuple[str, ...] = ()
    crystal_system: str | None = None
    prior: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))


@dataclass(frozen=True)
class ScanAdvice:
    coarse_id: str
    scan_mode: str
    start: float
    stop: float
    step: float
    speed: float
    raw: dict[str, Any] = field(default_factory=dict)

    def parameters(self, output_file: Path | None = None) -> ScanParameters:
        return ScanParameters(self.scan_mode, self.start, self.stop, self.step, self.speed, output_file)

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))


@dataclass(frozen=True)
class AnalysisResult:
    job_id: str
    status: str
    verdict: str | None = None
    rwp: float | None = None
    formula: str | None = None
    space_group: str | None = None
    recommendation: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return _json(asdict(self))

from __future__ import annotations

import math
from dataclasses import dataclass

from ..domain.errors import SafetyViolation
from ..domain.models import ScanParameters


@dataclass(frozen=True)
class ScanLimits:
    allowed_modes: frozenset[str] = frozenset({"1D_scan"})
    start_range_deg: tuple[float, float] = (3.0, 120.0)
    stop_range_deg: tuple[float, float] = (3.0, 120.0)
    step_range_deg: tuple[float, float] = (0.001, 0.1)
    speed_range_deg_per_min: tuple[float, float] = (0.1, 40.0)
    max_duration_seconds: float = 3600.0


def validate_scan(params: ScanParameters, limits: ScanLimits = ScanLimits()) -> None:
    values = (params.start, params.stop, params.step, params.speed, *limits.start_range_deg, *limits.stop_range_deg, *limits.step_range_deg, *limits.speed_range_deg_per_min)
    if not all(math.isfinite(value) for value in values):
        raise SafetyViolation("scan values must be finite")
    if params.scan_mode not in limits.allowed_modes or params.start >= params.stop:
        raise SafetyViolation("scan mode or start/stop ordering is unsafe")
    if not limits.start_range_deg[0] <= params.start <= limits.start_range_deg[1]:
        raise SafetyViolation("start is outside the safety envelope")
    if not limits.stop_range_deg[0] <= params.stop <= limits.stop_range_deg[1]:
        raise SafetyViolation("stop is outside the safety envelope")
    if not limits.step_range_deg[0] <= params.step <= limits.step_range_deg[1]:
        raise SafetyViolation("step is outside the safety envelope")
    if not limits.speed_range_deg_per_min[0] <= params.speed <= limits.speed_range_deg_per_min[1]:
        raise SafetyViolation("speed is outside the safety envelope")
    duration = (params.stop - params.start) / params.speed * 60.0
    if duration > limits.max_duration_seconds:
        raise SafetyViolation("scan exceeds maximum duration")

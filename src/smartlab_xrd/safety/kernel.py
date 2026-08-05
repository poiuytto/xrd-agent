from __future__ import annotations

from pathlib import Path

from ..domain.errors import SafetyViolation
from ..domain.models import Sample, ScanParameters
from .scan_limits import ScanLimits, validate_scan


class SafetyKernel:
    def __init__(self, limits: ScanLimits = ScanLimits(), max_cycles: int = 3) -> None:
        self.limits = limits
        self.max_cycles = max_cycles

    def validate_sample(self, sample: Sample) -> None:
        values = (sample.appointment_no, sample.project_no, sample.sample_no)
        if any(not value or value in {".", ".."} or ".." in value or any(char in value for char in '\\/:*?"<>|') for value in values):
            raise SafetyViolation("sample identifiers contain unsafe path characters")

    def validate_parameters(self, params: ScanParameters) -> None:
        validate_scan(params, self.limits)

    def approve_scan(self, sample: Sample, params: ScanParameters, *, verified: bool, cycle: int) -> None:
        self.validate_sample(sample)
        if cycle < 1 or cycle > self.max_cycles:
            raise SafetyViolation("cycle exceeds configured maximum")
        if not verified:
            raise SafetyViolation("scan parameters were not visually verified")
        validate_scan(params, self.limits)
        if params.output_file is not None:
            path = Path(params.output_file)
            if path.is_absolute() and "smartlab-xrd-agent" not in str(path):
                # Callers may choose an explicit deployment root; reject traversal, not all absolute paths.
                if any(part == ".." for part in path.parts):
                    raise SafetyViolation("scan output path traverses outside its root")

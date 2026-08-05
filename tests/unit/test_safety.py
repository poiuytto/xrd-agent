from pathlib import Path

import pytest

from smartlab_xrd.domain.errors import SafetyViolation
from smartlab_xrd.domain.models import Sample, ScanParameters
from smartlab_xrd.safety.kernel import SafetyKernel


def params(**overrides):
    data = {"scan_mode": "1D_scan", "start": 5.0, "stop": 120.0, "step": 0.01, "speed": 20.0}
    return ScanParameters(**{**data, **overrides})


def test_scan_safety_requires_ordered_finite_envelope():
    kernel = SafetyKernel()
    sample = Sample("A", "P", "S")
    kernel.approve_scan(sample, params(), verified=True, cycle=1)
    with pytest.raises(SafetyViolation):
        kernel.approve_scan(sample, params(start=120.0, stop=5.0), verified=True, cycle=1)
    with pytest.raises(SafetyViolation):
        kernel.approve_scan(sample, params(speed=0.0), verified=True, cycle=1)


def test_run_requires_visual_verification_and_safe_sample_path():
    kernel = SafetyKernel()
    with pytest.raises(SafetyViolation):
        kernel.approve_scan(Sample("A", "..\\escape", "S"), params(), verified=True, cycle=1)
    with pytest.raises(SafetyViolation):
        kernel.approve_scan(Sample("A", "P", "S"), params(), verified=False, cycle=1)


def test_scan_duration_is_bounded():
    kernel = SafetyKernel()
    with pytest.raises(SafetyViolation):
        kernel.approve_scan(Sample("A", "P", "S"), params(start=3.0, stop=120.0, speed=0.1), verified=True, cycle=1)

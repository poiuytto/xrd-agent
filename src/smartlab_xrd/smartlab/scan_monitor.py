from __future__ import annotations

from pathlib import Path

from .output_resolver import OutputResolver


class ScanMonitor:
    def wait_for_output(self, expected: Path, timeout: float = 30.0) -> Path:
        output = OutputResolver.wait_for(expected, timeout)
        if output is None:
            raise TimeoutError(f"scan output not found: {expected}")
        return output

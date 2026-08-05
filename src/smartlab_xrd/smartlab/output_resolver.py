from __future__ import annotations

import time
from pathlib import Path


class OutputResolver:
    @staticmethod
    def find(expected: Path, started_at: float) -> Path | None:
        if expected.is_file() and expected.stat().st_mtime >= started_at - 5:
            return expected.resolve()
        candidates = [path for path in expected.parent.glob(f"{expected.stem}_*{expected.suffix}") if path.is_file() and path.stat().st_mtime >= started_at - 5 and path.stem[len(expected.stem):].startswith("_") and path.stem[len(expected.stem) + 1:].isdigit()]
        return max(candidates, key=lambda path: path.stat().st_mtime).resolve() if candidates else None

    @staticmethod
    def wait_for(expected: Path, timeout: float = 30.0, poll: float = 0.2) -> Path | None:
        started = time.time()
        deadline = started + timeout
        while time.time() < deadline:
            found = OutputResolver.find(expected, started)
            if found:
                return found
            time.sleep(poll)
        return None

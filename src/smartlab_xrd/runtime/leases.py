from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

from ..domain.errors import SafetyViolation


class ActionLease:
    """Process-local mutex: at most one GUI action can be in flight."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @contextmanager
    def acquire(self) -> Iterator[None]:
        if not self._lock.acquire(blocking=False):
            raise SafetyViolation("another GUI action is already in flight")
        try:
            yield
        finally:
            self._lock.release()

from __future__ import annotations

from collections import deque

from ..domain.models import Sample


class BatchScheduler:
    def __init__(self, samples: list[Sample] | None = None) -> None:
        self._queue = deque(samples or [])

    def add(self, sample: Sample) -> None:
        self._queue.append(sample)

    def next(self) -> Sample | None:
        return self._queue.popleft() if self._queue else None

    def __len__(self) -> int:
        return len(self._queue)

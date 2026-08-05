from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class CheckpointStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, run_id: str, state: str, payload: dict[str, Any] | None = None) -> Path:
        path = self.root / f"{run_id}.json"
        path.write_text(json.dumps({"run_id": run_id, "state": state, "payload": payload or {}}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return path

    def load(self, run_id: str) -> dict[str, Any] | None:
        path = self.root / f"{run_id}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

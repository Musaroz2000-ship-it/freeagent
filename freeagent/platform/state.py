"""Run state persistence, so an interrupted project can be resumed."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


class StateStore:
    """Atomic JSON snapshot of a run (tasks, results, counters)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(self, snapshot: dict[str, Any]) -> Path:
        payload = {"saved_at": time.time(), **snapshot}
        data = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
        directory = self.path.parent
        handle = tempfile.NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8", suffix=".tmp")
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
        os.replace(handle.name, self.path)
        return self.path

    def load(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            return None
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def clear(self) -> None:
        if self.path.is_file():
            self.path.unlink()

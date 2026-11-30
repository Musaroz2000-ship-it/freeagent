"""Persistent project memory: decisions, results and history."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


class ProjectMemory:
    """Append-only JSONL log shared by all agents in a project."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(self, event: str, **payload: Any) -> dict[str, Any]:
        entry = {"kind": event, "at": time.time(), **payload}
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return entry

    def entries(self, kind: str | None = None) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if kind is None or entry.get("kind") == kind:
                out.append(entry)
        return out

    def decisions(self) -> list[dict[str, Any]]:
        return self.entries("decision")

    def results(self) -> list[dict[str, Any]]:
        return self.entries("result")

    def context(self, *, limit: int = 6, max_chars: int = 2500) -> str:
        """Compact brief of recent work, used to prime each agent."""
        lines: list[str] = []
        for entry in self.results()[-limit:]:
            status = "ok" if entry.get("ok") else "failed"
            summary = str(entry.get("summary", ""))[:300].replace("\n", " ")
            files = ", ".join(entry.get("files", [])[:6])
            lines.append(f"- [{entry.get('agent', '?')}/{status}] {entry.get('title', '')}: {summary}" + (f" (files: {files})" if files else ""))
        for entry in self.decisions()[-limit:]:
            lines.append(f"- decision by {entry.get('agent', '?')}: {str(entry.get('text', ''))[:300]}")
        text = "\n".join(lines)
        return text[:max_chars]

    def clear(self) -> None:
        if self.path.is_file():
            self.path.unlink()

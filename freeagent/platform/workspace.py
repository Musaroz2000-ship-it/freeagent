"""Shared project workspace with per-agent scratch areas.

All agents work in one project directory (that is what makes collaboration
possible), while each agent gets a private scratch folder for notes and
intermediate output. Paths are resolved through a guard that refuses escapes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..documents.tools import DocumentTools
from ..isolation import IsolationBackend
from ..mini.tools import ToolError, Workspace

INTERNAL_DIR = ".freeagent"


class ProjectWorkspace:
    def __init__(
        self,
        root: str | Path,
        *,
        name: str | None = None,
        github: Any = None,
        cloud: Any = None,
        browser: Any = None,
        isolation: IsolationBackend | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.name = name or self.root.name
        self.github = github
        self.cloud = cloud
        self.browser = browser
        self.isolation = isolation
        self.root.mkdir(parents=True, exist_ok=True)
        self.internal_dir.mkdir(parents=True, exist_ok=True)

    @property
    def internal_dir(self) -> Path:
        return self.root / INTERNAL_DIR

    @property
    def state_path(self) -> Path:
        return self.internal_dir / "platform" / "state.json"

    @property
    def memory_path(self) -> Path:
        return self.internal_dir / "platform" / "memory.jsonl"

    @property
    def cache_dir(self) -> Path:
        return self.internal_dir / "cache"

    @property
    def agents_dir(self) -> Path:
        return self.internal_dir / "agents"

    def resolve(self, relative: str) -> Path:
        target = (self.root / relative).resolve()
        if target != self.root and self.root not in target.parents:
            raise ToolError(f"path {relative!r} escapes the project workspace")
        return target

    def agent_dir(self, agent: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in agent)
        path = self.agents_dir / safe
        path.mkdir(parents=True, exist_ok=True)
        return path

    def tool_workspace(self) -> Workspace:
        """The mini ``Workspace`` every agent uses to read/write/run."""
        return Workspace(
            self.root,
            github=self.github,
            cloud=self.cloud,
            browser=self.browser,
            documents=DocumentTools(self.root),
            isolation=self.isolation,
        )

    def write(self, relative: str, content: str) -> Path:
        target = self.resolve(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def read(self, relative: str) -> str:
        return self.resolve(relative).read_text(encoding="utf-8", errors="replace")

    def files(self, limit: int = 200) -> list[str]:
        out = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root)
            if INTERNAL_DIR in rel.parts or "__pycache__" in rel.parts:
                continue
            out.append(str(rel))
            if len(out) >= limit:
                break
        return out

    def snapshot(self) -> dict[str, Any]:
        return {"name": self.name, "root": str(self.root), "files": self.files()}

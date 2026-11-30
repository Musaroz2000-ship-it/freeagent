"""Multi-project manager: one isolated workspace, memory and state per project."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ServerConfig
from .db import Database

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,79}$")


class ProjectError(RuntimeError):
    pass


class ProjectNotFound(ProjectError):
    pass


@dataclass
class Project:
    id: str
    owner_id: str
    name: str
    goal: str
    status: str
    config: dict[str, Any]
    created_at: float
    updated_at: float

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Project":
        config = row.get("config") or "{}"
        try:
            parsed = json.loads(config) if isinstance(config, str) else dict(config)
        except json.JSONDecodeError:
            parsed = {}
        return cls(
            id=row["id"],
            owner_id=row["owner_id"],
            name=row["name"],
            goal=row["goal"],
            status=row["status"],
            config=parsed,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "goal": self.goal,
            "status": self.status,
            "config": self.config,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ProjectManager:
    def __init__(self, db: Database, config: ServerConfig) -> None:
        self.db = db
        self.config = config

    # -- paths ----------------------------------------------------------

    def project_dir(self, project_id: str) -> Path:
        return self.config.projects_dir / project_id

    def workspace_dir(self, project_id: str) -> Path:
        path = self.project_dir(project_id) / "workspace"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # -- crud -----------------------------------------------------------

    def create(self, owner_id: str, name: str, goal: str = "", config: dict[str, Any] | None = None) -> Project:
        if not NAME_RE.match(name or ""):
            raise ProjectError(
                "project name must be 1-80 chars: letters, digits, spaces, dot, dash, underscore"
            )
        project_id = f"p-{uuid.uuid4().hex[:12]}"
        now = self.db.now()
        self.workspace_dir(project_id)  # creates the isolated tree
        self.db.execute(
            "INSERT INTO projects(id, owner_id, name, goal, status, config, created_at, updated_at, deleted) "
            "VALUES(?,?,?,?,?,?,?,?,0)",
            (project_id, owner_id, name.strip(), goal or "", "new", json.dumps(config or {}), now, now),
        )
        return self.get(project_id, owner_id)

    def list(self, owner_id: str) -> list[Project]:
        rows = self.db.fetchall(
            "SELECT * FROM projects WHERE owner_id = ? AND deleted = 0 ORDER BY updated_at DESC",
            (owner_id,),
        )
        return [Project.from_row(row) for row in rows]

    def get(self, project_id: str, owner_id: str) -> Project:
        row = self.db.fetchone(
            "SELECT * FROM projects WHERE id = ? AND owner_id = ? AND deleted = 0",
            (project_id, owner_id),
        )
        if row is None:
            raise ProjectNotFound("project not found")
        return Project.from_row(row)

    def touch(self, project_id: str, *, status: str | None = None) -> None:
        if status:
            self.db.execute(
                "UPDATE projects SET updated_at = ?, status = ? WHERE id = ?",
                (self.db.now(), status, project_id),
            )
        else:
            self.db.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (self.db.now(), project_id))

    def rename(self, project_id: str, owner_id: str, name: str) -> Project:
        if not NAME_RE.match(name or ""):
            raise ProjectError("invalid project name")
        self.get(project_id, owner_id)
        self.db.execute(
            "UPDATE projects SET name = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
            (name.strip(), self.db.now(), project_id, owner_id),
        )
        return self.get(project_id, owner_id)

    def delete(self, project_id: str, owner_id: str) -> None:
        self.get(project_id, owner_id)
        self.db.execute("UPDATE projects SET deleted = 1, updated_at = ? WHERE id = ?", (self.db.now(), project_id))
        source = self.project_dir(project_id)
        trash = self.config.data_dir / "trash" / project_id
        trash.parent.mkdir(parents=True, exist_ok=True)
        if source.exists():
            try:
                shutil.move(str(source), str(trash))
            except OSError:
                pass

    # -- isolation checks ----------------------------------------------

    def assert_isolated(self, project_id: str) -> None:
        """Every project lives directly under projects_dir, never nested."""
        path = self.project_dir(project_id).resolve()
        root = self.config.projects_dir.resolve()
        if path.parent != root:
            raise ProjectError("project path is not isolated")

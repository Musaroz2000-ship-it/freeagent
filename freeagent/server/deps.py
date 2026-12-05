"""Shared service container and auth dependencies."""

from __future__ import annotations

import os
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request, status

from .config import ServerConfig
from .db import Database
from .jobs import RunManager
from .projects import Project, ProjectManager, ProjectNotFound
from .sandbox import PreviewManager, TerminalSandbox
from .security import hash_password, token_digest, verify_password


class LoginLimiter:
    """Tiny in-memory brute-force guard (per client address)."""

    def __init__(self, *, limit: int = 10, window: float = 300.0) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, list[float]] = {}

    def check(self, key: str) -> None:
        now = time.time()
        hits = [t for t in self._hits.get(key, []) if now - t < self.window]
        self._hits[key] = hits
        if len(hits) >= self.limit:
            raise HTTPException(status_code=429, detail="too many login attempts, try later")

    def record(self, key: str) -> None:
        self._hits.setdefault(key, []).append(time.time())

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


@dataclass
class Services:
    config: ServerConfig
    db: Database
    projects: ProjectManager
    runs: RunManager
    terminal: TerminalSandbox
    preview: PreviewManager
    github: Any = None
    cloud: Any = None
    limiter: LoginLimiter = field(default_factory=LoginLimiter)

    def project_for(self, project_id: str, user: dict[str, Any]) -> Project:
        try:
            project = self.projects.get(project_id, user["id"])
        except ProjectNotFound:
            # 404 for someone else's project: never reveal that it exists
            raise HTTPException(status_code=404, detail="project not found") from None
        self.projects.assert_isolated(project.id)
        return project


def services(request: Request) -> Services:
    return request.app.state.services


def get_current_user(request: Request, svc: Services = Depends(services)) -> dict[str, Any]:
    token = request.cookies.get(svc.config.cookie_name)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not authenticated")
    row = svc.db.fetchone(
        "SELECT s.expires_at, u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        (token_digest(token),),
    )
    if row is None or row["expires_at"] < time.time():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="session expired")
    return {"id": row["id"], "username": row["username"], "token": token}


def ensure_admin(config: ServerConfig, db: Database) -> Path | None:
    """Create the first account; the password never reaches the logs."""
    existing = db.fetchone("SELECT id FROM users WHERE username = ?", (config.admin_username,))
    if existing:
        return None
    password = config.admin_password or secrets.token_urlsafe(18)
    db.execute(
        "INSERT INTO users(id, username, password_hash, created_at) VALUES(?,?,?,?)",
        (f"u-{uuid.uuid4().hex[:10]}", config.admin_username, hash_password(password), db.now()),
    )
    path = config.secrets_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{config.admin_username}:{password}\n", encoding="utf-8")
    os.chmod(path, 0o600)
    return path


login_limiter = LoginLimiter()

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,64}$")


def validate_password(password: str) -> None:
    if len(password or "") < 8:
        raise HTTPException(status_code=400, detail="password must be at least 8 characters")


def authenticate(db: Database, username: str, password: str) -> dict[str, Any] | None:
    row = db.fetchone("SELECT id, username, password_hash FROM users WHERE username = ?", (username,))
    if row is None:
        # constant-ish time even for unknown users
        verify_password("pbkdf2_sha256$210000$00$00", password)
        return None
    if not verify_password(row["password_hash"], password):
        return None
    return {"id": row["id"], "username": row["username"]}

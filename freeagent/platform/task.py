"""Core types shared by the orchestration platform."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class PlatformError(RuntimeError):
    """Base error for the orchestration platform."""


class ResourceExhausted(PlatformError):
    """A run hit a request, time, concurrency or cost limit."""


class AgentNotFound(PlatformError):
    """No agent is registered for the requested role."""


class TaskFailed(PlatformError):
    """A task failed after all recovery attempts."""


class PlanError(PlatformError):
    """The goal could not be decomposed into tasks."""


class RunCancelled(PlatformError):
    """The run was stopped from outside (user request)."""


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"


class MessageKind(str, Enum):
    TASK = "task"
    RESULT = "result"
    REVIEW = "review"
    DECISION = "decision"
    ALERT = "alert"


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@dataclass
class Task:
    """A unit of work assigned to one agent role."""

    id: str
    title: str
    description: str
    role: str
    depends_on: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    priority: int = 0
    max_attempts: int = 2
    metadata: dict[str, Any] = field(default_factory=dict)
    status: TaskStatus = TaskStatus.PENDING

    @classmethod
    def create(cls, title: str, description: str, role: str, **kwargs: Any) -> "Task":
        return cls(id=new_id("task"), title=title, description=description, role=role, **kwargs)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "role": self.role,
            "depends_on": list(self.depends_on),
            "acceptance": list(self.acceptance),
            "priority": self.priority,
            "max_attempts": self.max_attempts,
            "metadata": dict(self.metadata),
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Task":
        return cls(
            id=data["id"],
            title=data["title"],
            description=data["description"],
            role=data["role"],
            depends_on=list(data.get("depends_on", [])),
            acceptance=list(data.get("acceptance", [])),
            priority=int(data.get("priority", 0)),
            max_attempts=int(data.get("max_attempts", 2)),
            metadata=dict(data.get("metadata", {})),
            status=TaskStatus(data.get("status", "pending")),
        )


@dataclass
class TaskResult:
    task_id: str
    agent: str
    model: str
    ok: bool
    summary: str = ""
    files: list[str] = field(default_factory=list)
    steps: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0
    attempts: int = 1
    error: str | None = None
    verification: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "agent": self.agent,
            "model": self.model,
            "ok": self.ok,
            "summary": self.summary,
            "files": list(self.files),
            "steps": self.steps,
            "cost_usd": self.cost_usd,
            "duration_s": round(self.duration_s, 3),
            "attempts": self.attempts,
            "error": self.error,
            "verification": self.verification,
        }


@dataclass
class Message:
    sender: str
    recipient: str
    kind: MessageKind
    body: str
    task_id: str | None = None
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "kind": self.kind.value,
            "body": self.body,
            "task_id": self.task_id,
            "created_at": self.created_at,
        }


@dataclass
class RunReport:
    goal: str
    ok: bool
    tasks: list[dict[str, Any]]
    results: list[dict[str, Any]]
    requests: int
    cost_usd: float
    duration_s: float
    state_path: str | None = None
    memory_path: str | None = None
    halted: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "ok": self.ok,
            "tasks": self.tasks,
            "results": self.results,
            "requests": self.requests,
            "cost_usd": round(self.cost_usd, 6),
            "duration_s": round(self.duration_s, 3),
            "state_path": self.state_path,
            "memory_path": self.memory_path,
            "halted": self.halted,
        }

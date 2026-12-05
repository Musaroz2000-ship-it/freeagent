"""Cloud service container: one TaskCloud account, one computer per project."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .budget import CloudBudget, CloudBudgetConfig
from .client import TaskCloudClient, TaskCloudError
from .manager import CloudComputer, CloudConfig
from .tools import CloudTools


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


@dataclass
class CloudServiceConfig:
    enabled: bool = False
    template: str = "base"
    size: str = "default"
    idle_timeout: int = 120
    ttl_seconds: int = 7 * 24 * 3600
    free_hours: float = 20.0
    reserve_hours: float = 0.25
    max_session_seconds: float = 3600.0
    allow_paid: bool = False
    spend_limit_usd: float | None = None
    max_sync_files: int = 500
    max_sync_bytes: int = 20 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024
    bootstrap: bool = True
    probe_preview: bool = True

    @classmethod
    def from_env(cls) -> "CloudServiceConfig":
        allow_paid = _env_bool("TASKCLOUD_ALLOW_PAID", False)
        size = os.getenv("TASKCLOUD_SIZE", "default").strip().lower()
        if size not in {"small", "default", "large"}:
            size = "default"
        if size != "default" and not allow_paid:
            size = "default"
        spend = _env_float("TASKCLOUD_SPEND_LIMIT_USD", 0.0)
        return cls(
            enabled=_env_bool("FREEAGENT_CLOUD_ENABLED", True) and bool(os.getenv("TASKCLOUD_API_KEY")),
            template=os.getenv("TASKCLOUD_TEMPLATE", "base").strip() or "base",
            size=size,
            idle_timeout=max(60, _env_int("TASKCLOUD_IDLE_SECONDS", 120)),
            ttl_seconds=max(60, _env_int("TASKCLOUD_TTL_SECONDS", 7 * 24 * 3600)),
            free_hours=_env_float("TASKCLOUD_FREE_HOURS", 20.0),
            reserve_hours=_env_float("TASKCLOUD_RESERVE_HOURS", 0.25),
            max_session_seconds=_env_float("TASKCLOUD_MAX_SESSION_MINUTES", 60.0) * 60.0,
            allow_paid=allow_paid,
            spend_limit_usd=spend if spend > 0 else None,
            max_sync_files=_env_int("TASKCLOUD_MAX_SYNC_FILES", 500),
            max_sync_bytes=_env_int("TASKCLOUD_MAX_SYNC_BYTES", 20 * 1024 * 1024),
            max_file_bytes=_env_int("TASKCLOUD_MAX_FILE_BYTES", 1024 * 1024),
            bootstrap=_env_bool("TASKCLOUD_BOOTSTRAP", True),
            probe_preview=_env_bool("TASKCLOUD_PROBE_PREVIEW", True),
        )


class CloudService:
    """Lazily builds and caches a :class:`CloudComputer` per project."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        config: CloudServiceConfig | None = None,
        client: TaskCloudClient | None = None,
        budget: CloudBudget | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.config = config or CloudServiceConfig.from_env()
        self.client = client or TaskCloudClient()
        self.budget = budget or CloudBudget(
            self.data_dir / "cloud" / "budget.json",
            config=CloudBudgetConfig(
                free_hours=self.config.free_hours,
                reserve_hours=self.config.reserve_hours,
                max_session_seconds=self.config.max_session_seconds,
                allow_paid=self.config.allow_paid,
                idle_timeout=self.config.idle_timeout,
            ),
        )
        self._computers: dict[str, CloudComputer] = {}
        self._lock = threading.RLock()

    @property
    def enabled(self) -> bool:
        return bool(self.config.enabled and self.client.configured)

    def _cloud_config(self) -> CloudConfig:
        return CloudConfig(
            template=self.config.template,
            size=self.config.size,
            idle_timeout=self.config.idle_timeout,
            ttl_seconds=self.config.ttl_seconds,
            max_sync_files=self.config.max_sync_files,
            max_sync_bytes=self.config.max_sync_bytes,
            max_file_bytes=self.config.max_file_bytes,
            bootstrap=self.config.bootstrap,
            probe_preview=self.config.probe_preview,
            spend_limit_usd=self.config.spend_limit_usd,
        )

    def for_project(
        self,
        project_id: str,
        workspace: str | Path,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> CloudComputer:
        workspace = Path(workspace)
        with self._lock:
            computer = self._computers.get(project_id)
            if computer is None:
                computer = CloudComputer(
                    self.client,
                    self.budget,
                    workspace / ".freeagent" / "cloud.json",
                    project_id=project_id,
                    config=self._cloud_config(),
                    on_event=on_event,
                )
                self._computers[project_id] = computer
            elif on_event is not None:
                computer.on_event = on_event
            return computer

    def tools_for(
        self,
        project_id: str,
        workspace: str | Path,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> CloudTools | None:
        if not self.enabled:
            return None
        return CloudTools(self.for_project(project_id, workspace, on_event=on_event), workspace)

    def status(self, project_id: str, workspace: str | Path, *, refresh_usage: bool = False) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "reason": "TASKCLOUD_API_KEY is not set or cloud access is disabled",
                "budget": self.budget.summary(),
            }
        computer = self.for_project(project_id, workspace)
        try:
            return computer.status(refresh_usage=refresh_usage)
        except TaskCloudError as exc:
            return {"enabled": True, "error": str(exc), "budget": self.budget.summary()}

    def account(self) -> dict[str, Any]:
        summary: dict[str, Any] = {"enabled": self.enabled, "budget": self.budget.summary()}
        if not self.enabled:
            return summary
        try:
            limits = self.client.limits()
            self.budget.refresh_limits(limits, force=True)
            summary["limits"] = limits
            summary["budget"] = self.budget.summary()
        except TaskCloudError as exc:
            summary["error"] = str(exc)
        return summary

    def pause(self, project_id: str, workspace: str | Path) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "detail": "cloud is not configured"}
        return self.for_project(project_id, workspace).pause()

    def shutdown(self) -> None:
        """Pause every known VM so the free-hour clock stops with the server."""
        with self._lock:
            computers = list(self._computers.values())
        for computer in computers:
            try:
                computer.pause()
            except Exception:
                pass

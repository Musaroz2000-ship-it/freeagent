"""Cloud service container: one account, one computer per project.

TaskCloud remains the default. Set ``FREEAGENT_CLOUD_BACKEND=e2b`` (or provide
only ``E2B_API_KEY`` with ``auto``) to use the E2B adapter instead. The rest of
Free-Ares keeps talking to :class:`CloudComputer` and the ``cloud_*`` tools.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..browser import BrowserSession, BrowserTools
from .backends import E2BBackend, TaskCloudBackend
from .budget import CloudBudget, CloudBudgetConfig
from .client import TaskCloudClient
from .errors import CloudError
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


def _env_optional_int(name: str) -> int | None:
    raw = os.getenv(name)
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


@dataclass
class CloudServiceConfig:
    enabled: bool = False
    backend: str = "auto"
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
    e2b_template: str = "base"
    e2b_session_seconds: int = 3600
    e2b_free_hours: float = 20.0
    e2b_cpu_count: int | None = None
    e2b_memory_mb: int | None = None
    e2b_bootstrap: bool = False

    @classmethod
    def from_env(cls) -> "CloudServiceConfig":
        allow_paid = _env_bool("TASKCLOUD_ALLOW_PAID", False)
        size = os.getenv("TASKCLOUD_SIZE", "default").strip().lower()
        if size not in {"small", "default", "large"}:
            size = "default"
        if size != "default" and not allow_paid:
            size = "default"
        spend = _env_float("TASKCLOUD_SPEND_LIMIT_USD", 0.0)
        requested = os.getenv("FREEAGENT_CLOUD_BACKEND", "auto").strip().lower()
        if requested not in {"auto", "taskcloud", "e2b"}:
            requested = "auto"
        taskcloud_key = bool(os.getenv("TASKCLOUD_API_KEY"))
        e2b_key = bool(os.getenv("E2B_API_KEY"))
        selected = requested
        if selected == "auto":
            selected = "taskcloud" if taskcloud_key else ("e2b" if e2b_key else "taskcloud")
        enabled = _env_bool("FREEAGENT_CLOUD_ENABLED", True) and (
            taskcloud_key if selected == "taskcloud" else e2b_key
        )
        return cls(
            enabled=enabled,
            backend=requested,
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
            e2b_template=os.getenv("E2B_TEMPLATE", "base").strip() or "base",
            e2b_session_seconds=max(
                60, min(86400, _env_int("E2B_SESSION_SECONDS", 3600))
            ),
            e2b_free_hours=_env_float("E2B_FREE_HOURS", 20.0),
            e2b_cpu_count=_env_optional_int("E2B_CPU_COUNT"),
            e2b_memory_mb=_env_optional_int("E2B_MEMORY_MB"),
            e2b_bootstrap=_env_bool("E2B_BOOTSTRAP", False),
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
        backend: Any = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.config = config or CloudServiceConfig.from_env()
        self.backend = backend or self._make_backend(client)
        # Kept for callers that used the old TaskCloud-only attribute.
        self.client = getattr(self.backend, "client", None)
        provider = self.backend.label
        is_e2b = self.backend.name == "e2b"
        free_hours = self.config.free_hours if not is_e2b else self.config.e2b_free_hours
        max_session = self.config.max_session_seconds if not is_e2b else float(self.config.e2b_session_seconds)
        budget_name = "budget.json" if not is_e2b else f"budget-{self.backend.name}.json"
        self.budget = budget or CloudBudget(
            self.data_dir / "cloud" / budget_name,
            config=CloudBudgetConfig(
                free_hours=free_hours,
                reserve_hours=self.config.reserve_hours,
                max_session_seconds=max_session,
                allow_paid=self.config.allow_paid,
                idle_timeout=self.config.idle_timeout,
                provider=provider,
            ),
        )
        self._computers: dict[str, CloudComputer] = {}
        self._lock = threading.RLock()

    def _make_backend(self, client: TaskCloudClient | None) -> Any:
        if client is not None:
            return TaskCloudBackend(client)
        name = self.config.backend
        if name == "auto":
            if os.getenv("TASKCLOUD_API_KEY"):
                name = "taskcloud"
            elif os.getenv("E2B_API_KEY"):
                name = "e2b"
            else:
                name = "taskcloud"
        if name == "e2b":
            return E2BBackend(
                template=self.config.e2b_template,
                session_seconds=self.config.e2b_session_seconds,
                idle_timeout=self.config.idle_timeout,
                cpu_count=self.config.e2b_cpu_count,
                memory_mb=self.config.e2b_memory_mb,
            )
        return TaskCloudBackend()

    @property
    def enabled(self) -> bool:
        return bool(self.config.enabled and self.backend.configured)

    @property
    def provider(self) -> str:
        return self.backend.name

    def _cloud_config(self) -> CloudConfig:
        is_e2b = self.backend.name == "e2b"
        return CloudConfig(
            template=self.config.e2b_template if is_e2b else self.config.template,
            size=self.config.size,
            idle_timeout=self.config.idle_timeout,
            ttl_seconds=self.config.ttl_seconds,
            max_sync_files=self.config.max_sync_files,
            max_sync_bytes=self.config.max_sync_bytes,
            max_file_bytes=self.config.max_file_bytes,
            bootstrap=self.config.e2b_bootstrap if is_e2b else self.config.bootstrap,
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
                    self.backend,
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

    def browser_tools_for(
        self,
        project_id: str,
        workspace: str | Path,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> BrowserTools | None:
        """Browser tools for one project, or ``None`` when the backend cannot host Chromium."""
        if not self.enabled or self.backend.name != "e2b":
            return None
        session = BrowserSession(
            self.for_project(project_id, workspace, on_event=on_event),
            on_event=on_event,
        )
        return BrowserTools(session, workspace)

    def status(self, project_id: str, workspace: str | Path, *, refresh_usage: bool = False) -> dict[str, Any]:
        if not self.enabled:
            return {
                "enabled": False,
                "provider": self.backend.name,
                "reason": (
                    f"{self.backend.label} is not configured: set {self.backend.api_key_env} "
                    f"or choose FREEAGENT_CLOUD_BACKEND=taskcloud|e2b"
                ),
                "budget": self.budget.summary(),
            }
        computer = self.for_project(project_id, workspace)
        try:
            result = computer.status(refresh_usage=refresh_usage)
        except CloudError as exc:
            return {
                "enabled": True,
                "provider": self.backend.name,
                "error": str(exc),
                "budget": self.budget.summary(),
            }
        result.setdefault("provider", self.backend.name)
        return result

    def account(self) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "enabled": self.enabled,
            "provider": self.backend.name,
            "budget": self.budget.summary(),
        }
        if not self.enabled:
            return summary
        try:
            limits = self.backend.limits()
            self.budget.refresh_limits(limits, force=True)
            summary["limits"] = limits
            if self.backend.name != "taskcloud":
                summary["account"] = self.backend.account()
            summary["budget"] = self.budget.summary()
        except CloudError as exc:
            summary["error"] = str(exc)
        return summary

    def pause(self, project_id: str, workspace: str | Path) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "detail": "cloud is not configured"}
        return self.for_project(project_id, workspace).pause()

    def shutdown(self) -> None:
        """Pause every known VM so the provider's billing clock stops."""
        with self._lock:
            computers = list(self._computers.values())
        for computer in computers:
            try:
                computer.pause()
            except Exception:
                pass

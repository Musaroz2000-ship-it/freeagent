"""The small interface every cloud-computer provider must implement."""

from __future__ import annotations

from typing import Any, Protocol

from ..client import ExecResult


class CloudBackend(Protocol):
    """Provider operations used by :class:`freeagent.cloud.manager.CloudComputer`.

    Sandbox dictionaries are normalised by each backend to the TaskCloud shape:
    ``id``, ``state``, ``size``, ``ports`` and optional ``url_template``.
    """

    name: str
    label: str
    api_key_env: str

    @property
    def configured(self) -> bool: ...

    def create_sandbox(
        self,
        *,
        template: str = "base",
        size: str = "default",
        name: str | None = None,
        auto_pause: dict[str, Any] | None = None,
        ttl_seconds: int | None = None,
        labels: dict[str, str] | None = None,
        metadata: dict[str, Any] | None = None,
        ports: list[dict[str, Any]] | None = None,
        wait: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]: ...

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any]: ...

    def resume_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]: ...

    def pause_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]: ...

    def delete_sandbox(self, sandbox_id: str) -> dict[str, Any]: ...

    def exec(
        self,
        sandbox_id: str,
        *,
        command: str,
        cwd: str | None = None,
        timeout_seconds: int = 300,
        background: bool = False,
    ) -> ExecResult: ...

    def write_file(
        self, sandbox_id: str, path: str, content: str | bytes, *, mode: str | None = None
    ) -> dict[str, Any]: ...

    def read_file(self, sandbox_id: str, path: str) -> bytes: ...

    def list_files(
        self, sandbox_id: str, path: str = "/home/user", *, recursive: bool = False
    ) -> list[dict[str, Any]]: ...

    def commands(self, sandbox_id: str, *, limit: int = 20) -> Any: ...

    def get_command(self, sandbox_id: str, command_id: str) -> Any: ...

    def expose_port(self, sandbox_id: str, port: int, *, visibility: str = "public") -> dict[str, Any]: ...

    def usage(self, **params: Any) -> dict[str, Any]: ...

    def limits(self) -> dict[str, Any]: ...

    def account(self) -> dict[str, Any]: ...

    def set_spend_limit(self, monthly_limit_usd: float, *, on_limit: str = "pause_running") -> dict[str, Any]: ...

"""TaskCloud adapter for the provider-neutral cloud backend interface."""

from __future__ import annotations

from typing import Any

from ..client import ExecResult, TaskCloudClient


class TaskCloudBackend:
    name = "taskcloud"
    label = "TaskCloud"
    api_key_env = "TASKCLOUD_API_KEY"

    def __init__(self, client: TaskCloudClient | None = None) -> None:
        self.client = client or TaskCloudClient()

    @property
    def configured(self) -> bool:
        return self.client.configured

    def create_sandbox(self, **kwargs: Any) -> dict[str, Any]:
        return self.client.create_sandbox(**kwargs)

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        return self.client.get_sandbox(sandbox_id)

    def resume_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        return self.client.resume_sandbox(sandbox_id, wait=wait)

    def pause_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        return self.client.pause_sandbox(sandbox_id, wait=wait)

    def delete_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        return self.client.delete_sandbox(sandbox_id)

    def exec(
        self,
        sandbox_id: str,
        *,
        command: str,
        cwd: str | None = None,
        timeout_seconds: int = 300,
        background: bool = False,
    ) -> ExecResult:
        return self.client.exec(
            sandbox_id,
            command=command,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            background=background,
        )

    def write_file(
        self, sandbox_id: str, path: str, content: str | bytes, *, mode: str | None = None
    ) -> dict[str, Any]:
        return self.client.write_file(sandbox_id, path, content, mode=mode)

    def read_file(self, sandbox_id: str, path: str) -> bytes:
        return self.client.read_file(sandbox_id, path)

    def list_files(
        self, sandbox_id: str, path: str = "/home/user", *, recursive: bool = False
    ) -> list[dict[str, Any]]:
        return self.client.list_files(sandbox_id, path, recursive=recursive)

    def commands(self, sandbox_id: str, *, limit: int = 20) -> Any:
        return self.client.commands(sandbox_id, limit=limit)

    def get_command(self, sandbox_id: str, command_id: str) -> Any:
        return self.client.get_command(sandbox_id, command_id)

    def expose_port(self, sandbox_id: str, port: int, *, visibility: str = "public") -> dict[str, Any]:
        return self.client.expose_port(sandbox_id, port, visibility=visibility)

    def usage(self, **params: Any) -> dict[str, Any]:
        return self.client.usage(**params)

    def limits(self) -> dict[str, Any]:
        return self.client.limits()

    def account(self) -> dict[str, Any]:
        return self.client.account()

    def set_spend_limit(self, monthly_limit_usd: float, *, on_limit: str = "pause_running") -> dict[str, Any]:
        return self.client.set_spend_limit(monthly_limit_usd, on_limit=on_limit)

"""TaskCloud tools exposed to the existing FreeAgent agents.

The toolkit plugs into :class:`freeagent.mini.tools.Workspace` the same way the
GitHub toolkit does, so the multi-agent engine, the web platform and the
Telegram bot all share one implementation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .client import TaskCloudError
from .manager import CloudComputer

MAX_TOOL_OUTPUT = 12_000
CLOUD_TOOLS = (
    "cloud_status",
    "cloud_exec",
    "cloud_write_file",
    "cloud_read_file",
    "cloud_list_files",
    "cloud_expose_port",
    "cloud_start_server",
    "cloud_sync",
    "cloud_pull",
    "cloud_logs",
    "cloud_pause",
)


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated {len(text) - limit} chars]"


def _json(data: Any) -> str:
    return _truncate(json.dumps(data, indent=2, ensure_ascii=False, default=str))


class CloudTools:
    """Namespaced cloud tools bound to one project computer."""

    def __init__(self, computer: CloudComputer, workspace_root: str | Path) -> None:
        self.computer = computer
        self.workspace_root = Path(workspace_root).resolve()

    @staticmethod
    def names() -> frozenset[str]:
        return frozenset(CLOUD_TOOLS)

    def handles(self, name: str) -> bool:
        return name in self.names()

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "cloud_status",
                    "description": (
                        "Show the TaskCloud Linux computer: sandbox state, free hours left, "
                        "public preview URLs. Call this before using the computer."
                    ),
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_exec",
                    "description": (
                        "Run a shell command on the TaskCloud Ubuntu VM (root via sudo). Use it to "
                        "install dependencies, run tests, build and start servers. Returns exit code, "
                        "stdout and stderr."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "cwd": {"type": "string", "description": "Remote directory, default the app dir"},
                            "timeout": {"type": "number", "description": "Seconds, max 600"},
                        },
                        "required": ["command"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_write_file",
                    "description": "Write a text file on the TaskCloud VM, inside /home/user/app by default.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_read_file",
                    "description": "Read a text file from the TaskCloud VM.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_list_files",
                    "description": "List files on the TaskCloud VM.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "recursive": {"type": "boolean", "default": False},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_expose_port",
                    "description": "Expose a port on the VM and return its public HTTPS URL.",
                    "parameters": {
                        "type": "object",
                        "properties": {"port": {"type": "number"}},
                        "required": ["port"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_start_server",
                    "description": (
                        "Start a long-running server in the background and expose its port. "
                        "Returns the public HTTPS preview URL."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "port": {"type": "number"},
                            "cwd": {"type": "string"},
                        },
                        "required": ["command", "port"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_sync",
                    "description": (
                        "Upload the local project files to /home/user/app on the VM. Call it after "
                        "writing files locally, before installing dependencies or running tests."
                    ),
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_pull",
                    "description": "Download files generated on the VM back into the local project.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_logs",
                    "description": (
                        "Read recent command history on the VM, or one command's output by id. "
                        "Use it to inspect a failed background server."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"command_id": {"type": "string"}},
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "cloud_pause",
                    "description": "Pause the VM to stop the free-hour clock. It wakes on the next cloud call.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        ]

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        if name not in self.names():
            return f"ERROR: unknown cloud tool {name!r}"
        try:
            handler = getattr(self, f"_tool_{name}")
            return handler(**arguments)
        except TaskCloudError as exc:
            return f"ERROR: TaskCloud: {exc}"
        except (ValueError, TypeError, OSError) as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"

    # -- handlers ---------------------------------------------------------

    def _tool_cloud_status(self) -> str:
        return _json(self.computer.status())

    def _tool_cloud_exec(self, command: str, cwd: str = ".", timeout: float = 300) -> str:
        result = self.computer.exec(str(command), cwd=cwd, timeout_seconds=int(timeout))
        return _truncate(
            f"exit={result.exit_code} duration_ms={result.duration_ms}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )

    def _tool_cloud_write_file(self, path: str, content: str) -> str:
        return _json(self.computer.write_file(path, content))

    def _tool_cloud_read_file(self, path: str) -> str:
        return _truncate(self.computer.read_file(path))

    def _tool_cloud_list_files(self, path: str = ".", recursive: bool = False) -> str:
        entries = self.computer.list_files(path, recursive=bool(recursive))
        lines = [
            f"{entry.get('type', 'file'):5} {entry.get('path', entry.get('name', ''))} "
            f"{entry.get('size', '')}".strip()
            for entry in entries
        ]
        return _truncate("\n".join(lines) or "(empty)")

    def _tool_cloud_expose_port(self, port: int) -> str:
        return _json(self.computer.expose_port(int(port)))

    def _tool_cloud_start_server(self, command: str, port: int, cwd: str = ".") -> str:
        return _json(self.computer.start_server(str(command), int(port), cwd=cwd))

    def _tool_cloud_sync(self) -> str:
        return _json(self.computer.sync_from_local(self.workspace_root))

    def _tool_cloud_pull(self, path: str = ".") -> str:
        return _json(self.computer.pull_to_local(path, self.workspace_root))

    def _tool_cloud_logs(self, command_id: str = "") -> str:
        return _json(self.computer.logs(command_id or None))

    def _tool_cloud_pause(self) -> str:
        return _json(self.computer.pause())

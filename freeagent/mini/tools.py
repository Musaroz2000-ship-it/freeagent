"""File and command tools used by the mini agent loop.

Every path is resolved inside a single workspace root; anything that escapes it
is rejected. Commands run through the shared namespace sandbox
(:mod:`freeagent.isolation`): a bubblewrap process with only the project
workspace mounted, a cleared allowlist environment and no host access. When no
sandbox is available the tool refuses to run the command -- there is no
unsandboxed fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..isolation import IsolationBackend, run_shell

MAX_OUTPUT_CHARS = 8000
DENIED_COMMANDS = ("sudo ", "rm -rf /", "mkfs", "shutdown", "reboot", "dd if=", ":(){", "chmod -R 777 /")


_ARGUMENT_HINTS = {
    "write_file": (
        "Call write_file again with both 'path' and 'content': 'content' must be the "
        "full file text, not a description of it."
    ),
    "edit_file": "Pass 'path', the exact 'old' text and the 'new' text to put in its place.",
}


class ToolError(RuntimeError):
    """A tool call that cannot be honoured."""


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated {len(text) - limit} chars]"


class Workspace:
    """A directory the agent may read, write and run commands in."""

    def __init__(
        self,
        root: str | Path,
        *,
        command_timeout: float = 60.0,
        max_output: int = MAX_OUTPUT_CHARS,
        github: Any = None,
        cloud: Any = None,
        browser: Any = None,
        documents: Any = None,
        isolation: IsolationBackend | None = None,
        network: bool = True,
    ):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.command_timeout = command_timeout
        self.max_output = max_output
        self.github = github
        self.cloud = cloud
        self.browser = browser
        self.documents = documents
        self.isolation = isolation
        self.network = network
        self._required: dict[str, list[str]] | None = None

    def resolve(self, path: str) -> Path:
        target = (self.root / str(path)).resolve()
        if target != self.root and self.root not in target.parents:
            raise ToolError(f"path {path!r} escapes the workspace")
        return target

    def write_file(self, path: str, content: str, mode: str = "w") -> str:
        if mode not in {"w", "a"}:
            raise ToolError("mode must be 'w' or 'a'")
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open(mode, encoding="utf-8") as handle:
            handle.write(content)
        return f"{'appended to' if mode == 'a' else 'wrote'} {path} ({len(content)} chars)"

    def read_file(self, path: str) -> str:
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"{path} does not exist")
        return _truncate(target.read_text(encoding="utf-8", errors="replace"), self.max_output)

    def edit_file(self, path: str, old: str, new: str) -> str:
        if not old:
            raise ToolError("'old' must not be empty")
        target = self.resolve(path)
        if not target.is_file():
            raise ToolError(f"{path} does not exist")
        text = target.read_text(encoding="utf-8")
        occurrences = text.count(old)
        if occurrences != 1:
            raise ToolError(f"expected exactly one match for 'old' in {path}, found {occurrences}")
        target.write_text(text.replace(old, new), encoding="utf-8")
        return f"edited {path} (replaced 1 occurrence)"

    def list_files(self, limit: int = 200) -> str:
        entries = sorted(
            str(p.relative_to(self.root)) + ("/" if p.is_dir() else "")
            for p in self.root.rglob("*")
            if ".freeagent" not in p.parts and "__pycache__" not in p.parts
        )
        if not entries:
            return "(workspace is empty)"
        shown = entries[:limit]
        suffix = f"\n... [{len(entries) - limit} more]" if len(entries) > limit else ""
        return "\n".join(shown) + suffix

    def run_command(self, command: str, timeout: float | None = None) -> str:
        command = command.strip()
        if not command:
            raise ToolError("command is empty")
        lowered = command.lower()
        for denied in DENIED_COMMANDS:
            if denied in lowered:
                raise ToolError(f"command rejected by denylist: {denied!r}")
        limit = timeout or self.command_timeout
        result = run_shell(
            command,
            self.root,
            isolation=self.isolation,
            timeout=limit,
            network=self.network,
            max_output=self.max_output,
        )
        if result.blocked:
            raise ToolError(f"command not run: {result.blocked}")
        if result.timed_out:
            return f"exit=timeout after {limit}s"
        return _truncate(
            f"exit={result.exit_code}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            self.max_output,
        )

    def schemas(self) -> list[dict[str, Any]]:
        schemas = self._local_schemas()
        if self.github is not None:
            schemas.extend(self.github.schemas())
        if self.cloud is not None:
            schemas.extend(self.cloud.schemas())
        if self.browser is not None:
            schemas.extend(self.browser.schemas())
        if self.documents is not None:
            schemas.extend(self.documents.schemas())
        return schemas

    def _local_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": "Create or overwrite a file inside the workspace.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "Relative file path"},
                            "content": {"type": "string"},
                            "mode": {"type": "string", "enum": ["w", "a"], "default": "w"},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file from the workspace.",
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
                    "name": "edit_file",
                    "description": "Replace exactly one occurrence of a string in a file.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "old": {"type": "string"},
                            "new": {"type": "string"},
                        },
                        "required": ["path", "old", "new"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "List files in the workspace.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": "Run a shell command with the workspace as cwd.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "command": {"type": "string"},
                            "timeout": {"type": "number", "description": "Seconds, default 60"},
                        },
                        "required": ["command"],
                    },
                },
            },
        ]

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        """Execute a tool by name, converting failures into model-readable text."""
        if self.github is not None and self.github.handles(name):
            return self.github.dispatch(name, arguments)
        if self.cloud is not None and self.cloud.handles(name):
            return self.cloud.dispatch(name, arguments)
        if self.browser is not None and self.browser.handles(name):
            return self.browser.dispatch(name, arguments)
        if self.documents is not None and self.documents.handles(name):
            return self.documents.dispatch(name, arguments)
        allowed = {"write_file", "read_file", "edit_file", "list_files", "run_command"}
        if name not in allowed:
            available = (
                set(allowed)
                | (self.github.names() if self.github is not None else set())
                | (self.cloud.names() if self.cloud is not None else set())
                | (self.documents.names() if self.documents is not None else set())
            )
            return f"ERROR: unknown tool {name!r}. Available: {', '.join(sorted(available))}"
        missing = [key for key in self._required_arguments(name) if key not in arguments]
        if missing:
            return f"ERROR: {name} is missing required argument(s): {', '.join(missing)}. " + _ARGUMENT_HINTS.get(
                name, "Call the tool again with every required argument filled in."
            )
        try:
            return getattr(self, name)(**arguments)
        except ToolError as exc:
            return f"ERROR: {exc}"
        except TypeError as exc:
            return f"ERROR: bad arguments for {name}: {exc}"

    def _required_arguments(self, name: str) -> list[str]:
        """Required fields of the five local tools; remote tools validate themselves."""
        if self._required is None:
            self._required = {
                schema["function"]["name"]: list(
                    (schema["function"].get("parameters") or {}).get("required") or []
                )
                for schema in self._local_schemas()
            }
        return self._required.get(name, [])

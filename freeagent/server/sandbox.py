"""Process sandbox: isolated terminal commands with rlimits, plus preview servers."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from ..isolation import (
    IsolationBackend,
    IsolationUnavailable,
    _rlimit_preexec,
    detect_isolation,
)
from .config import ServerConfig
from .security import CommandPolicy, SecurityError


class TerminalDisabled(RuntimeError):
    """Local execution is refused because no sandbox is available."""


@dataclass
class ExecResult:
    command: str
    argv: list[str]
    exit_code: int | None
    output: str
    duration_s: float
    timed_out: bool = False
    blocked: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "argv": self.argv,
            "exit_code": self.exit_code,
            "output": self.output,
            "duration_s": round(self.duration_s, 3),
            "timed_out": self.timed_out,
            "blocked": self.blocked,
        }


class TerminalSandbox:
    """Runs allowlisted programs inside a project workspace, never through a shell.

    The allowlist is defence in depth; the boundary is the namespace sandbox
    from :mod:`freeagent.isolation`. Without a working sandbox the
    terminal refuses to run anything instead of executing on the host.
    """

    def __init__(self, config: ServerConfig, *, isolation: IsolationBackend | None = None) -> None:
        self.config = config
        self.isolation = isolation if isolation is not None else detect_isolation()
        self.policy = CommandPolicy(config.allowed_programs, config.denied_programs)
        self._lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}

    @property
    def enabled(self) -> bool:
        return bool(self.config.terminal_enabled) and self.isolation.available

    @property
    def disabled_reason(self) -> str | None:
        if not self.config.terminal_enabled:
            return "the local terminal is disabled by FREEAGENT_TERMINAL=off"
        if not self.isolation.available:
            return (
                "the local terminal is disabled: commands cannot be isolated from "
                f"the Free-Ares process ({self.isolation.reason}). Install bubblewrap "
                "and allow unprivileged user namespaces, or run commands on the "
                "cloud computer (E2B/TaskCloud) instead."
            )
        return None

    def describe(self) -> dict[str, Any]:
        info = self.isolation.describe()
        return {
            **info,
            "enabled": self.enabled,
            "reason": self.disabled_reason,
            "network": bool(self.config.terminal_network),
        }

    def _spawn(
        self,
        workspace: Path,
        command: str,
        *,
        network: bool | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        if not self.enabled:
            raise TerminalDisabled(self.disabled_reason or "the local terminal is disabled")
        argv = self.policy.parse(command)
        self.policy.validate_paths(workspace, argv)
        wrapped = self.isolation.wrap(
            workspace,
            argv,
            network=self.config.terminal_network if network is None else network,
            extra_env=extra_env,
        )
        return subprocess.Popen(
            wrapped,
            cwd=str(workspace),
            env=self.isolation.env(workspace),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            start_new_session=True,
            preexec_fn=_rlimit_preexec(),
        )

    def run(self, project_id: str, workspace: Path, command: str) -> ExecResult:
        started = time.monotonic()
        try:
            proc = self._spawn(workspace, command)
        except TerminalDisabled as exc:
            return ExecResult(command, [], None, "", 0.0, blocked=str(exc))
        except (SecurityError, IsolationUnavailable) as exc:
            return ExecResult(command, [], None, "", 0.0, blocked=str(exc))
        except (OSError, subprocess.SubprocessError) as exc:
            return ExecResult(command, [], None, f"failed to start: {exc}", 0.0, blocked=str(exc))
        argv = list(proc.args)

        with self._lock:
            self._procs[project_id] = proc
        expired = self._watchdog(proc)
        chunks: list[str] = []
        total = 0
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                chunks.append(line)
                total += len(line)
                if total > self.config.terminal_output_limit:
                    chunks.append("\n[output truncated]\n")
                    self._kill(proc)
                    break
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._kill(proc)
        finally:
            with self._lock:
                self._procs.pop(project_id, None)
        timed_out = expired.is_set()
        return ExecResult(
            command=command,
            argv=argv,
            exit_code=proc.returncode,
            output="".join(chunks) if total <= self.config.terminal_output_limit else "".join(chunks),
            duration_s=time.monotonic() - started,
            timed_out=timed_out,
        )

    def stream(self, project_id: str, workspace: Path, command: str) -> Iterator[dict[str, Any]]:
        """Yield output lines as they appear, then the exit code."""
        started = time.monotonic()
        try:
            proc = self._spawn(workspace, command)
        except (TerminalDisabled, SecurityError, IsolationUnavailable, OSError, subprocess.SubprocessError) as exc:
            yield {"type": "error", "message": str(exc)}
            yield {"type": "exit", "exit_code": None}
            return

        with self._lock:
            self._procs[project_id] = proc
        expired = self._watchdog(proc)
        yield {"type": "start", "argv": list(proc.args), "pid": proc.pid}
        produced = 0
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if produced > self.config.terminal_output_limit:
                    yield {"type": "error", "message": "output limit reached, killing process"}
                    self._kill(proc)
                    break
                produced += len(line)
                yield {"type": "output", "line": line.rstrip("\n")}
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._kill(proc)
        finally:
            with self._lock:
                self._procs.pop(project_id, None)
        timed_out = expired.is_set()
        if timed_out:
            yield {"type": "error", "message": f"timeout after {self.config.terminal_timeout:.0f}s, process killed"}
        yield {
            "type": "exit",
            "exit_code": proc.returncode,
            "timed_out": timed_out,
            "duration_s": round(time.monotonic() - started, 3),
        }

    def _watchdog(self, proc: subprocess.Popen) -> threading.Event:
        """Kill the process group on timeout, even if it prints nothing."""
        expired = threading.Event()

        def expire() -> None:
            expired.set()
            self._kill(proc)

        timer = threading.Timer(self.config.terminal_timeout, expire)
        timer.daemon = True
        timer.start()
        # cancel once the process exits
        threading.Thread(target=lambda: (proc.wait(), timer.cancel()), daemon=True).start()
        return expired

    def stop(self, project_id: str) -> bool:
        with self._lock:
            proc = self._procs.get(project_id)
        if proc is None:
            return False
        self._kill(proc)
        return True

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
_DIRECTORY_FLAGS = {"--directory", "--dir", "-d"}
_BIND_FLAGS = {"--bind", "--bind-address", "-b"}


def _flag_value(argv: list[str], index: int, flag: str) -> str | None:
    arg = argv[index]
    if arg == flag:
        return argv[index + 1] if index + 1 < len(argv) else ""
    for prefix in (f"{flag}=",):
        if arg.startswith(prefix):
            return arg[len(prefix) :]
    return None


def _validate_preview_argv(argv: list[str], workspace: Path) -> None:
    """A preview may only serve the project workspace, on loopback.

    ``CommandPolicy.validate_paths`` only inspects absolute arguments, so a
    relative ``--directory ../..`` would otherwise escape the project.
    """
    root = workspace.resolve()
    for index in range(1, len(argv)):
        for flag in _DIRECTORY_FLAGS:
            value = _flag_value(argv, index, flag)
            if value is None:
                continue
            candidate = Path(value)
            target = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
            if target != root and root not in target.parents:
                raise SecurityError("preview directory must stay inside the project workspace")
        for flag in _BIND_FLAGS:
            value = _flag_value(argv, index, flag)
            if value is not None and value not in _LOOPBACK:
                raise SecurityError("preview server must bind to loopback only")


class PreviewManager:
    """Starts a project's dev server on a private port and proxies to it.

    The server runs inside the same namespace sandbox as the terminal, so it
    only sees the project workspace. Directory and bind arguments are validated
    as well: a preview may never publish another part of the filesystem.
    """

    def __init__(self, config: ServerConfig, terminal: TerminalSandbox) -> None:
        self.config = config
        self.terminal = terminal
        self._servers: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start(self, project_id: str, workspace: Path, command: str | None = None) -> dict[str, Any]:
        self.stop(project_id)
        if not self.terminal.enabled:
            raise TerminalDisabled(self.terminal.disabled_reason or "the preview server is disabled")
        port = _free_port()
        cmd = command or f"python -m http.server {port} --bind 127.0.0.1 --directory ."
        argv = self.terminal.policy.parse(cmd)
        self.terminal.policy.validate_paths(workspace, argv)
        _validate_preview_argv(argv, workspace)
        wrapped = self.terminal.isolation.wrap(
            workspace,
            argv,
            network=True,
            extra_env={"PORT": str(port)},
        )
        proc = subprocess.Popen(
            wrapped,
            cwd=str(workspace),
            env=self.terminal.isolation.env(workspace),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
            preexec_fn=_rlimit_preexec(cpu_seconds=600, memory_bytes=1_000_000_000),
        )
        info = {"pid": proc.pid, "port": port, "command": cmd, "started_at": time.time(), "proc": proc}
        with self._lock:
            self._servers[project_id] = info
        time.sleep(0.4)
        if proc.poll() is not None:
            output = ""
            if proc.stdout is not None:
                output = proc.stdout.read()[:2000]
            with self._lock:
                self._servers.pop(project_id, None)
            raise RuntimeError(f"preview server exited immediately: {output.strip() or proc.returncode}")
        return {
            "alive": True,
            "port": port,
            "pid": proc.pid,
            "command": cmd,
            "url": f"/api/projects/{project_id}/preview/",
        }

    def stop(self, project_id: str) -> bool:
        with self._lock:
            info = self._servers.pop(project_id, None)
        if not info:
            return False
        proc = info["proc"]
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        return True

    def status(self, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            info = self._servers.get(project_id)
        if not info:
            return None
        proc = info["proc"]
        alive = proc.poll() is None
        return {
            "alive": alive,
            "pid": info["pid"],
            "port": info["port"],
            "command": info["command"],
            "url": f"/api/projects/{project_id}/preview/",
        }

    def target(self, project_id: str) -> tuple[str, int] | None:
        with self._lock:
            info = self._servers.get(project_id)
        if not info:
            return None
        return "127.0.0.1", int(info["port"])

"""Namespace isolation for every command an agent can run.

``CommandPolicy`` (allowlisted programs, no shell) is defence in depth only:
allowed interpreters such as ``python``, ``node`` and ``git`` can execute
arbitrary code, so an allowlist cannot keep a command inside the workspace or
away from the server's own files and environment.

The security boundary is the sandbox built here: a bubblewrap process with its
own mount, pid, ipc and uts namespaces, a cleared environment, no capabilities
and a filesystem where only the project workspace is writable. Everything else
on the host -- the data directory with the SQLite database and the admin
password file, the server's checkout, ``$HOME`` -- is simply not mounted.

The same backend is used by the HTTP terminal, the preview server, the agent's
``run_command`` tool and the verification ``cmd:`` checks. If no sandbox can be
built, all of them refuse to run commands. There is no unsandboxed fallback: a
deployment without namespaces must use the cloud computer instead.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

BWRAP_PROBE_TIMEOUT = 5.0

#: Mounted read-only inside the sandbox. Nothing else from the host is visible.
SYSTEM_DIRS = ("/usr", "/etc", "/opt")

#: Merged-/usr distributions ship these as symlinks; recreate them instead of
#: bind-mounting so the sandbox works on both layouts.
MERGED_USR = {
    "/bin": "usr/bin",
    "/sbin": "usr/sbin",
    "/lib": "usr/lib",
    "/lib64": "usr/lib64",
    "/lib32": "usr/lib32",
}

#: The only environment the launcher and the sandboxed process receive. This is
#: an allowlist: no API keys, no tokens, no server ``HOME``. ``HOME`` and
#: ``PWD`` are added per invocation and point at the project workspace.
SANDBOX_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "TERM": "dumb",
    "PYTHONUNBUFFERED": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "NPM_CONFIG_UPDATE_NOTIFIER": "false",
    "CI": "1",
}


class IsolationUnavailable(RuntimeError):
    """Raised when a command cannot be run without a working sandbox."""


class IsolationBackend(Protocol):
    """Builds the launcher command line for one sandboxing mechanism."""

    name: str
    available: bool
    reason: str | None

    def wrap(
        self,
        workspace: Path,
        argv: Sequence[str],
        *,
        network: bool = True,
        extra_env: Mapping[str, str] | None = None,
    ) -> list[str]: ...

    def env(self, workspace: Path) -> dict[str, str]: ...

    def describe(self) -> dict[str, Any]: ...


def _prefix_args(prefixes: Sequence[str] | None = None) -> list[str]:
    """Mount the running interpreter (venv) read-only when it lives outside /usr.

    Without this a deployment that installs the server into a virtualenv cannot
    run ``python -m pytest`` inside the sandbox. The prefix holds packages and
    the interpreter, not server secrets.
    """
    args: list[str] = []
    seen: set[str] = set()
    covered = ("/usr", "/etc", "/opt", "/proc", "/dev", "/sys", "/bin", "/sbin", "/lib")
    if prefixes is None:
        prefixes = (sys.prefix, getattr(sys, "base_prefix", sys.prefix))
    for prefix in prefixes:
        if not prefix or prefix in {"/", ""} or prefix in seen:
            continue
        seen.add(prefix)
        if prefix.startswith(covered):
            continue
        if os.path.isdir(prefix):
            args += ["--ro-bind", prefix, prefix]
    return args


def _rootfs_args() -> list[str]:
    args: list[str] = []
    for path in SYSTEM_DIRS:
        if os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for path, target in MERGED_USR.items():
        if os.path.islink(path):
            args += ["--symlink", target, path]
        elif os.path.isdir(path):
            args += ["--ro-bind", path, path]
    args += _prefix_args()
    args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/dev/shm"]
    args += ["--tmpfs", "/tmp", "--tmpfs", "/var/tmp", "--tmpfs", "/run"]
    return args


def _rlimit_preexec(cpu_seconds: int = 30, memory_bytes: int = 1_500_000_000, file_bytes: int = 20_000_000):
    try:  # POSIX only; the platform targets Linux servers
        import resource
    except ImportError:  # pragma: no cover
        return None

    def apply() -> None:  # runs in the child before exec
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_bytes, file_bytes))
        resource.setrlimit(resource.RLIMIT_NOFILE, (512, 512))

    return apply


class BubblewrapIsolation:
    """bubblewrap sandbox: new namespaces, cleared env, workspace-only writes."""

    name = "bubblewrap"

    def __init__(self, bwrap: str = "bwrap", *, version: str | None = None) -> None:
        self.bwrap = bwrap
        self.version = version
        self.available = True
        self.reason: str | None = None

    def env(self, workspace: Path) -> dict[str, str]:
        return dict(SANDBOX_ENV)

    def wrap(
        self,
        workspace: Path,
        argv: Sequence[str],
        *,
        network: bool = True,
        extra_env: Mapping[str, str] | None = None,
    ) -> list[str]:
        raw = Path(workspace)
        if raw.is_symlink():
            raise IsolationUnavailable(f"workspace {raw} is a symlink; refusing to mount it")
        root = raw.resolve()
        if not root.is_dir():
            raise IsolationUnavailable(f"workspace {root} does not exist")
        if not argv:
            raise IsolationUnavailable("empty command")

        args = [self.bwrap]
        # A user namespace is required to create the other namespaces without
        # privileges. Root can unshare directly, and some nested container
        # runtimes refuse to mount a fresh /proc from inside a nested userns.
        if os.geteuid() != 0:
            args.append("--unshare-user")
        args += ["--unshare-pid", "--unshare-ipc", "--unshare-uts"]
        if not network:
            args.append("--unshare-net")
        args += ["--die-with-parent", "--new-session", "--clearenv", "--cap-drop", "ALL"]
        child_env = {
            **SANDBOX_ENV,
            "HOME": str(root),
            "PWD": str(root),
            "TMPDIR": "/tmp",
            **(extra_env or {}),
        }
        for key, value in child_env.items():
            args += ["--setenv", key, str(value)]
        args += _rootfs_args()
        args += [
            "--bind",
            str(root),
            str(root),
            "--chdir",
            str(root),
            "--",
            *argv,
        ]
        return args

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "available": True,
            "reason": None,
            "version": self.version,
            "namespaces": ["mount", "pid", "ipc", "uts"]
            + ([] if os.geteuid() == 0 else ["user"]),
        }


@dataclass(frozen=True)
class UnavailableIsolation:
    """Fail-closed placeholder: commands are refused, never run unsandboxed."""

    reason: str
    name: str = "none"
    available: bool = False

    def wrap(self, workspace: Path, argv: Sequence[str], **_: Any) -> list[str]:
        raise IsolationUnavailable(self.reason)

    def env(self, workspace: Path) -> dict[str, str]:
        return dict(SANDBOX_ENV)

    def describe(self) -> dict[str, Any]:
        return {"backend": self.name, "available": False, "reason": self.reason}


def _default_runner(args: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            list(args),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=BWRAP_PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stderr or proc.stdout or "").strip()


def detect_isolation(
    *,
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[[Sequence[str], Mapping[str, str]], tuple[int, str]] = _default_runner,
) -> IsolationBackend:
    """Return a working sandbox backend, or a fail-closed placeholder.

    The probe runs the real sandbox layout, so "available" means commands can
    actually be isolated here -- not merely that the binary exists.
    """
    bwrap = which("bwrap")
    if not bwrap:
        return UnavailableIsolation(
            "bubblewrap (bwrap) is not installed, so commands cannot be isolated "
            "from the Free-Ares process"
        )

    probe = [bwrap]
    if os.geteuid() != 0:
        probe.append("--unshare-user")
    probe += [
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--setenv",
        "PATH",
        SANDBOX_ENV["PATH"],
        *_rootfs_args(),
        "--",
        "/bin/true",
    ]
    code, stderr = runner(probe, SANDBOX_ENV)
    if code != 0:
        detail = (stderr or f"exit {code}").splitlines()[0][:200]
        return UnavailableIsolation(
            f"bubblewrap cannot create namespaces here ({detail}); the host blocks "
            "unprivileged user namespaces or namespace mounts"
        )

    version: str | None = None
    try:
        code, out = runner([bwrap, "--version"], SANDBOX_ENV)
        version = out if code == 0 and out else None
    except Exception:  # pragma: no cover - version is informational only
        version = None
    return BubblewrapIsolation(bwrap, version=version)


_cached: IsolationBackend | None = None


def default_isolation() -> IsolationBackend:
    """Process-wide backend, probed once. Tests replace ``_cached``."""
    global _cached
    if _cached is None:
        _cached = detect_isolation()
    return _cached


@dataclass(frozen=True)
class CommandResult:
    """Outcome of one sandboxed command."""

    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    blocked: str | None = None

    @property
    def output(self) -> str:
        return (self.stdout or "") + (self.stderr or "")


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def run_argv(
    argv: Sequence[str],
    workspace: Path,
    *,
    isolation: IsolationBackend | None = None,
    timeout: float = 60.0,
    network: bool = True,
    extra_env: Mapping[str, str] | None = None,
    max_output: int = 200_000,
) -> CommandResult:
    """Run ``argv`` inside the sandbox. Never falls back to the host."""
    backend = isolation or default_isolation()
    if not backend.available:
        return CommandResult(blocked=backend.reason or "local execution is disabled: no sandbox")
    if not argv:
        return CommandResult(blocked="empty command")
    try:
        wrapped = backend.wrap(workspace, argv, network=network, extra_env=extra_env)
    except IsolationUnavailable as exc:
        return CommandResult(blocked=str(exc))

    try:
        proc = subprocess.Popen(
            wrapped,
            cwd=str(workspace),
            env=backend.env(workspace),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            preexec_fn=_rlimit_preexec(cpu_seconds=max(30, int(timeout) + 5)),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CommandResult(blocked=f"failed to start the sandbox: {exc}")

    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover - unkillable child
            out, err = "", ""
        return CommandResult(proc.returncode, _cap(out or "", max_output), _cap(err or "", max_output), timed_out=True)
    return CommandResult(proc.returncode, _cap(out or "", max_output), _cap(err or "", max_output))


def run_shell(
    command: str,
    workspace: Path,
    *,
    isolation: IsolationBackend | None = None,
    timeout: float = 60.0,
    network: bool = True,
    extra_env: Mapping[str, str] | None = None,
    max_output: int = 200_000,
) -> CommandResult:
    """Run a shell command *inside* the sandbox (the shell never runs on the host)."""
    if not command or not command.strip():
        return CommandResult(blocked="empty command")
    return run_argv(
        ["/bin/sh", "-c", command],
        workspace,
        isolation=isolation,
        timeout=timeout,
        network=network,
        extra_env=extra_env,
        max_output=max_output,
    )

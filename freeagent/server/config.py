"""Server configuration, resolved from the environment once at startup."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Programs an agent (or a user) may run through the terminal endpoint.
DEFAULT_ALLOWED_PROGRAMS = (
    "python", "python3", "pip", "pytest", "node", "npm", "npx",
    "ls", "cat", "head", "tail", "wc", "grep", "find", "echo", "pwd",
    "mkdir", "touch", "cp", "mv", "git", "make", "unzip", "tar",
)

DENIED_PROGRAMS = (
    "sudo", "su", "doas", "rm", "rmdir", "dd", "mkfs", "mount", "umount",
    "shutdown", "reboot", "kill", "killall", "pkill", "curl", "wget",
    "ssh", "scp", "sftp", "nc", "netcat", "telnet", "chmod", "chown",
    "chroot", "nsenter", "docker", "podman", "systemctl", "service",
    "crontab", "at", "useradd", "userdel", "passwd", "apt", "apt-get",
    "yum", "dnf", "brew", "sh", "bash", "zsh", "fish", "eval", "exec",
)


def _env_flag(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", "disabled"}


@dataclass
class ServerConfig:
    data_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    session_ttl: float = 7 * 24 * 3600
    cookie_name: str = "fa_session"
    cookie_secure: bool = False
    # global guard rails
    max_global_runs: int = 2
    max_runs_per_project: int = 1
    max_upload_bytes: int = 5 * 1024 * 1024
    max_file_bytes: int = 2 * 1024 * 1024
    max_files_listed: int = 2000
    terminal_timeout: float = 60.0
    terminal_output_limit: int = 200_000
    # Local command execution is only allowed inside a namespace sandbox.
    # ``terminal_enabled`` turns it off explicitly; the sandbox probe can also
    # disable it when the host cannot isolate commands.
    terminal_enabled: bool = True
    terminal_network: bool = True
    preview_ttl: float = 3600.0
    # engine defaults per run
    max_requests_per_run: int = 20
    max_seconds_per_run: float = 900.0
    max_steps_per_task: int = 6
    allowed_programs: tuple[str, ...] = field(default_factory=lambda: DEFAULT_ALLOWED_PROGRAMS)
    denied_programs: tuple[str, ...] = field(default_factory=lambda: DENIED_PROGRAMS)
    admin_username: str = "admin"
    admin_password: str | None = None
    github_mode: str = "read"

    @classmethod
    def from_env(cls, data_dir: str | Path | None = None) -> "ServerConfig":
        base = Path(data_dir or os.environ.get("FREEAGENT_DATA_DIR") or "data")
        port = int(os.environ.get("FREEAGENT_PORT") or os.environ.get("PORT") or "8000")
        return cls(
            data_dir=base.resolve(),
            host=os.environ.get("FREEAGENT_HOST", "127.0.0.1"),
            port=port,
            cookie_secure=os.environ.get("FREEAGENT_COOKIE_SECURE", "0") == "1",
            max_global_runs=int(os.environ.get("FREEAGENT_MAX_GLOBAL_RUNS", "2")),
            max_requests_per_run=int(os.environ.get("FREEAGENT_MAX_REQUESTS", "20")),
            max_seconds_per_run=float(os.environ.get("FREEAGENT_MAX_SECONDS", "900")),
            max_steps_per_task=int(os.environ.get("FREEAGENT_MAX_STEPS", "6")),
            terminal_enabled=_env_flag("FREEAGENT_TERMINAL", default=True),
            terminal_network=_env_flag("FREEAGENT_TERMINAL_NETWORK", default=True),
            admin_username=os.environ.get("FREEAGENT_ADMIN_USER", "admin"),
            admin_password=os.environ.get("FREEAGENT_ADMIN_PASSWORD"),
            github_mode=os.environ.get("FREEAGENT_GITHUB_MODE", "read"),
        )

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "freeagent.db"

    @property
    def static_dir(self) -> Path:
        return Path(__file__).parent / "static"

    @property
    def secrets_path(self) -> Path:
        return self.data_dir / "admin-password.txt"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.projects_dir):
            path.mkdir(parents=True, exist_ok=True)

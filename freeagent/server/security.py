"""Password hashing, session tokens, path guards and command policy."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import shlex
from pathlib import Path

PBKDF2_ITERATIONS = 210_000


class SecurityError(RuntimeError):
    """Raised when a request would escape its sandbox or run a banned process."""


def hash_password(password: str, *, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    if not password:
        raise ValueError("password must not be empty")
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(stored: str, password: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    expected = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
    return hmac.compare_digest(expected.hex(), digest_hex)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def safe_join(root: Path, relative: str, *, must_exist: bool = False) -> Path:
    """Resolve ``relative`` under ``root``; reject traversal and symlink escapes."""
    root = Path(root).resolve()
    candidate = (root / relative).resolve()
    if candidate != root and root not in candidate.parents:
        raise SecurityError(f"path {relative!r} escapes the project workspace")
    if must_exist and not candidate.exists():
        raise FileNotFoundError(relative)
    return candidate


# There is no shell involved, so metacharacters are inert. What matters is
# that arguments cannot point outside the workspace.
FORBIDDEN_ARG_PATTERNS = (
    re.compile(r"(^|/)\.\.(/|$)"),
    re.compile(r"^~"),
)


class CommandPolicy:
    """Allowlist programs, forbid shell syntax, keep paths inside the workspace."""

    def __init__(
        self,
        allowed: tuple[str, ...],
        denied: tuple[str, ...],
        *,
        max_args: int = 64,
        max_arg_length: int = 4096,
    ) -> None:
        self.allowed = frozenset(allowed)
        self.denied = frozenset(denied)
        self.max_args = max_args
        self.max_arg_length = max_arg_length

    def parse(self, command: str) -> list[str]:
        if not command or not command.strip():
            raise SecurityError("empty command")
        if len(command) > 8192:
            raise SecurityError("command is too long")
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            raise SecurityError(f"cannot parse command: {exc}") from None
        if not argv:
            raise SecurityError("empty command")
        program = os.path.basename(argv[0])
        if program in self.denied:
            raise SecurityError(f"program {program!r} is not allowed")
        if program not in self.allowed:
            raise SecurityError(
                f"program {program!r} is not in the allowlist ({', '.join(sorted(self.allowed))})"
            )
        if len(argv) > self.max_args:
            raise SecurityError("too many arguments")
        for arg in argv[1:]:
            if len(arg) > self.max_arg_length:
                raise SecurityError("argument is too long")
            for pattern in FORBIDDEN_ARG_PATTERNS:
                if pattern.search(arg):
                    raise SecurityError(f"argument {arg!r} is not allowed")
        return argv

    def validate_paths(self, workspace: Path, argv: list[str]) -> None:
        """Reject absolute arguments that resolve outside the project workspace."""
        root = workspace.resolve()
        allowed_absolutes = {"/dev/null", "/dev/stdout", "/dev/stderr"}
        for arg in argv[1:]:
            if not arg.startswith("/") or arg in allowed_absolutes:
                continue
            candidate = Path(arg).resolve()
            if candidate != root and root not in candidate.parents:
                raise SecurityError(f"path argument {arg!r} leaves the project workspace")

    def safe_env(self, workspace: Path) -> dict[str, str]:
        """Minimal environment: no API keys, no server secrets."""
        base = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workspace),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMPDIR": str(workspace / ".tmp"),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "NPM_CONFIG_UPDATE_NOTIFIER": "false",
        }
        (workspace / ".tmp").mkdir(parents=True, exist_ok=True)
        return base

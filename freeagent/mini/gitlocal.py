"""Local git operations used to inspect, commit and push agent work.

The token is handed to git through environment-based config
(``GIT_CONFIG_KEY_0``/``GIT_CONFIG_VALUE_0``) rather than the command line, so
it never shows up in ``ps`` output, and every captured string is scrubbed
before it reaches a log or a tool result.
"""

from __future__ import annotations

import base64
import subprocess
from pathlib import Path

from .safety import redact, scrubbed_env

DEFAULT_AUTHOR_NAME = "freeagent"
DEFAULT_AUTHOR_EMAIL = "freeagent@users.noreply.github.com"


class GitError(RuntimeError):
    """A git command failed."""


class LocalGit:
    def __init__(
        self,
        root: str | Path,
        token: str = "",
        *,
        author_name: str = DEFAULT_AUTHOR_NAME,
        author_email: str = DEFAULT_AUTHOR_EMAIL,
        timeout: float = 120.0,
        push_auth: bool = True,
    ):
        self.root = Path(root).resolve()
        self._token = token
        self.author_name = author_name
        self.author_email = author_email
        self.timeout = timeout
        self.push_auth = push_auth

    def scrub(self, text: object) -> str:
        out = redact(text)
        return out.replace(self._token, "***redacted***") if self._token else out

    def _run(self, args: list[str], *, check: bool = True, auth: bool = False) -> subprocess.CompletedProcess:
        env = scrubbed_env()
        env["GIT_TERMINAL_PROMPT"] = "0"
        if auth:
            if not self._token:
                raise GitError("GITHUB_TOKEN is not set, so git cannot authenticate to GitHub")
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode("ascii")
            env.update(
                {
                    "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
                }
            )
        command = [
            "git",
            "-c",
            f"user.name={self.author_name}",
            "-c",
            f"user.email={self.author_email}",
            *args,
        ]
        try:
            result = subprocess.run(
                command, cwd=self.root, capture_output=True, text=True, timeout=self.timeout, env=env
            )
        except subprocess.TimeoutExpired:
            raise GitError(f"git {args[0]} timed out after {self.timeout}s") from None
        if check and result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:500]
            raise GitError(self.scrub(f"git {args[0]} failed ({result.returncode}): {detail}"))
        return result

    # -- state ------------------------------------------------------------

    @property
    def is_repo(self) -> bool:
        return (self.root / ".git").exists()

    def init(self, branch: str = "main") -> str:
        if self.is_repo:
            return "already a git repository"
        self._run(["init", "-b", branch])
        return f"initialized repository on branch {branch}"

    def current_branch(self) -> str:
        # `branch --show-current` also works before the first commit exists.
        name = self._run(["branch", "--show-current"]).stdout.strip()
        return name or self._run(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()

    def has_commits(self) -> bool:
        return self._run(["rev-parse", "--verify", "HEAD"], check=False).returncode == 0

    def status(self) -> str:
        output = self._run(["status", "--porcelain=v1", "--branch"]).stdout.strip()
        return output or "(clean)"

    def diff(self, *, staged: bool = False, path: str | None = None) -> str:
        args = ["diff"]
        if staged:
            args.append("--cached")
        if path:
            args.extend(["--", path])
        output = self._run(args).stdout
        return output or "(no changes)"

    # -- changes ----------------------------------------------------------

    def add_all(self) -> str:
        self._run(["add", "-A"])
        return "staged all changes"

    def commit(self, message: str) -> str:
        if not message.strip():
            raise GitError("commit message is empty")
        result = self._run(["commit", "-m", message], check=False)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:300]
            if "nothing to commit" in detail or "no changes added" in detail:
                raise GitError("nothing to commit: the working tree is clean")
            raise GitError(self.scrub(f"git commit failed: {detail}"))
        sha = self._run(["rev-parse", "--short", "HEAD"]).stdout.strip()
        return f"committed {sha}: {message.splitlines()[0][:80]}"

    def create_branch(self, name: str, *, checkout: bool = True) -> str:
        if not name.strip():
            raise GitError("branch name is empty")
        if checkout:
            self._run(["checkout", "-b", name])
            return f"created and switched to branch {name}"
        self._run(["branch", name])
        return f"created branch {name}"

    # -- remote -----------------------------------------------------------

    def set_remote(self, repo: str, *, name: str = "origin") -> str:
        return self.set_remote_url(f"https://github.com/{repo}.git", name=name)

    def set_remote_url(self, url: str, *, name: str = "origin") -> str:
        existing = self._run(["remote"], check=False).stdout.split()
        if name in existing:
            self._run(["remote", "set-url", name, url])
            return f"remote {name} -> {url}"
        self._run(["remote", "add", name, url])
        return f"added remote {name} -> {url}"

    def push(
        self,
        *,
        remote: str = "origin",
        branch: str | None = None,
        force: bool = False,
        auth: bool | None = None,
    ) -> str:
        target = branch or self.current_branch()
        args = ["push", "-u", remote, target] if not force else ["push", "--force", "-u", remote, target]
        result = self._run(args, auth=self.push_auth if auth is None else auth, check=False)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:400]
            raise GitError(self.scrub(f"git push failed: {detail}"))
        summary = (result.stderr or result.stdout).strip().splitlines()
        return self.scrub(f"pushed {target} to {remote}: {summary[-1] if summary else 'ok'}")

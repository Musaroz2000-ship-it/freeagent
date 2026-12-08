"""Local git operations used to inspect, commit and push agent work.

Local commands (status, diff, add, commit, branch, remote) run inside the shared
namespace sandbox: ``.git/config`` and ``.gitattributes`` live in the workspace
and can name hooks, filters or fsmonitor commands, so running them in the server
process would be an escape hatch.

GitHub pushes never reach a git process: ``git_push`` and
``github_save_project`` upload the tree through the GitHub API, so the token
stays in the server process. ``push`` here only accepts local remotes, which
need no credentials. Every captured string is scrubbed before it reaches a log
or a tool result.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..isolation import IsolationBackend, run_argv
from ..safefs import SafePathError, SafeRoot
from .safety import redact

DEFAULT_AUTHOR_NAME = "freeagent"
DEFAULT_AUTHOR_EMAIL = "freeagent@users.noreply.github.com"

#: Config the workspace must not be able to override: these keys make git run
#: commands named by repository config.
GIT_HARDENING = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "core.pager=cat",
    "core.editor=true",
    "credential.helper=",
    "protocol.ext.allow=never",
    "core.sshCommand=ssh",
)


def _local_remote(url: str) -> bool:
    """A remote git can push to without credentials: a local path or file://."""
    if not url:
        return False
    if url.startswith("file://"):
        return True
    if "://" in url:
        return False
    return not re.match(r"^[^/]+:", url)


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
        isolation: IsolationBackend | None = None,
    ):
        self.root = Path(root).resolve()
        self._token = token
        self.author_name = author_name
        self.author_email = author_email
        self.timeout = timeout
        self.isolation = isolation

    def scrub(self, text: object) -> str:
        out = redact(text)
        return out.replace(self._token, "***redacted***") if self._token else out

    def _run(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
        command = [
            "git",
            *[part for key in GIT_HARDENING for part in ("-c", key)],
            "-c",
            f"user.name={self.author_name}",
            "-c",
            f"user.email={self.author_email}",
            *args,
        ]
        sandboxed = run_argv(
            command, self.root, isolation=self.isolation, network=False, timeout=self.timeout
        )
        if sandboxed.blocked:
            raise GitError(f"git {args[0]} not run: {sandboxed.blocked}")
        if sandboxed.timed_out:
            raise GitError(f"git {args[0]} timed out after {self.timeout}s")
        result = subprocess.CompletedProcess(
            command, sandboxed.exit_code, sandboxed.stdout, sandboxed.stderr
        )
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

    def remote_url(self, remote: str = "origin") -> str:
        result = self._run(["remote", "get-url", remote], check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def head_message(self) -> str:
        result = self._run(["log", "-1", "--format=%B"], check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def tree_entries(self) -> list[tuple[str, str]]:
        """Return ``(mode, path)`` for every tracked file."""
        raw = self._run(["ls-files", "-s", "-z"]).stdout
        entries: list[tuple[str, str]] = []
        for record in raw.split("\0"):
            if not record:
                continue
            meta, _, path = record.partition("\t")
            mode, _sha, _stage = meta.split()
            entries.append((mode, path))
        return entries

    def read_entry(self, path: str, mode: str | None = None) -> tuple[str, bytes]:
        """Read a tracked path through :class:`freeagent.safefs.SafeRoot`.

        Symlinks keep their git representation (mode ``120000`` and the link
        text); regular files are opened with ``O_NOFOLLOW`` relative to the
        root directory fd, so nothing outside the workspace is ever read.
        """
        try:
            with SafeRoot(self.root) as root:
                return root.read_entry(path, mode)
        except SafePathError as exc:
            raise GitError(f"refusing to read {path!r}: {exc}") from None

    def push(
        self,
        *,
        remote: str = "origin",
        branch: str | None = None,
        force: bool = False,
    ) -> str:
        url = self.remote_url(remote)
        if not _local_remote(url):
            raise GitError(
                "git push with credentials is disabled: GitHub remotes are pushed through the "
                "GitHub API by git_push/github_save_project. Only local remotes use git push."
            )
        target = branch or self.current_branch()
        args = ["push", "-u", remote, target] if not force else ["push", "--force", "-u", remote, target]
        result = self._run(args, check=False)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()[:400]
            raise GitError(self.scrub(f"git push failed: {detail}"))
        summary = (result.stderr or result.stdout).strip().splitlines()
        return self.scrub(f"pushed {target} to {remote}: {summary[-1] if summary else 'ok'}")

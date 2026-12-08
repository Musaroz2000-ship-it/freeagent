"""GitHub and git tools exposed to the mini agent.

Read tools work in every mode. Everything that changes state is gated by the
policy (read/write/push) and, for the riskiest actions, by an explicit
``confirm=true`` argument from the model.
"""

from __future__ import annotations

import os
from typing import Any

from .github import (
    GitHubClient,
    GitHubError,
    GitHubNotAllowed,
    GitHubNotFound,
    GitHubPolicy,
)
from .gitlocal import GitError, LocalGit

MAX_FILE_CHARS = 6000


class GitHubTools:
    """Groups remote (REST) and local (git) operations behind one dispatcher."""

    def __init__(self, client: GitHubClient, git: LocalGit, *, policy: GitHubPolicy | None = None):
        self.client = client
        self.git = git
        self.policy = policy or client.policy

    @classmethod
    def from_env(
        cls,
        workspace_root: str | os.PathLike,
        *,
        mode: str | None = None,
        isolation: Any = None,
    ) -> "GitHubTools | None":
        token = os.getenv("GITHUB_TOKEN", "")
        if not token:
            return None
        policy = GitHubPolicy((mode or os.getenv("FREEAGENT_GITHUB_MODE", "read")).strip().lower())
        return cls(
            GitHubClient(token=token, policy=policy),
            LocalGit(workspace_root, token=token, isolation=isolation),
            policy=policy,
        )

    @staticmethod
    def names() -> frozenset[str]:
        return frozenset(
            {
                "github_whoami",
                "github_list_repos",
                "github_repo_tree",
                "github_read_file",
                "github_list_branches",
                "github_write_file",
                "github_create_repo",
                "github_create_branch",
                "git_status",
                "git_diff",
                "git_commit",
                "git_create_branch",
                "git_push",
                "github_save_project",
            }
        )

    def handles(self, name: str) -> bool:
        return name in self.names()

    def _require_write(self, action: str) -> None:
        if not self.policy.can_write:
            raise GitHubNotAllowed(
                f"{action} changes state, but GitHub mode is '{self.policy.mode}'. "
                "Restart with --github-mode write to allow it."
            )

    def _require_push(self) -> None:
        if not self.policy.can_push:
            raise GitHubNotAllowed(
                f"pushing commits is disabled (GitHub mode is '{self.policy.mode}'). "
                "Restart with --github-mode push and pass confirm=true."
            )

    # -- schemas ----------------------------------------------------------

    def schemas(self) -> list[dict[str, Any]]:
        def tool(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None):
            return {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": required or [],
                    },
                },
            }

        repo = {"type": "string", "description": "Repository as owner/name"}
        return [
            tool("github_whoami", "Show which GitHub account the token belongs to.", {}),
            tool(
                "github_list_repos",
                "List repositories of the authenticated user.",
                {"limit": {"type": "integer", "default": 30}},
            ),
            tool(
                "github_repo_tree",
                "Show the file structure of a repository.",
                {
                    "repo": repo,
                    "ref": {"type": "string", "description": "Branch or commit (default: default branch)"},
                    "path": {"type": "string", "description": "Only entries under this path"},
                    "recursive": {"type": "boolean", "default": True},
                    "limit": {"type": "integer", "default": 300},
                },
                ["repo"],
            ),
            tool(
                "github_read_file",
                "Read a file from a GitHub repository.",
                {"repo": repo, "path": {"type": "string"}, "ref": {"type": "string"}},
                ["repo", "path"],
            ),
            tool("github_list_branches", "List branches of a repository.", {"repo": repo}, ["repo"]),
            tool(
                "github_write_file",
                "Create or overwrite a file in a repository via the Contents API.",
                {
                    "repo": repo,
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "message": {"type": "string", "description": "Commit message"},
                    "branch": {"type": "string"},
                    "overwrite": {"type": "boolean", "description": "Replace an existing file"},
                    "confirm": {"type": "boolean", "description": "Required when overwrite=true"},
                },
                ["repo", "path", "content", "message"],
            ),
            tool(
                "github_create_repo",
                "Create a new repository. Requires confirm=true.",
                {
                    "name": {"type": "string"},
                    "private": {"type": "boolean", "default": True},
                    "description": {"type": "string"},
                    "confirm": {"type": "boolean"},
                },
                ["name", "confirm"],
            ),
            tool(
                "github_create_branch",
                "Create a branch in a repository from another branch.",
                {"repo": repo, "branch": {"type": "string"}, "from_branch": {"type": "string"}},
                ["repo", "branch"],
            ),
            tool("git_status", "Show the local git status of the workspace.", {}),
            tool(
                "git_diff",
                "Show local changes (unstaged by default).",
                {"staged": {"type": "boolean"}, "path": {"type": "string"}},
            ),
            tool(
                "git_commit",
                "Stage all changes and commit them locally.",
                {"message": {"type": "string"}, "add_all": {"type": "boolean", "default": True}},
                ["message"],
            ),
            tool(
                "git_create_branch",
                "Create a local branch and switch to it.",
                {"name": {"type": "string"}, "checkout": {"type": "boolean", "default": True}},
                ["name"],
            ),
            tool(
                "git_push",
                "Push the current branch to GitHub. Requires --github-mode push and confirm=true.",
                {
                    "repo": repo,
                    "branch": {"type": "string"},
                    "force": {"type": "boolean", "default": False},
                    "confirm": {"type": "boolean"},
                },
                ["repo", "confirm"],
            ),
            tool(
                "github_save_project",
                "Save the workspace as a GitHub repository: init git, commit, upload via the "
                "GitHub API. Creates the repository if it does not exist. Requires confirm=true.",
                {
                    "repo": {"type": "string", "description": "owner/name or bare name for a new repo"},
                    "message": {"type": "string"},
                    "private": {"type": "boolean", "default": True},
                    "branch": {"type": "string"},
                    "confirm": {"type": "boolean"},
                },
                ["repo", "message", "confirm"],
            ),
        ]

    # -- dispatch ---------------------------------------------------------

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None or not self.handles(name):
            return f"ERROR: unknown GitHub tool {name!r}"
        try:
            return handler(**arguments)
        except TypeError as exc:
            return f"ERROR: bad arguments for {name}: {exc}"
        except (GitHubError, GitError) as exc:
            return f"ERROR: {self.client.scrub(exc)}"

    # -- read tools -------------------------------------------------------

    def _tool_github_whoami(self) -> str:
        info = self.client.whoami()
        return f"authenticated as {info['login']} (public repos: {info['public_repos']})"

    def _tool_github_list_repos(self, limit: int = 30) -> str:
        repos = self.client.list_repos(limit)
        if not repos:
            return "no repositories found"
        lines = [
            f"{r['full_name']:<40} {'private' if r['private'] else 'public':<7} default={r['default_branch']}"
            + (f"  {r['description'][:60]}" if r["description"] else "")
            for r in repos
        ]
        return "\n".join(lines)

    def _tool_github_repo_tree(
        self, repo: str, ref: str | None = None, path: str = "", recursive: bool = True, limit: int = 300
    ) -> str:
        entries = self.client.repo_tree(repo, ref=ref, recursive=recursive, limit=limit)
        path = "" if path.strip() in ("", ".", "/") else path.strip().strip("/")
        if path:
            prefix = path + "/"
            entries = [e for e in entries if e["path"] == path or e["path"].startswith(prefix)]
        if not entries:
            return f"no entries found in {repo}" + (f" under {path}" if path else "")
        lines = [f"{e['type']:<4} {e['path']}" + (f"  ({e['size']}B)" if e.get("size") else "") for e in entries]
        if len(entries) >= limit:
            lines.append(f"... [limit {limit} reached]")
        return "\n".join(lines)

    def _tool_github_read_file(self, repo: str, path: str, ref: str | None = None) -> str:
        data = self.client.read_file(repo, path, ref=ref)
        text = data["text"]
        if len(text) > MAX_FILE_CHARS:
            text = f"{text[:MAX_FILE_CHARS]}\n... [truncated; {len(data['text'])} chars total]"
        return f"{data['path']} (sha {str(data['sha'])[:8]}, {data['size']} bytes)\n---\n{text}"

    def _tool_github_list_branches(self, repo: str) -> str:
        branches = self.client.list_branches(repo)
        return "\n".join(branches) if branches else "(no branches)"

    # -- write tools ------------------------------------------------------

    def _tool_github_write_file(
        self,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: str | None = None,
        overwrite: bool = False,
        confirm: bool = False,
    ) -> str:
        self._require_write(f"writing {path}")
        if overwrite and not confirm:
            return "ERROR: overwriting an existing file needs confirm=true; nothing was changed"
        result = self.client.write_file(repo, path, content, message, branch=branch, overwrite=overwrite and confirm)
        action = "created" if result["created"] else "updated"
        return f"{action} {result['path']} in {repo} (commit {str(result['commit_sha'])[:8]})"

    def _tool_github_create_repo(
        self, name: str, private: bool = True, description: str = "", confirm: bool = False
    ) -> str:
        self._require_write(f"creating repository {name}")
        if not confirm:
            return "ERROR: creating a repository needs confirm=true; nothing was changed"
        info = self.client.create_repo(name, private=private, description=description)
        return f"created repository {info['full_name']} (private={info['private']}, default={info['default_branch']})"

    def _tool_github_create_branch(self, repo: str, branch: str, from_branch: str | None = None) -> str:
        self._require_write(f"creating branch {branch}")
        info = self.client.create_branch(repo, branch, from_branch=from_branch)
        return f"created branch {info['branch']} in {repo} from {info['from']} ({str(info['sha'])[:8]})"

    # -- local git tools --------------------------------------------------

    def _tool_git_status(self) -> str:
        if not self.git.is_repo:
            return "not a git repository yet; github_save_project initializes one"
        return self.git.status()

    def _tool_git_diff(self, staged: bool = False, path: str | None = None) -> str:
        if not self.git.is_repo:
            return "not a git repository yet"
        diff = self.git.diff(staged=staged, path=path)
        return diff[:MAX_FILE_CHARS] + ("\n... [truncated]" if len(diff) > MAX_FILE_CHARS else "")

    def _tool_git_commit(self, message: str, add_all: bool = True) -> str:
        self._require_write("committing")
        if not self.git.is_repo:
            raise GitError("not a git repository yet; call github_save_project first")
        if add_all:
            self.git.add_all()
        return self.git.commit(message)

    def _tool_git_create_branch(self, name: str, checkout: bool = True) -> str:
        self._require_write(f"creating branch {name}")
        if not self.git.is_repo:
            raise GitError("not a git repository yet")
        return self.git.create_branch(name, checkout=checkout)

    # -- push -------------------------------------------------------------

    def _tool_git_push(
        self, repo: str, branch: str | None = None, force: bool = False, confirm: bool = False
    ) -> str:
        self._require_push()
        if not confirm:
            return "ERROR: pushing to GitHub needs confirm=true; nothing was pushed"
        if not self.git.is_repo or not self.git.has_commits():
            raise GitError("nothing to push: commit your work first (github_save_project does it for you)")
        self.git.set_remote(repo)
        return self._api_push(repo, branch, self.git.head_message() or "push from Free-Ares", force=force)

    def _api_push(
        self, repo: str, branch: str | None, message: str, *, force: bool = False
    ) -> str:
        """Upload the tracked tree with the GitHub Git Data API.

        No git process ever sees the token, and nothing runs on the host.
        """
        target = branch or self.git.current_branch()
        entries = self.git.tree_entries()
        if not entries:
            raise GitError("nothing to push: the repository has no files")
        payload: list[tuple[str, str, bytes]] = []
        for mode, path in entries:
            if mode == "160000":
                continue
            git_mode, data = self.git.read_entry(path, mode)
            payload.append((git_mode, path, data))
        # Read every file before the first request: an unsafe path stops the push
        # before any blob leaves the machine.
        tree: list[dict[str, Any]] = []
        for git_mode, path, data in payload:
            sha = self.client.create_blob(repo, data)
            tree.append({"path": path, "mode": git_mode, "type": "blob", "sha": sha})
        tree_sha = self.client.create_tree(repo, tree)
        parent = self.client.ref_sha(repo, target)
        commit = self.client.create_commit(repo, message, tree_sha, [parent] if parent else [])
        if parent is None:
            self.client.create_ref(repo, target, commit)
        else:
            self.client.update_ref(repo, target, commit, force=force)
        return f"pushed {target} to {repo} via the GitHub API ({commit[:8]})"

    def _tool_github_save_project(
        self,
        repo: str,
        message: str,
        private: bool = True,
        branch: str | None = None,
        confirm: bool = False,
    ) -> str:
        self._require_write("saving a project to GitHub")
        self._require_push()
        if not confirm:
            return "ERROR: saving to GitHub needs confirm=true; nothing was pushed"

        full = repo
        if "/" not in repo:
            try:
                full = self.client.create_repo(repo, private=private, auto_init=False)["full_name"]
            except GitHubError as exc:
                return f"ERROR: could not create repository {repo}: {self.client.scrub(exc)}"
        else:
            try:
                self.client.get_repo(full)
            except GitHubNotFound:
                return f"ERROR: {full} does not exist; pass a bare name to create it"

        self.git.init()
        if branch and branch != self.git.current_branch():
            self.git.create_branch(branch)
        self.git.add_all()
        try:
            committed = self.git.commit(message)
        except GitError as exc:
            if "nothing to commit" not in str(exc):
                raise
            committed = "nothing to commit (pushing existing history)"
        self.git.set_remote(full)
        pushed = self._api_push(full, branch, message)
        return f"{committed}; {pushed}; repository: https://github.com/{full}"

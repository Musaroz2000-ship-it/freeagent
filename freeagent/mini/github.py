"""GitHub REST client for the mini engine (stdlib only).

Access is governed by a three-level policy so nothing remote changes by
accident: ``read`` (default) allows GET only, ``write`` adds repository/file/
branch creation, and ``push`` additionally allows pushing commits.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .safety import redact

API_ROOT = "https://api.github.com"
TOKEN_ENV = "GITHUB_TOKEN"
MODES = ("read", "write", "push")
WRITE_MODES = ("write", "push")


class GitHubError(RuntimeError):
    """Any GitHub API failure."""


class GitHubAuthError(GitHubError):
    """Token missing or rejected."""


class GitHubPermissionError(GitHubError):
    """Token lacks the scope for this operation."""


class GitHubNotFound(GitHubError):
    """Repository, path or ref does not exist."""


class GitHubNotAllowed(GitHubError):
    """Refused by policy or by a missing confirmation."""


@dataclass(frozen=True)
class GitHubPolicy:
    mode: str = "read"

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"unknown GitHub mode {self.mode!r}; choose from {', '.join(MODES)}")

    @property
    def can_write(self) -> bool:
        return self.mode in WRITE_MODES

    @property
    def can_push(self) -> bool:
        return self.mode == "push"

    @classmethod
    def from_env(cls) -> "GitHubPolicy":
        return cls(os.getenv("FREEAGENT_GITHUB_MODE", "read").strip().lower())


def _scrub(text: object, token: str = "") -> str:
    out = redact(text)
    return out.replace(token, "***redacted***") if token else out


class GitHubClient:
    """Minimal REST client: repositories, trees, contents, refs."""

    def __init__(
        self,
        token: str | None = None,
        *,
        policy: GitHubPolicy | None = None,
        api_root: str = API_ROOT,
        timeout: float = 30.0,
        transport: Callable[..., Any] | None = None,
    ):
        self._token = os.getenv(TOKEN_ENV, "") if token is None else token
        self.policy = policy or GitHubPolicy()
        self.api_root = api_root.rstrip("/")
        self.timeout = timeout
        self._transport = transport or self._http

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def scrub(self, text: object) -> str:
        return _scrub(text, self._token)

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        if not self._token:
            raise GitHubAuthError(
                "GITHUB_TOKEN is not set. Create a fine-grained token with 'Contents' and "
                "'Administration' write access, then export it."
            )
        return self._transport(method, path, body=body, params=params)

    def _http(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.api_root}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Content-Type": "application/json",
                "User-Agent": "freeagent-mini",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", errors="replace")
            raise self._translate(exc.code, text, method, path) from None
        except urllib.error.URLError as exc:
            raise GitHubError(f"network error: {self.scrub(exc.reason)}") from None
        except json.JSONDecodeError as exc:
            raise GitHubError(f"invalid JSON from GitHub: {exc}") from None

    def _translate(self, status: int, text: str, method: str, path: str) -> GitHubError:
        detail = self.scrub(text)[:300]
        if status == 401:
            return GitHubAuthError(f"GITHUB_TOKEN was rejected (401) on {method} {path}")
        if status == 403:
            if "rate limit" in text.lower():
                return GitHubError(f"GitHub rate limit reached on {method} {path}: {detail}")
            return GitHubPermissionError(f"token lacks permission for {method} {path}: {detail}")
        if status == 404:
            return GitHubNotFound(f"{path} not found (404)")
        if status == 422:
            return GitHubError(f"rejected by GitHub (422) on {method} {path}: {detail}")
        return GitHubError(f"{method} {path} failed ({status}): {detail}")

    # -- read -------------------------------------------------------------

    def whoami(self) -> dict[str, Any]:
        data = self.request("GET", "/user")
        return {"login": data.get("login"), "public_repos": data.get("public_repos"), "name": data.get("name")}

    def list_repos(self, limit: int = 30) -> list[dict[str, Any]]:
        data = self.request(
            "GET", "/user/repos", params={"per_page": max(1, min(limit, 100)), "sort": "updated"}
        )
        return [
            {
                "full_name": item.get("full_name"),
                "private": item.get("private"),
                "default_branch": item.get("default_branch"),
                "description": item.get("description") or "",
                "updated_at": item.get("updated_at"),
            }
            for item in data
        ]

    def get_repo(self, repo: str) -> dict[str, Any]:
        data = self.request("GET", f"/repos/{repo}")
        return {
            "full_name": data.get("full_name"),
            "private": data.get("private"),
            "default_branch": data.get("default_branch"),
            "description": data.get("description") or "",
        }

    def default_branch(self, repo: str) -> str:
        return self.get_repo(repo)["default_branch"] or "main"

    def list_branches(self, repo: str) -> list[str]:
        data = self.request("GET", f"/repos/{repo}/branches", params={"per_page": 100})
        return [item["name"] for item in data]

    def repo_tree(self, repo: str, *, ref: str | None = None, recursive: bool = True, limit: int = 300) -> list[dict]:
        target = ref or self.default_branch(repo)
        params = {"recursive": "1"} if recursive else None
        data = self.request("GET", f"/repos/{repo}/git/trees/{urllib.parse.quote(target)}", params=params)
        return [
            {"path": item["path"], "type": item["type"], "size": item.get("size")}
            for item in (data.get("tree") or [])[:limit]
        ]

    def read_file(self, repo: str, path: str, *, ref: str | None = None) -> dict[str, Any]:
        data = self.request(
            "GET", f"/repos/{repo}/contents/{urllib.parse.quote(path)}", params={"ref": ref} if ref else None
        )
        if isinstance(data, list) or data.get("type") != "file":
            raise GitHubError(f"{path} is not a file (use github_repo_tree to list directories)")
        content = data.get("content") or ""
        if data.get("encoding") == "base64" and content:
            text = base64.b64decode(content).decode("utf-8", errors="replace")
        else:
            blob = self.request("GET", f"/repos/{repo}/git/blobs/{data['sha']}")
            text = base64.b64decode(blob["content"]).decode("utf-8", errors="replace")
        return {"path": data.get("path"), "sha": data.get("sha"), "size": data.get("size"), "text": text}

    # -- write ------------------------------------------------------------

    def _require_write(self, action: str) -> None:
        if not self.policy.can_write:
            raise GitHubNotAllowed(
                f"{action} changes GitHub state, but the agent is in read-only GitHub mode. "
                "Restart with --github-mode write (or push) to allow it."
            )

    def write_file(
        self,
        repo: str,
        path: str,
        content: str,
        message: str,
        *,
        branch: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        self._require_write(f"writing {path}")
        sha = None
        try:
            sha = self.read_file(repo, path, ref=branch)["sha"]
        except GitHubNotFound:
            sha = None
        if sha and not overwrite:
            raise GitHubNotAllowed(
                f"{path} already exists. Repeat with confirm=true to overwrite it "
                "(the current content is replaced)."
            )
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }
        if branch:
            body["branch"] = branch
        if sha:
            body["sha"] = sha
        data = self.request("PUT", f"/repos/{repo}/contents/{urllib.parse.quote(path)}", body=body)
        commit = data.get("commit") or {}
        return {"path": data.get("content", {}).get("path", path), "commit_sha": commit.get("sha"), "created": sha is None}

    def create_repo(
        self, name: str, *, private: bool = True, description: str = "", auto_init: bool = True
    ) -> dict[str, Any]:
        self._require_write(f"creating repository {name}")
        data = self.request(
            "POST",
            "/user/repos",
            body={"name": name, "private": private, "description": description, "auto_init": auto_init},
        )
        return {"full_name": data.get("full_name"), "private": data.get("private"), "default_branch": data.get("default_branch")}

    # -- git data (push through the API, no local git process) -------------

    def ref_sha(self, repo: str, branch: str) -> str | None:
        try:
            data = self.request("GET", f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(branch)}")
        except GitHubNotFound:
            return None
        return (data.get("object") or {}).get("sha")

    def create_blob(self, repo: str, content: bytes) -> str:
        self._require_write(f"uploading a blob to {repo}")
        data = self.request(
            "POST",
            f"/repos/{repo}/git/blobs",
            body={"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"},
        )
        return data["sha"]

    def create_tree(self, repo: str, entries: list[dict[str, Any]]) -> str:
        self._require_write(f"writing a tree to {repo}")
        data = self.request("POST", f"/repos/{repo}/git/trees", body={"tree": entries})
        return data["sha"]

    def create_commit(self, repo: str, message: str, tree: str, parents: list[str]) -> str:
        self._require_write(f"creating a commit in {repo}")
        data = self.request(
            "POST",
            f"/repos/{repo}/git/commits",
            body={"message": message, "tree": tree, "parents": parents},
        )
        return data["sha"]

    def update_ref(self, repo: str, branch: str, sha: str, *, force: bool = False) -> None:
        self._require_write(f"updating {branch}")
        self.request(
            "PATCH",
            f"/repos/{repo}/git/refs/heads/{urllib.parse.quote(branch)}",
            body={"sha": sha, "force": force},
        )

    def create_ref(self, repo: str, branch: str, sha: str) -> None:
        self._require_write(f"creating {branch}")
        self.request("POST", f"/repos/{repo}/git/refs", body={"ref": f"refs/heads/{branch}", "sha": sha})

    def create_branch(self, repo: str, branch: str, *, from_branch: str | None = None) -> dict[str, Any]:
        self._require_write(f"creating branch {branch}")
        source = from_branch or self.default_branch(repo)
        ref = self.request("GET", f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(source)}")
        sha = ref["object"]["sha"]
        self.request("POST", f"/repos/{repo}/git/refs", body={"ref": f"refs/heads/{branch}", "sha": sha})
        return {"branch": branch, "from": source, "sha": sha}

"""GitHub integration. The token stays on the server and is never returned."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..mini.github import (
    GitHubAuthError,
    GitHubClient,
    GitHubError,
    GitHubNotFound,
    GitHubNotAllowed,
    GitHubPermissionError,
    GitHubPolicy,
)
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api/github", tags=["github"])


class CommitBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(default="", max_length=2_000_000)
    message: str = Field(min_length=1, max_length=500)
    branch: str | None = None
    overwrite: bool = False
    confirm: bool = False


class BranchBody(BaseModel):
    branch: str = Field(min_length=1, max_length=200)
    from_branch: str | None = None
    confirm: bool = False


class PushBody(BaseModel):
    branch: str | None = None
    confirm: bool = False


@dataclass
class GitHubService:
    token: str | None = None
    mode: str = "read"


def _client(svc: Services) -> GitHubClient:
    token = svc.github.token if svc.github else None
    client = GitHubClient(token=token, policy=GitHubPolicy(svc.github.mode)) if token else None
    if client is None:
        raise HTTPException(status_code=400, detail="GITHUB_TOKEN is not configured on the server")
    return client


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, GitHubAuthError):
        return HTTPException(status_code=401, detail="GitHub authentication failed")
    if isinstance(exc, GitHubNotAllowed):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, GitHubNotFound):
        return HTTPException(status_code=404, detail="not found on GitHub")
    if isinstance(exc, GitHubPermissionError):
        return HTTPException(status_code=403, detail="token lacks permission for this action")
    return HTTPException(status_code=502, detail=f"GitHub error: {type(exc).__name__}")


@router.get("/status")
def status(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    token = getattr(svc.github, "token", None) if svc.github else None
    if not token:
        return {"connected": False, "mode": getattr(svc.github, "mode", "read"), "user": None}
    try:
        info = GitHubClient(token=token, policy=GitHubPolicy("read")).whoami()
        return {"connected": True, "mode": svc.github.mode, "user": {"login": info.get("login")}}
    except GitHubError as exc:
        return {"connected": False, "mode": svc.github.mode, "user": None, "error": type(exc).__name__}


@router.get("/repos")
def repos(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    try:
        return {"repos": _client(svc).list_repos(100)}
    except GitHubError as exc:
        raise _translate(exc) from None


@router.get("/repos/{repo:path}/tree")
def tree(
    repo: str,
    path: str = "",
    recursive: bool = True,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    try:
        entries = _client(svc).repo_tree(repo, recursive=recursive, limit=500)
    except GitHubError as exc:
        raise _translate(exc) from None
    if path:
        prefix = path.rstrip("/") + "/"
        entries = [e for e in entries if str(e.get("path", "")).startswith(prefix)]
    return {"entries": entries}


@router.get("/repos/{repo:path}/file")
def file_content(
    repo: str, path: str, ref: str | None = None, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    try:
        return _client(svc).read_file(repo, path, ref=ref)
    except GitHubError as exc:
        raise _translate(exc) from None


@router.get("/repos/{repo:path}/branches")
def branches(repo: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    try:
        return {"branches": _client(svc).list_branches(repo)}
    except GitHubError as exc:
        raise _translate(exc) from None


@router.get("/repos/{repo:path}/commits")
def commits(repo: str, limit: int = 20, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    client = _client(svc)
    try:
        rows = client.request("GET", f"/repos/{repo}/commits", params={"per_page": min(limit, 100)})
    except GitHubError as exc:
        raise _translate(exc) from None
    return {
        "commits": [
            {
                "sha": row.get("sha", "")[:12],
                "message": (row.get("commit", {}).get("message") or "").splitlines()[0][:200],
                "author": row.get("commit", {}).get("author", {}).get("name"),
                "date": row.get("commit", {}).get("author", {}).get("date"),
            }
            for row in rows
        ]
    }


@router.get("/repos/{repo:path}/diff")
def diff(
    repo: str, base: str, head: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    client = _client(svc)
    try:
        payload = client.request("GET", f"/repos/{repo}/compare/{base}...{head}")
    except GitHubError as exc:
        raise _translate(exc) from None
    return {
        "status": payload.get("status"),
        "ahead_by": payload.get("ahead_by"),
        "behind_by": payload.get("behind_by"),
        "files": [
            {"filename": f.get("filename"), "status": f.get("status"), "patch": (f.get("patch") or "")[:5000]}
            for f in payload.get("files", [])
        ],
    }


@router.post("/repos/{repo:path}/commit")
def commit(
    repo: str, body: CommitBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="writing to GitHub needs confirm=true")
    try:
        result = _client(svc).write_file(
            repo, body.path, body.content, body.message, branch=body.branch, overwrite=body.overwrite
        )
    except GitHubError as exc:
        raise _translate(exc) from None
    return {"ok": True, "result": result}


@router.post("/repos/{repo:path}/branch")
def branch(
    repo: str, body: BranchBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="creating a branch needs confirm=true")
    try:
        return {"ok": True, "branch": _client(svc).create_branch(repo, body.branch, from_branch=body.from_branch)}
    except GitHubError as exc:
        raise _translate(exc) from None


@router.post("/repos/{repo:path}/push")
def push(repo: str, body: PushBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    """Remote push is intentionally not performed by the API: local git only.

    The platform keeps work local until a human reviews the diff, so this
    endpoint reports what would be pushed and refuses to do it automatically.
    """
    raise HTTPException(
        status_code=501,
        detail="automatic push is disabled by policy; review the diff and push from the terminal",
    )

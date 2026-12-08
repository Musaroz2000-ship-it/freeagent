"""File explorer API: safe listing, read, write, mkdir, rename, delete, upload/download."""

from __future__ import annotations

import functools
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..safefs import DIR, SYMLINK, SafePathError, SafeRoot
from .deps import Services, get_current_user, services
from .security import SecurityError, safe_join

router = APIRouter(prefix="/api/projects/{project_id}", tags=["files"])

HIDDEN = {".freeagent", ".git", "node_modules", "__pycache__", ".venv", "dist", "build", ".tmp"}
BINARY_SNIFF = 8192


class FileWrite(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(default="", max_length=4_000_000)


class PathBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class RenameBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    to: str = Field(min_length=1, max_length=1024)


class DeleteBody(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    confirm: bool = False


def _workspace(svc: Services, project_id: str, user: dict) -> Path:
    project = svc.project_for(project_id, user)
    return svc.projects.workspace_dir(project.id)


def _guard(fn):
    """Turn security errors into 400s instead of 500s (keeps the signature)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except SecurityError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="file not found") from None

    return wrapper


@router.get("/tree")
@_guard
def tree(project_id: str, depth: int = 3, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    root = _workspace(svc, project_id, user)
    limit = svc.config.max_files_listed
    counter = {"n": 0, "truncated": False}
    max_depth = max(1, min(depth, 6))

    def walk(fs: SafeRoot, relative: str, level: int) -> list[dict[str, Any]]:
        if level > max_depth:
            return []
        try:
            entries = fs.list_dir(relative)
        except (OSError, SafePathError):
            return []
        items: list[dict[str, Any]] = []
        for entry in entries:
            if entry.name in HIDDEN or entry.name.startswith("."):
                continue
            if counter["n"] >= limit:
                counter["truncated"] = True
                break
            counter["n"] += 1
            path = f"{relative}/{entry.name}" if relative else entry.name
            if entry.kind == DIR:
                items.append(
                    {"name": entry.name, "path": path, "type": "dir", "children": walk(fs, path, level + 1)}
                )
            elif entry.kind == SYMLINK:
                # A link is listed as itself; its target is never resolved or read.
                items.append({"name": entry.name, "path": path, "type": "symlink"})
            else:
                items.append({"name": entry.name, "path": path, "type": "file", "size": entry.size})
        return items

    with SafeRoot(root) as fs:
        return {"tree": walk(fs, "", 1), "truncated": counter["truncated"]}


@router.get("/file")
@_guard
def read_file(project_id: str, path: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    root = _workspace(svc, project_id, user)
    target = safe_join(root, path, must_exist=True)
    if not target.is_file():
        raise HTTPException(status_code=400, detail="path is not a file")
    if target.stat().st_size > svc.config.max_file_bytes:
        raise HTTPException(status_code=413, detail="file is too large to open in the editor")
    raw = target.read_bytes()
    binary = b"\x00" in raw[:BINARY_SNIFF]
    return {
        "path": target.relative_to(root).as_posix(),
        "content": "" if binary else raw.decode("utf-8", errors="replace"),
        "binary": binary,
        "size": len(raw),
    }


@router.put("/file")
@_guard
def write_file(
    project_id: str, body: FileWrite, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    root = _workspace(svc, project_id, user)
    if len(body.content.encode()) > svc.config.max_file_bytes:
        raise HTTPException(status_code=413, detail="content exceeds the file size limit")
    target = safe_join(root, body.path)
    if target.exists() and target.is_dir():
        raise HTTPException(status_code=400, detail="path is a directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body.content, encoding="utf-8")
    svc.projects.touch(project_id)
    return {"ok": True, "path": target.relative_to(root).as_posix(), "size": target.stat().st_size}


@router.post("/mkdir")
@_guard
def make_dir(
    project_id: str, body: PathBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    root = _workspace(svc, project_id, user)
    target = safe_join(root, body.path)
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": target.relative_to(root).as_posix()}


@router.post("/rename")
@_guard
def rename(
    project_id: str, body: RenameBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    root = _workspace(svc, project_id, user)
    source = safe_join(root, body.path, must_exist=True)
    destination = safe_join(root, body.to)
    if destination.exists():
        raise HTTPException(status_code=409, detail="destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)
    return {"ok": True, "path": destination.relative_to(root).as_posix()}


@router.post("/delete")
@_guard
def delete(
    project_id: str, body: DeleteBody, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="deleting a file needs confirm=true")
    root = _workspace(svc, project_id, user)
    target = safe_join(root, body.path, must_exist=True)
    if target == root:
        raise HTTPException(status_code=400, detail="refusing to delete the project root")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": body.path}


@router.post("/upload")
@_guard
async def upload(
    project_id: str,
    request: Request,
    path: str,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    root = _workspace(svc, project_id, user)
    payload = await request.body()
    if len(payload) > svc.config.max_upload_bytes:
        raise HTTPException(status_code=413, detail="upload exceeds the size limit")
    target = safe_join(root, path)
    if target.exists() and target.is_dir():
        raise HTTPException(status_code=400, detail="path is a directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    svc.projects.touch(project_id)
    return {"ok": True, "path": target.relative_to(root).as_posix(), "size": len(payload)}


@router.get("/download")
@_guard
def download(project_id: str, path: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    root = _workspace(svc, project_id, user)
    target = safe_join(root, path, must_exist=True)
    if not target.is_file():
        raise HTTPException(status_code=400, detail="path is not a file")
    return FileResponse(target, filename=target.name)


@router.get("/diff")
def diff(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    from ..mini.gitlocal import GitError, LocalGit

    root = _workspace(svc, project_id, user)
    git = LocalGit(root)
    if not git.is_repo:
        return {"is_repo": False, "status": "", "diff": ""}
    try:
        return {"is_repo": True, "status": git.status()[:20000], "diff": git.diff()[:200000]}
    except GitError as exc:
        return {"is_repo": True, "status": "", "diff": "", "error": str(exc)}

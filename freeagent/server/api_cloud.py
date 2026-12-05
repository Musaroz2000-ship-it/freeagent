"""Cloud computer endpoints (status, wake, pause, previews)."""

from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..cloud.errors import CloudBudgetError, CloudError
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api", tags=["cloud"])


class CloudExecBody(BaseModel):
    command: str = Field(min_length=1, max_length=8192)
    cwd: str | None = Field(default=None, max_length=1024)
    timeout_seconds: int = Field(default=120, ge=1, le=600)


def _translate(exc: Exception) -> HTTPException:
    if isinstance(exc, CloudBudgetError):
        return HTTPException(status_code=402, detail=str(exc))
    if isinstance(exc, CloudError):
        if exc.status in {401, 403}:
            return HTTPException(status_code=400, detail=str(exc))
        status = 402 if exc.status == 402 else 502
        return HTTPException(status_code=status, detail=str(exc))
    return HTTPException(status_code=502, detail=f"cloud error: {type(exc).__name__}: {exc}")


def _not_configured(svc: Services) -> str:
    backend = getattr(svc.cloud, "backend", None)
    if backend is None:
        return "cloud is not configured"
    return f"{backend.label} is not configured ({backend.api_key_env})"


@router.get("/cloud")
def cloud_account(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    if svc.cloud is None:
        return {"enabled": False}
    return svc.cloud.account()


@router.get("/projects/{project_id}/cloud")
def project_cloud(
    project_id: str,
    refresh_usage: bool = False,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    if svc.cloud is None:
        return {"enabled": False}
    return svc.cloud.status(project.id, workspace, refresh_usage=refresh_usage)


@router.post("/projects/{project_id}/cloud/ensure")
def ensure_cloud(
    project_id: str,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    if svc.cloud is None or not getattr(svc.cloud, "enabled", False):
        raise HTTPException(status_code=400, detail=_not_configured(svc))
    try:
        computer = svc.cloud.for_project(project.id, workspace)
        sandbox = computer.ensure_running()
    except CloudError as exc:
        raise _translate(exc) from None
    return {
        "ok": True,
        "sandbox_id": sandbox.get("id"),
        "state": sandbox.get("state"),
        "url_template": sandbox.get("url_template"),
        "status": computer.status(),
    }


@router.post("/projects/{project_id}/cloud/exec")
def exec_cloud(
    project_id: str,
    body: CloudExecBody,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    if svc.cloud is None or not getattr(svc.cloud, "enabled", False):
        raise HTTPException(status_code=400, detail=_not_configured(svc))
    try:
        computer = svc.cloud.for_project(project.id, workspace)
        result = computer.exec(body.command, cwd=body.cwd, timeout_seconds=body.timeout_seconds)
    except CloudError as exc:
        raise _translate(exc) from None
    return {
        "ok": result.ok,
        "command_id": result.command_id,
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "duration_ms": result.duration_ms,
        "truncated": result.truncated,
    }


@router.post("/projects/{project_id}/cloud/pause")
def pause_cloud(
    project_id: str,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    if svc.cloud is None:
        raise HTTPException(status_code=400, detail=_not_configured(svc))
    try:
        result = svc.cloud.pause(project.id, workspace)
    except CloudError as exc:
        raise _translate(exc) from None
    return result

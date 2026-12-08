"""Project management endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .deps import Services, get_current_user, services
from .jobs import RunManager
from .projects import ProjectError

router = APIRouter(prefix="/api/projects", tags=["projects"])
plan_router = APIRouter(prefix="/api", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    goal: str = Field(default="", max_length=8000)
    config: dict[str, Any] = Field(default_factory=dict)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    goal: str | None = Field(default=None, max_length=8000)
    config: dict[str, Any] | None = None


class ModelPin(BaseModel):
    model: str | None = Field(default=None, max_length=200)


class ConfirmDelete(BaseModel):
    confirm: bool = False


class PlanPreview(BaseModel):
    goal: str = Field(min_length=1, max_length=8000)
    research: bool = True
    security: bool = True


@router.get("")
def list_projects(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    projects = []
    for project in svc.projects.list(user["id"]):
        data = project.to_dict()
        latest = svc.runs.latest_run(project.id)
        data["latest_run"] = latest
        data["running"] = svc.runs.is_running(project.id)
        projects.append(data)
    return {"projects": projects}


@router.post("", status_code=201)
def create_project(
    body: ProjectCreate, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    try:
        project = svc.projects.create(user["id"], body.name, body.goal, body.config)
    except ProjectError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"project": project.to_dict()}


@router.get("/{project_id}")
def get_project(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    project = svc.project_for(project_id, user)
    data = project.to_dict()
    data["latest_run"] = svc.runs.latest_run(project.id)
    data["running"] = svc.runs.is_running(project.id)
    data["workspace"] = str(svc.projects.workspace_dir(project.id))
    return {"project": data}


@router.patch("/{project_id}")
def update_project(
    project_id: str,
    body: ProjectUpdate,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    if body.name is not None:
        try:
            project = svc.projects.rename(project.id, user["id"], body.name)
        except ProjectError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    if body.config is not None:
        import json

        svc.db.execute(
            "UPDATE projects SET config = ?, updated_at = ? WHERE id = ?",
            (json.dumps(body.config), svc.db.now(), project.id),
        )
    if body.goal is not None:
        svc.db.execute("UPDATE projects SET goal = ?, updated_at = ? WHERE id = ?", (body.goal, svc.db.now(), project.id))
    return {"project": svc.project_for(project_id, user).to_dict()}


def _write_pin(svc: Services, project, model: str | None) -> None:
    config = dict(project.config or {})
    if model:
        config["model_pin"] = model
    else:
        config.pop("model_pin", None)
    svc.db.execute(
        "UPDATE projects SET config = ?, updated_at = ? WHERE id = ?",
        (json.dumps(config), svc.db.now(), project.id),
    )


def _validate_model(model: str) -> None:
    from ..ai.providers import available_providers, provider_id_for
    from ..models import assert_free_model
    from ..platform.router import ROUTABLE_PROVIDERS

    try:
        assert_free_model(model)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"model is not free: {exc}") from None
    try:
        provider = provider_id_for(model)
    except Exception:
        raise HTTPException(status_code=400, detail=f"unknown model {model!r}") from None
    if provider not in ROUTABLE_PROVIDERS:
        raise HTTPException(
            status_code=400, detail=f"provider {provider!r} has no adapter yet; pick another model"
        )
    if provider not in available_providers():
        raise HTTPException(
            status_code=400,
            detail=f"provider {provider!r} is not configured right now; add its key first",
        )


@router.put("/{project_id}/model")
def pin_project_model(
    project_id: str,
    body: ModelPin,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    """Pin one free model for this project (``null`` clears the pin)."""
    project = svc.project_for(project_id, user)
    if body.model:
        _validate_model(body.model)
    _write_pin(svc, project, body.model or None)
    data = svc.project_for(project_id, user).to_dict()
    return {"project": data, "model_pin": (data.get("config") or {}).get("model_pin")}


@router.delete("/{project_id}/model")
def unpin_project_model(
    project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    project = svc.project_for(project_id, user)
    _write_pin(svc, project, None)
    data = svc.project_for(project_id, user).to_dict()
    return {"project": data, "model_pin": None}


@router.delete("/{project_id}")
def delete_project(
    project_id: str,
    body: ConfirmDelete,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="deleting a project needs confirm=true")
    project = svc.project_for(project_id, user)
    svc.runs.stop_all_for_project(project.id)
    svc.preview.stop(project.id)
    svc.projects.delete(project.id, user["id"])
    return {"ok": True, "deleted": project.id}


@plan_router.post("/plan")
def plan_anywhere(body: PlanPreview, user: dict = Depends(get_current_user)):
    """Plan preview that does not need an existing project and spends no requests."""
    try:
        plan = RunManager.preview_plan(body.goal, research=body.research, security=body.security)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"cannot plan: {exc}") from None
    return {"plan": plan}


@router.get("/{project_id}/messages")
def project_messages(
    project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    project = svc.project_for(project_id, user)
    rows = svc.db.fetchall(
        "SELECT id, role, body, created_at FROM messages WHERE project_id = ? ORDER BY id",
        (project.id,),
    )
    return {"messages": rows}


@router.post("/{project_id}/plan")
def preview_plan(
    project_id: str,
    body: PlanPreview,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    svc.project_for(project_id, user)
    try:
        plan = RunManager.preview_plan(body.goal, research=body.research, security=body.security)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"cannot plan: {exc}") from None
    return {"plan": plan}


@router.get("/{project_id}/stats")
def project_stats(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    files = [p for p in workspace.rglob("*") if p.is_file()]
    runs = svc.runs.list_runs(project.id, 200)
    return {
        "files": len([p for p in files if ".freeagent" not in p.parts]),
        "bytes": sum(p.stat().st_size for p in files if ".freeagent" not in p.parts),
        "runs": len(runs),
        "requests": sum(int(r.get("requests") or 0) for r in runs),
        "cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in runs), 6),
        "last_status": runs[0]["status"] if runs else None,
    }

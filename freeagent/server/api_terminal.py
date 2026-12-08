"""Terminal execution, and the live preview server with a reverse proxy."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from .deps import Services, get_current_user, services
from .sandbox import TerminalDisabled

router = APIRouter(prefix="/api/projects/{project_id}", tags=["terminal"])


class CommandBody(BaseModel):
    command: str = Field(min_length=1, max_length=8192)


class PreviewStart(BaseModel):
    command: str | None = Field(default=None, max_length=512)


def _require_terminal(svc: Services) -> None:
    """Refuse local execution when no namespace sandbox is available."""
    if not svc.terminal.enabled:
        raise HTTPException(status_code=503, detail=svc.terminal.disabled_reason)


@router.get("/terminal")
def terminal_status(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    svc.project_for(project_id, user)
    return {"terminal": svc.terminal.describe()}


@router.post("/terminal/execute")
def execute(
    project_id: str,
    body: CommandBody,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    _require_terminal(svc)
    workspace = svc.projects.workspace_dir(project.id)
    result = svc.terminal.run(project.id, workspace, body.command)
    if result.blocked:
        raise HTTPException(status_code=403, detail=result.blocked)
    return {"result": result.to_dict()}


@router.post("/terminal/stream")
def stream(
    project_id: str,
    body: CommandBody,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    _require_terminal(svc)
    workspace = svc.projects.workspace_dir(project.id)

    def generator() -> AsyncIterator[str]:
        for event in svc.terminal.stream(project.id, workspace, body.command):
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/terminal/stop")
def stop_terminal(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    svc.project_for(project_id, user)
    return {"ok": svc.terminal.stop(project_id)}


@router.get("/preview")
def preview_status(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    svc.project_for(project_id, user)
    return {"preview": svc.preview.status(project_id)}


@router.post("/preview/start")
def preview_start(
    project_id: str,
    body: PreviewStart,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    workspace = svc.projects.workspace_dir(project.id)
    try:
        info = svc.preview.start(project.id, workspace, body.command)
    except TerminalDisabled as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except Exception as exc:  # command blocked or server died on start
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"preview": info}


@router.post("/preview/stop")
def preview_stop(project_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    svc.project_for(project_id, user)
    return {"ok": svc.preview.stop(project_id)}


@router.api_route("/preview/{path:path}", methods=["GET", "POST"])
async def preview_proxy(
    project_id: str,
    path: str,
    request: Request,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    svc.project_for(project_id, user)
    target = svc.preview.target(project_id)
    if target is None:
        raise HTTPException(status_code=404, detail="preview server is not running")
    host, port = target
    url = f"http://{host}:{port}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() in {"accept", "content-type", "user-agent"}}
    body = await request.body() if request.method == "POST" else None
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            upstream = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"preview server error: {exc}") from None
    excluded = {"content-encoding", "transfer-encoding", "connection", "content-length"}
    response_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded}
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=response_headers,
        media_type=upstream.headers.get("content-type"),
    )

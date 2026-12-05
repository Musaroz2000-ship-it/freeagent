"""Run endpoints: start, stop, resume, retry, status and SSE streaming."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..platform.task import ResourceExhausted
from .deps import Services, get_current_user, services
from .jobs import STATUS_DONE, STATUS_FAILED, STATUS_INTERRUPTED, STATUS_STOPPED

router = APIRouter(prefix="/api", tags=["runs"])

TERMINAL = {STATUS_DONE, STATUS_FAILED, STATUS_STOPPED, STATUS_INTERRUPTED}


class RunStart(BaseModel):
    goal: str | None = Field(default=None, max_length=8000)
    resume: bool = False


class RunRetry(BaseModel):
    goal: str | None = Field(default=None, max_length=8000)


async def _start(svc: Services, project_id: str, goal: str, *, mode: str = "build", resume: bool = False) -> str:
    try:
        return await svc.runs.start(project_id, goal, mode=mode, resume=resume)
    except ResourceExhausted as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None


def _run_for(run_id: str, user: dict, svc: Services) -> dict[str, Any]:
    run = svc.runs.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    svc.project_for(run["project_id"], user)
    return run


@router.get("/projects/{project_id}/runs")
def list_runs(
    project_id: str,
    limit: int = 30,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    runs = svc.runs.list_runs(project.id, limit=max(1, min(limit, 100)))
    active = [job.run_id for job in svc.runs.active(project.id)]
    for run in runs:
        run["active"] = run["id"] in active
    return {"runs": runs}


def _sse(payload: dict[str, Any]) -> str:
    return f"id: {payload.get('seq', 0)}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.post("/projects/{project_id}/runs", status_code=202)
async def start_run(
    project_id: str,
    body: RunStart,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    goal = (body.goal or project.goal or "").strip()
    if not goal:
        raise HTTPException(status_code=400, detail="a goal is required to start a run")
    if svc.runs.is_running(project.id):
        raise HTTPException(status_code=409, detail="a run is already active for this project")
    run_id = await _start(svc, project.id, goal, resume=body.resume)
    return {"run_id": run_id, "status": "queued"}


@router.post("/projects/{project_id}/resume", status_code=202)
async def resume_run(
    project_id: str,
    body: RunRetry,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    goal = (body.goal or project.goal or "").strip()
    if not goal:
        raise HTTPException(status_code=400, detail="no goal to resume")
    if svc.runs.is_running(project.id):
        raise HTTPException(status_code=409, detail="a run is already active for this project")
    run_id = await _start(svc, project.id, goal, mode="resume", resume=True)
    return {"run_id": run_id, "status": "queued", "resume": True}


@router.post("/projects/{project_id}/retry", status_code=202)
async def retry_run(
    project_id: str,
    body: RunRetry,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    project = svc.project_for(project_id, user)
    goal = (body.goal or project.goal or "").strip()
    if not goal:
        raise HTTPException(status_code=400, detail="no goal to retry")
    if svc.runs.is_running(project.id):
        raise HTTPException(status_code=409, detail="a run is already active for this project")
    run_id = await _start(svc, project.id, goal, mode="retry", resume=True)
    return {"run_id": run_id, "status": "queued", "retry": True}


@router.get("/runs/{run_id}")
def get_run(run_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    return {"run": _run_for(run_id, user, svc)}


@router.get("/runs/{run_id}/report")
def get_report(run_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    run = _run_for(run_id, user, svc)
    return {"report": run.get("report"), "status": run["status"], "error": run.get("error")}


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    run = _run_for(run_id, user, svc)
    stopped = svc.runs.stop(run["id"])
    if not stopped:
        return {"ok": False, "detail": "run is not active", "status": run["status"]}
    return {"ok": True, "status": "stopping"}


@router.get("/runs/{run_id}/log")
def event_log(
    run_id: str,
    after: int = 0,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    """Recorded events as JSON (the /events route is the live SSE stream)."""
    _run_for(run_id, user, svc)
    return svc.runs.events(run_id, after=after)


@router.get("/runs/{run_id}/events")
async def stream_events(
    run_id: str,
    request: Request,
    after: int = 0,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    run = _run_for(run_id, user, svc)
    terminal = run["status"] in TERMINAL
    queue = None if terminal else svc.runs.subscribe(run_id)

    async def generator() -> AsyncIterator[str]:
        last = after
        for event in svc.runs.events(run_id, after=last):
            last = max(last, int(event.get("seq", 0)))
            yield _sse(event)
        if queue is None:
            yield _sse({"seq": last + 1, "kind": "run_status", "status": run["status"]})
            return
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    current = svc.runs.get_run(run_id)
                    if current and current["status"] in TERMINAL:
                        yield _sse({"seq": last + 1, "kind": "run_status", "status": current["status"]})
                        break
                    continue
                seq = int(event.get("seq", 0))
                if seq <= last:
                    continue
                last = seq
                yield _sse(event)
                if event.get("kind") == "run_status" and event.get("status") in TERMINAL:
                    break
        finally:
            svc.runs.unsubscribe(run_id, queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )

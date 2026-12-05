"""Free-model catalog and budget endpoints (server-side keys only)."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends

from ..platform.router import DEFAULT_MODEL, ModelCatalog
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api/models", tags=["models"])

ALLOWED_SOURCES = ("cache", "live", "bundled")


def _catalog(svc: Services, *, allow_fetch: bool = True) -> tuple[ModelCatalog, str]:
    cache = svc.config.data_dir / "cache" / "models.json"
    if cache.is_file():
        return ModelCatalog.load(cache, fetcher=lambda: []), "cache"
    if allow_fetch and svc.db.get_setting("allow_catalog_fetch", True):
        catalog = ModelCatalog.load(cache)
        return catalog, "live" if len(catalog) else "bundled"
    return ModelCatalog(), "bundled"


@router.get("")
def list_models(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    catalog, source = _catalog(svc)
    pinned = svc.db.get_setting("model_pin") or None
    models = [m.to_dict() for m in catalog.free()]
    if not models:
        models = [{"id": DEFAULT_MODEL, "context": 0, "tools": True}]
        source = "bundled"
    return {
        "models": models,
        "pinned": pinned,
        "default": DEFAULT_MODEL,
        "source": source,
        "policy": "free-only",
    }


@router.get("/budget")
def budget(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    midnight = time.time() - (time.time() % 86400)
    row = svc.db.fetchone(
        "SELECT COALESCE(SUM(requests),0) AS requests, COALESCE(SUM(cost_usd),0) AS cost "
        "FROM runs WHERE created_at >= ?",
        (midnight,),
    ) or {"requests": 0, "cost": 0.0}
    limits = {
        "max_requests_per_run": svc.config.max_requests_per_run,
        "max_seconds_per_run": svc.config.max_seconds_per_run,
        "max_steps_per_task": svc.config.max_steps_per_task,
        "max_global_runs": svc.config.max_global_runs,
        "max_concurrent_per_project": svc.config.max_runs_per_project,
    }
    return {
        "today": {"requests": int(row["requests"]), "cost_usd": round(float(row["cost"]), 6)},
        "limits": limits,
        "active_runs": len(svc.runs._jobs),
        "daily": svc.runs.quota.summary(),
        "note": "Free OpenRouter quota is enforced by the provider; runs also stop at the local budget.",
    }

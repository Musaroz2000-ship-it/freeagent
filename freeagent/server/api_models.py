"""Free-model catalog and budget endpoints (server-side keys only)."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from ..ai.catalog import UnifiedCatalog
from ..ai.providers import PROVIDERS, available_providers, provider_is_paid, provider_ready
from ..ai.selection import TASK_KINDS, effective_weights
from ..models import (
    PRIMARY_MODEL_ENV,
    PRIMARY_MODELS,
    PRIMARY_OPT_IN_ENV,
    primary_enabled,
    primary_model,
)
from ..platform.router import DEFAULT_MODEL, ROUTABLE_PROVIDERS, ModelCatalog, ModelRouter
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api/models", tags=["models"])

ALLOWED_SOURCES = ("cache", "live", "bundled")


def _unified(svc: Services, *, allow_fetch: bool = True) -> UnifiedCatalog:
    cache = svc.config.data_dir / "cache"
    allowed = allow_fetch and bool(svc.db.get_setting("allow_catalog_fetch", True))
    return UnifiedCatalog.load(cache, allow_fetch=allowed)


def _legacy(svc: Services) -> ModelCatalog:
    cache = svc.config.data_dir / "cache" / "models.json"
    if cache.is_file():
        return ModelCatalog.load(cache, fetcher=lambda: [])
    return ModelCatalog()


def _source_label(unified: UnifiedCatalog) -> str:
    states = [state["source"] for state in unified.sources().values()]
    if "live" in states:
        return "live"
    if "cache" in states or "stale-cache" in states:
        return "cache"
    return "bundled"


def _model_payload(model: Any, ready: set[str]) -> dict[str, Any]:
    provider = model.provider or "openrouter"
    return {
        "id": model.id,
        "context": model.context,
        "tools": model.tools,
        "provider": provider,
        "routable": provider in ROUTABLE_PROVIDERS,
        "ready": provider in ready,
    }


@router.get("")
def list_models(
    include_all: bool = Query(False, alias="all"),
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    try:
        unified = _unified(svc)
    except Exception:
        unified = UnifiedCatalog()
    ready = available_providers()
    pool = ModelCatalog.from_unified(
        unified, providers=None if include_all else ROUTABLE_PROVIDERS
    )
    models = [_model_payload(model, ready) for model in pool.free()]
    if not include_all:
        models = [model for model in models if model["ready"]]
    source = _source_label(unified)
    if not models:
        catalog = _legacy(svc)
        models = [_model_payload(model, ready) for model in catalog.free()]
        source = "cache" if len(catalog) else "bundled"
    if not models:
        models = [
            {
                "id": DEFAULT_MODEL,
                "context": 0,
                "tools": True,
                "provider": "openrouter",
                "routable": True,
                "ready": "openrouter" in ready,
            }
        ]
        source = "bundled"

    pinned = svc.db.get_setting("model_pin") or None
    return {
        "models": models,
        "pinned": pinned,
        "default": DEFAULT_MODEL,
        "source": source if source in ALLOWED_SOURCES else "bundled",
        "policy": "free-only",
        "routable_providers": list(ROUTABLE_PROVIDERS),
        "ready_providers": sorted(ready),
        "providers": unified.sources(),
    }


@router.get("/select")
def select_model(
    role: str = "chat",
    kind: str | None = None,
    hints: str = "",
    require_tools: bool = True,
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    """Explain which model the router would pick, and why. No model calls."""
    if kind is not None and kind not in TASK_KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {list(TASK_KINDS)}")
    catalog = ModelCatalog.load_platform(svc.config.data_dir / "cache")
    pin = svc.db.get_setting("model_pin") or None
    from ..models import primary_model

    router = ModelRouter(
        catalog,
        pin=pin,
        providers=ROUTABLE_PROVIDERS,
        availability=available_providers,
        health=getattr(svc.runs, "health", None),
        weights=svc.db.get_setting("ai_weights") or None,
        primary=primary_model(),
    )
    return router.explain(
        role,
        kind=kind,
        hints=tuple(h.strip() for h in hints.split(",") if h.strip()),
        require_tools=require_tools,
    )


@router.get("/providers")
def provider_health(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    """Per-provider quota, health and circuit state. Never includes secrets."""
    ready = available_providers()
    health = getattr(svc.runs, "health", None)
    snapshot = health.snapshot() if health is not None else {}
    for spec in PROVIDERS:
        snapshot.setdefault(spec.id, {"provider": spec.id, "label": spec.label, "seen": False})
    for provider, state in snapshot.items():
        state["ready"] = provider in ready
        state["routable"] = provider in ROUTABLE_PROVIDERS
        state["paid"] = provider_is_paid(provider)
    return {
        "providers": snapshot,
        "ready_providers": sorted(ready),
        "routable_providers": list(ROUTABLE_PROVIDERS),
        "policy": "free-only" if not primary_enabled() else "primary-then-free",
        "primary": primary_model(),
    }


@router.get("/primary")
def primary_status(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    """The user's own ChatGPT model: official API only, opt-in, never automatic.

    There is no official free API for a ChatGPT subscription, so this endpoint
    reports exactly what is missing instead of pretending a plan exists.
    """
    import os

    enabled = primary_enabled()
    chosen = primary_model()
    return {
        "official": True,
        "enabled": enabled,
        "ready": provider_ready("openai"),
        "model": chosen,
        "options": [
            {"id": model.id, "label": model.label, "note": model.note}
            for model in PRIMARY_MODELS
        ],
        "opt_in_env": PRIMARY_OPT_IN_ENV,
        "model_env": PRIMARY_MODEL_ENV,
        "key_env": "OPENAI_API_KEY",
        "key_present": bool(os.getenv("OPENAI_API_KEY")),
        "billed": True,
        "policy": "primary-then-free",
        "note": (
            "A ChatGPT Plus/Pro subscription does not include API access. The only "
            "official way to call these models from Free-Ares is an OpenAI API key, "
            "which is billed per token by OpenAI. Without the opt-in variable the "
            "key is ignored and Free-Ares stays on free models."
        ),
        "docs": "docs/ai-providers.md",
    }


@router.get("/stats")
def request_stats(
    hours: int = Query(24, ge=0, le=24 * 30),
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    """Attempt totals, latency and failover switches from the request journal."""
    since = None if hours == 0 else time.time() - hours * 3600
    journal = getattr(svc.runs, "journal", None)
    stats = journal.stats(since=since) if journal is not None else {}
    return {"hours": hours, "since": since, **stats}


@router.get("/history")
def selection_history(
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(get_current_user),
    svc: Services = Depends(services),
):
    """Recent model choices with the router's reason and the task outcome."""
    rows = svc.db.fetchall(
        "SELECT e.kind, e.payload, e.created_at, e.run_id, r.project_id, r.goal "
        "FROM events e JOIN runs r ON r.id = e.run_id "
        "WHERE e.kind IN ('task_started','task_finished') "
        "ORDER BY e.id DESC LIMIT ?",
        (limit * 6,),
    )
    started: list[dict[str, Any]] = []
    finished: dict[tuple[str, str], bool | None] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            continue
        task_id = str(payload.get("task_id") or "")
        if row["kind"] == "task_finished":
            finished[(row["run_id"], task_id)] = payload.get("ok")
            continue
        started.append(
            {
                "run_id": row["run_id"],
                "project_id": row["project_id"],
                "goal": row["goal"],
                "task_id": task_id,
                "title": payload.get("title"),
                "role": payload.get("role"),
                "kind": payload.get("task_kind"),
                "model": payload.get("model"),
                "reason": payload.get("reason"),
                "attempt": payload.get("attempt"),
                "at": row["created_at"],
            }
        )
        if len(started) >= limit:
            break
    for item in started:
        item["ok"] = finished.get((item["run_id"], item["task_id"]))
    return {"history": started, "limit": limit}


@router.post("/refresh")
def refresh_catalog(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    """Fetch provider listings now (metadata only, no model requests)."""
    if not bool(svc.db.get_setting("allow_catalog_fetch", True)):
        raise HTTPException(status_code=400, detail="catalog fetching is disabled in settings")
    cache = svc.config.data_dir / "cache"
    unified = UnifiedCatalog.load(cache, ttl=0, allow_fetch=True)
    pool = ModelCatalog.from_unified(unified, providers=ROUTABLE_PROVIDERS)
    return {
        "models": len(pool.free()),
        "source": _source_label(unified),
        "providers": unified.sources(),
    }


@router.get("/weights")
def weights(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    """Effective selection weights (defaults with the saved overrides applied)."""
    return {
        "defaults": effective_weights(),
        "overrides": svc.db.get_setting("ai_weights") or {},
        "kinds": list(TASK_KINDS),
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

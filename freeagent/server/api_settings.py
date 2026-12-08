"""Settings, agent catalogue with performance metrics, and usage aggregation."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..ai.health import DEFAULT_LIMITS
from ..ai.selection import TASK_KINDS, merge_weights, normalize_weights
from ..platform import builtin_registry
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api", tags=["settings"])

GITHUB_MODES = ("read", "write", "push")


class SettingsUpdate(BaseModel):
    model_pin: str | None = Field(default=None, max_length=200)
    critic: bool | None = None
    github_mode: str | None = None
    allow_catalog_fetch: bool | None = None
    theme: str | None = None
    ai_weights: dict[str, Any] | None = None
    provider_limits: dict[str, int] | None = None
    circuit: dict[str, float] | None = None


def _effective_weights(overrides: Any) -> dict[str, Any]:
    try:
        kinds, providers = normalize_weights(overrides or {})
    except (TypeError, ValueError):
        kinds, providers = {}, {}
    merged_kinds, merged_providers = merge_weights(kinds, providers)
    return {"kinds": merged_kinds, "providers": merged_providers}


def _current(svc: Services) -> dict[str, Any]:
    health = getattr(svc.runs, "health", None)
    overrides = svc.db.get_setting("ai_weights") or {}
    return {
        "model_pin": svc.db.get_setting("model_pin"),
        "ai_weights": overrides,
        "effective_weights": _effective_weights(overrides),
        "provider_limits": health.limits_config() if health is not None else {},
        "circuit": health.circuit_config() if health is not None else {},
        "task_kinds": list(TASK_KINDS),
        "critic": bool(svc.db.get_setting("critic", False)),
        "github_mode": getattr(svc.github, "mode", svc.config.github_mode),
        "allow_catalog_fetch": bool(svc.db.get_setting("allow_catalog_fetch", True)),
        "theme": svc.db.get_setting("theme", "dark"),
        "github_configured": bool(getattr(svc.github, "token", None)),
    }


@router.get("/settings")
def get_settings(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    data = _current(svc)
    data["limits"] = {
        "max_requests_per_run": svc.config.max_requests_per_run,
        "max_seconds_per_run": svc.config.max_seconds_per_run,
        "max_steps_per_task": svc.config.max_steps_per_task,
        "max_global_runs": svc.config.max_global_runs,
        "max_file_bytes": svc.config.max_file_bytes,
        "terminal_timeout": svc.config.terminal_timeout,
    }
    return {"settings": data}


@router.put("/settings")
def update_settings(
    body: SettingsUpdate, user: dict = Depends(get_current_user), svc: Services = Depends(services)
):
    if body.github_mode is not None:
        if body.github_mode not in GITHUB_MODES:
            raise HTTPException(status_code=400, detail=f"github_mode must be one of {GITHUB_MODES}")
        svc.db.set_setting("github_mode", body.github_mode)
        if svc.github is not None:
            svc.github.mode = body.github_mode
    if body.model_pin is not None:
        from ..models import assert_free_model

        if body.model_pin:
            try:
                assert_free_model(body.model_pin)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"model is not free: {exc}") from None
        svc.db.set_setting("model_pin", body.model_pin or None)
    if body.critic is not None:
        svc.db.set_setting("critic", bool(body.critic))
    if body.allow_catalog_fetch is not None:
        svc.db.set_setting("allow_catalog_fetch", bool(body.allow_catalog_fetch))
    if body.theme is not None:
        if body.theme not in ("dark", "light"):
            raise HTTPException(status_code=400, detail="theme must be dark or light")
        svc.db.set_setting("theme", body.theme)
    if body.ai_weights is not None:
        try:
            kinds, providers = normalize_weights(body.ai_weights)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"ai_weights: {exc}") from None
        svc.db.set_setting("ai_weights", {"kinds": kinds, "providers": providers})
    if body.provider_limits is not None:
        limits: dict[str, int] = {}
        for provider, value in body.provider_limits.items():
            if provider not in DEFAULT_LIMITS:
                raise HTTPException(status_code=400, detail=f"unknown provider {provider!r}")
            if float(value) != int(value):
                raise HTTPException(status_code=400, detail=f"{provider} limit must be a whole number")
            number = int(value)
            if number < 0 or number > 100_000:
                raise HTTPException(status_code=400, detail=f"{provider} limit must be between 0 and 100000")
            if provider == "openrouter" and number < 1:
                raise HTTPException(status_code=400, detail="OpenRouter needs at least 1 request per day")
            limits[provider] = number
        if svc.runs.health is not None:
            svc.runs.health.configure(limits=limits)
        svc.db.set_setting("provider_limits", limits)
        if "openrouter" in limits:
            svc.runs.quota.limit = limits["openrouter"]
    if body.circuit is not None:
        allowed = {"failure_threshold", "cooldown_s", "max_cooldown_s"}
        unknown = set(body.circuit) - allowed
        if unknown:
            raise HTTPException(status_code=400, detail=f"unknown circuit keys: {sorted(unknown)}")
        threshold = float(body.circuit.get("failure_threshold", 3))
        cooldown = float(body.circuit.get("cooldown_s", 60))
        max_cooldown = float(body.circuit.get("max_cooldown_s", 900))
        if not 1 <= threshold <= 20:
            raise HTTPException(status_code=400, detail="failure_threshold must be between 1 and 20")
        if not 5 <= cooldown <= 3600:
            raise HTTPException(status_code=400, detail="cooldown_s must be between 5 and 3600")
        if not cooldown <= max_cooldown <= 86400:
            raise HTTPException(
                status_code=400, detail="max_cooldown_s must be between cooldown_s and 86400"
            )
        config = {
            "failure_threshold": int(threshold),
            "cooldown_s": cooldown,
            "max_cooldown_s": max_cooldown,
        }
        if svc.runs.health is not None:
            svc.runs.health.configure(
                failure_threshold=config["failure_threshold"],
                cooldown_s=cooldown,
                max_cooldown_s=max_cooldown,
            )
        svc.db.set_setting("circuit", config)
    return {"settings": _current(svc)}


@router.get("/agents")
def agents(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    registry = builtin_registry()
    metrics: dict[str, dict[str, Any]] = {}
    rows = svc.db.fetchall(
        "SELECT e.payload FROM events e JOIN runs r ON r.id = e.run_id "
        "WHERE e.kind = 'task_finished' ORDER BY e.id DESC LIMIT 2000"
    )
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except json.JSONDecodeError:
            continue
        agent = payload.get("agent") or "unknown"
        item = metrics.setdefault(agent, {"tasks": 0, "ok": 0, "failed": 0, "steps": 0, "models": {}})
        item["tasks"] += 1
        if payload.get("ok"):
            item["ok"] += 1
        else:
            item["failed"] += 1
        item["steps"] += int(payload.get("steps") or 0)
        model = payload.get("model") or "unknown"
        item["models"][model] = item["models"].get(model, 0) + 1

    out = []
    for spec in registry.specs():
        m = metrics.get(spec.name, {"tasks": 0, "ok": 0, "failed": 0, "steps": 0, "models": {}})
        success = (m["ok"] / m["tasks"] * 100) if m["tasks"] else None
        out.append(
            {
                "name": spec.name,
                "title": spec.title,
                "tags": list(spec.tags),
                "tools": list(spec.tools),
                "model_hints": list(spec.model_hints),
                "max_steps": spec.max_steps,
                "outputs": spec.outputs,
                "permissions": {"can_write": spec.can_write, "tools": list(spec.tools)},
                "metrics": {
                    "tasks": m["tasks"],
                    "ok": m["ok"],
                    "failed": m["failed"],
                    "success_rate": round(success, 1) if success is not None else None,
                    "avg_steps": round(m["steps"] / m["tasks"], 1) if m["tasks"] else None,
                    "models": m["models"],
                },
            }
        )
    return {"agents": out}


@router.get("/usage")
def usage(user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    midnight = time.time() - (time.time() % 86400)
    row = svc.db.fetchone(
        "SELECT COUNT(*) AS runs, COALESCE(SUM(requests),0) AS requests, COALESCE(SUM(cost_usd),0) AS cost "
        "FROM runs WHERE created_at >= ?",
        (midnight,),
    ) or {"runs": 0, "requests": 0, "cost": 0}
    return {
        "today": {
            "runs": int(row["runs"]),
            "requests": int(row["requests"]),
            "cost_usd": round(float(row["cost"]), 6),
        },
        "active_runs": len(svc.runs._jobs),
        "max_global_runs": svc.config.max_global_runs,
    }

"""Task classification and transparent model scoring (stdlib only).

The router asks for a ranking instead of a hard-coded sort key, so the same
inputs (catalog, provider health, daily quota, hint) always produce the same
order and an explanation that can be shown to a user.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

CHAT = "chat"
CODING = "coding"
ANALYSIS = "analysis"
PLANNING = "planning"
REVIEW = "review"

TASK_KINDS: tuple[str, ...] = (CHAT, CODING, ANALYSIS, PLANNING, REVIEW)

ROLE_KINDS: dict[str, str] = {
    "lead": PLANNING,
    "backend": CODING,
    "frontend": CODING,
    "mobile": CODING,
    "game": CODING,
    "devops": CODING,
    "design": CHAT,
    "research": ANALYSIS,
    "security": ANALYSIS,
    "qa": REVIEW,
    "chat": CHAT,
}

# Checked in this order, so "review this code" beats the generic coding words.
KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (REVIEW, ("review", "critique", "ревью", "проверь код", "audit")),
    (PLANNING, ("plan", "roadmap", "план", "архитектур", "design doc")),
    (ANALYSIS, ("analys", "research", "исслед", "анализ", "benchmark", "compare")),
    (CODING, ("code", "bug", "fix", "refactor", "implement", "реализ", "напиши", "функци", "test")),
)

# How much context matters for a kind (multiplier on 0..30 context points).
KIND_WEIGHTS: dict[str, dict[str, float]] = {
    CHAT: {"context": 0.35, "latency": 1.4},
    CODING: {"context": 0.60, "latency": 1.0},
    ANALYSIS: {"context": 1.20, "latency": 0.6},
    PLANNING: {"context": 1.10, "latency": 0.7},
    REVIEW: {"context": 0.90, "latency": 0.8},
}

# Small, fixed provider preference per kind. Deliberately weaker than context
# so a much larger window still wins.
PROVIDER_AFFINITY: dict[str, dict[str, float]] = {
    CHAT: {"ollama": 6, "groq": 4, "cerebras": 4, "openrouter": 3, "google": 2, "mistral": 2},
    CODING: {"groq": 5, "cerebras": 5, "openrouter": 4, "google": 3, "mistral": 2, "ollama": 1},
    ANALYSIS: {"google": 5, "openrouter": 4, "mistral": 3, "groq": 2, "cerebras": 2, "ollama": 1},
    PLANNING: {"google": 5, "openrouter": 4, "mistral": 3, "groq": 2, "cerebras": 2, "ollama": 1},
    REVIEW: {"openrouter": 4, "google": 4, "groq": 3, "cerebras": 3, "mistral": 2, "ollama": 1},
}


def classify_task(
    role: str = "",
    *,
    goal: str = "",
    title: str = "",
    hints: Iterable[str] = (),
) -> str:
    """Map a role (or free-form goal text) to one of ``TASK_KINDS``."""
    known = ROLE_KINDS.get((role or "").strip().lower())
    if known:
        return known
    text = " ".join([goal or "", title or "", " ".join(hints)]).lower()
    for kind, words in KEYWORDS:
        if any(word in text for word in words):
            return kind
    return CHAT


def context_points(context: int) -> float:
    """0..30 points, logarithmic: 1M tokens is worth ~18, 8k ~5.7."""
    if context <= 0:
        return 0.0
    return min(30.0, 6.0 * math.log10(1.0 + context / 1000.0))


def _hint_points(model_id: str, hints: tuple[str, ...]) -> tuple[float, str | None]:
    lowered = model_id.lower()
    for index, hint in enumerate(hints):
        if hint and hint.lower() in lowered:
            return 100.0 - 10.0 * index, hint
    return 0.0, None


def merge_weights(
    weights: Mapping[str, Mapping[str, float]] | None = None,
    affinity: Mapping[str, Mapping[str, float]] | None = None,
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Defaults with the operator's overrides applied (unknown keys ignored)."""
    merged_kinds = {kind: dict(values) for kind, values in KIND_WEIGHTS.items()}
    for kind, values in (weights or {}).items():
        if kind in merged_kinds:
            for key, value in values.items():
                if key in ("context", "latency"):
                    merged_kinds[kind][key] = float(value)
    merged_providers = {kind: dict(values) for kind, values in PROVIDER_AFFINITY.items()}
    for kind, values in (affinity or {}).items():
        if kind in merged_providers:
            for provider, value in values.items():
                merged_providers[kind][provider] = float(value)
    return merged_kinds, merged_providers


def effective_weights() -> dict[str, dict[str, dict[str, float]]]:
    kinds, providers = merge_weights()
    return {"kinds": kinds, "providers": providers}


def normalize_weights(
    payload: Any,
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Validate an ``ai_weights`` payload; raise ``ValueError`` when unusable."""
    if payload is None:
        return {}, {}
    if not isinstance(payload, dict):
        raise ValueError("ai_weights must be an object")
    unknown = set(payload) - {"kinds", "providers"}
    if unknown:
        raise ValueError(f"ai_weights has unknown sections: {sorted(unknown)}")
    kinds_out: dict[str, dict[str, float]] = {}
    for kind, values in (payload.get("kinds") or {}).items():
        if kind not in TASK_KINDS:
            raise ValueError(f"unknown task kind {kind!r}")
        if not isinstance(values, dict):
            raise ValueError(f"weights for {kind!r} must be an object")
        clean: dict[str, float] = {}
        for key, value in values.items():
            if key not in ("context", "latency"):
                raise ValueError(f"unknown weight {key!r} for {kind!r}")
            number = float(value)
            if not 0 <= number <= 3:
                raise ValueError(f"{kind}.{key} must be between 0 and 3")
            clean[key] = number
        kinds_out[kind] = clean
    providers_out: dict[str, dict[str, float]] = {}
    for kind, values in (payload.get("providers") or {}).items():
        if kind not in TASK_KINDS:
            raise ValueError(f"unknown task kind {kind!r}")
        if not isinstance(values, dict):
            raise ValueError(f"provider weights for {kind!r} must be an object")
        clean = {}
        for provider, value in values.items():
            number = float(value)
            if not -10 <= number <= 10:
                raise ValueError(f"{kind}.{provider} must be between -10 and 10")
            clean[provider] = number
        providers_out[kind] = clean
    return kinds_out, providers_out


def _fmt_context(context: int) -> str:
    if context >= 1_000_000:
        return f"{context / 1_000_000:.1f}M"
    if context >= 1_000:
        return f"{context / 1_000:.0f}k"
    return str(context)


@dataclass(frozen=True)
class ModelScore:
    model: Any
    score: float
    components: dict[str, float] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model.id,
            "provider": getattr(self.model, "provider", None),
            "context": getattr(self.model, "context", 0),
            "tools": bool(getattr(self.model, "tools", False)),
            "score": round(self.score, 2),
            "components": {key: round(value, 2) for key, value in self.components.items()},
            "reasons": list(self.reasons),
        }


def score_model(
    model: Any,
    *,
    kind: str,
    hints: tuple[str, ...] = (),
    health: Any = None,
    failures: Mapping[str, int] | None = None,
    successes: Mapping[str, int] | None = None,
    weights: Mapping[str, Mapping[str, float]] | None = None,
    affinity: Mapping[str, Mapping[str, float]] | None = None,
) -> ModelScore:
    weights = (weights or KIND_WEIGHTS).get(kind, KIND_WEIGHTS[CHAT])
    provider = getattr(model, "provider", None)
    components: dict[str, float] = {}
    reasons: list[str] = []

    base = 10.0
    context = int(getattr(model, "context", 0) or 0)
    ctx = context_points(context) * weights["context"]
    components["context"] = ctx
    if context:
        reasons.append(f"context {_fmt_context(context)}")

    hint, matched = _hint_points(model.id, hints)
    components["hint"] = hint
    if matched:
        reasons.append(f"matches hint {matched!r}")

    provider_bonus = float((affinity or PROVIDER_AFFINITY).get(kind, {}).get(provider or "", 0.0))
    components["provider"] = provider_bonus
    if provider_bonus:
        reasons.append(f"{provider} suits {kind} tasks")

    success_count = int((successes or {}).get(model.id, 0))
    history = 1.5 * min(4, success_count)
    components["history"] = history
    if success_count:
        reasons.append(f"{success_count} earlier success(es)")

    failure_count = int((failures or {}).get(model.id, 0))
    failure_penalty = -8.0 * failure_count
    components["failures"] = failure_penalty
    if failure_count:
        reasons.append(f"{failure_count} earlier failure(s)")

    latency_penalty = 0.0
    error_penalty = 0.0
    quota_penalty = 0.0
    if health is not None and provider:
        metrics = health.metrics(provider)
        latency = metrics.get("latency_ms")
        if latency:
            latency_penalty = -min(8.0, float(latency) / 500.0) * weights["latency"]
            reasons.append(f"avg latency {float(latency):.0f} ms")
        consecutive = int(metrics.get("consecutive_failures") or 0)
        if consecutive:
            error_penalty = -min(6.0, 2.0 * consecutive)
            reasons.append(f"{consecutive} consecutive provider failure(s)")
        remaining, limit = metrics.get("remaining"), metrics.get("daily_limit") or 0
        if remaining is not None and limit:
            quota_penalty = -6.0 * (1.0 - remaining / limit)
            reasons.append(f"{remaining}/{limit} requests left today")

    components["latency"] = latency_penalty
    components["errors"] = error_penalty
    components["quota"] = quota_penalty

    total = base + sum(components.values())
    return ModelScore(model=model, score=total, components=components, reasons=tuple(reasons))


def rank_models(
    models: Iterable[Any],
    *,
    kind: str,
    hints: Iterable[str] = (),
    health: Any = None,
    failures: Mapping[str, int] | None = None,
    successes: Mapping[str, int] | None = None,
    weights: Mapping[str, Mapping[str, float]] | None = None,
    affinity: Mapping[str, Mapping[str, float]] | None = None,
) -> list[ModelScore]:
    """Rank candidate models for ``kind``; highest score first, id as tie-break."""
    hint_tuple = tuple(hints)
    scored = [
        score_model(
            model,
            kind=kind,
            hints=hint_tuple,
            health=health,
            failures=failures,
            successes=successes,
            weights=weights,
            affinity=affinity,
        )
        for model in models
    ]
    return sorted(scored, key=lambda item: (-item.score, item.model.id))

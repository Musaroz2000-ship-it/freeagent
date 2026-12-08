"""Free-model catalog and per-task model routing."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from ..ai.selection import classify_task, normalize_weights, rank_models
from ..models import assert_free_model, is_free_model, refresh_openrouter_free

DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"

# Providers with a working adapter. Availability (keys, local daemon) is checked
# separately by ModelRouter so a provider is only chosen when it can answer.
ROUTABLE_PROVIDERS: tuple[str, ...] = (
    "openai",
    "openrouter",
    "google",
    "groq",
    "cerebras",
    "mistral",
    "ollama",
)


@dataclass(frozen=True)
class ModelInfo:
    id: str
    context: int = 0
    tools: bool = True
    provider: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "context": self.context,
            "tools": self.tools,
            "provider": self.provider,
        }


class ModelCatalog:
    """A cacheable list of free OpenRouter models."""

    def __init__(self, models: Iterable[ModelInfo] = ()) -> None:
        self._models: dict[str, ModelInfo] = {m.id: m for m in models}

    @classmethod
    def load(
        cls,
        cache_path: str | Path | None = None,
        *,
        ttl: float = 24 * 3600,
        fetcher: Callable[[], list[dict[str, Any]]] | None = None,
        now: Callable[[], float] = time.time,
    ) -> "ModelCatalog":
        path = Path(cache_path) if cache_path else None
        if path and path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                if now() - float(payload.get("fetched_at", 0)) < ttl:
                    return cls(ModelInfo(**item) for item in payload.get("models", []))
            except (json.JSONDecodeError, OSError, TypeError, ValueError):
                pass

        fetch = fetcher or refresh_openrouter_free
        try:
            raw = fetch()
        except Exception:
            raw = []
        catalog = cls(
            ModelInfo(id=item["id"], context=int(item.get("context") or 0), tools=bool(item.get("tools", True)))
            for item in raw
        )
        if path and catalog._models:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps(
                        {"fetched_at": now(), "models": [m.to_dict() for m in catalog.models()]},
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except OSError:
                pass
        return catalog

    @classmethod
    def from_unified(
        cls,
        unified: Any,
        *,
        providers: Iterable[str] | None = None,
        require_tools: bool = True,
    ) -> "ModelCatalog":
        """Build the routing pool from a :class:`freeagent.ai.UnifiedCatalog`."""
        from ..ai.providers import remote_model_id

        models: list[ModelInfo] = []
        for entry in unified.free(require_tools=require_tools):
            if providers is not None and entry.provider not in providers:
                continue
            model_id = entry.id
            if entry.provider == "openrouter":
                # The platform speaks OpenRouter's native ids; the allowlist
                # entry openrouter/openrouter/free becomes openrouter/free.
                native = remote_model_id(entry.id)
                if is_free_model(native):
                    model_id = native
            models.append(ModelInfo(model_id, entry.context, entry.tools, provider=entry.provider))
        return cls(models)

    @classmethod
    def load_platform(
        cls,
        cache_dir: str | Path | None = None,
        *,
        providers: Iterable[str] | None = ROUTABLE_PROVIDERS,
        allow_fetch: bool = True,
        ttl: float = 24 * 3600,
    ) -> "ModelCatalog":
        """Unified provider catalogs, with the legacy cache as a safety net."""
        try:
            from ..ai.catalog import UnifiedCatalog

            unified = UnifiedCatalog.load(cache_dir, ttl=ttl, allow_fetch=allow_fetch)
            catalog = cls.from_unified(unified, providers=providers)
            if len(catalog):
                return catalog
        except Exception:
            pass
        legacy = Path(cache_dir) / "models.json" if cache_dir else None
        fetcher = None if allow_fetch else (lambda: [])
        return cls.load(legacy, ttl=ttl, fetcher=fetcher)

    def add(self, model: ModelInfo) -> None:
        self._models[model.id] = model

    def models(self) -> list[ModelInfo]:
        return sorted(self._models.values(), key=lambda m: m.id)

    def free(self, *, require_tools: bool = True) -> list[ModelInfo]:
        out = []
        for model in self.models():
            if not is_free_model(model.id):
                continue
            if require_tools and not model.tools:
                continue
            out.append(model)
        return out

    def get(self, model_id: str) -> ModelInfo | None:
        return self._models.get(model_id)

    def __len__(self) -> int:
        return len(self._models)


class ModelRouter:
    """Picks the best free model for a task, with an explainable ranking."""

    def __init__(
        self,
        catalog: ModelCatalog,
        *,
        default: str = DEFAULT_MODEL,
        fallbacks: Iterable[str] = (),
        pin: str | None = None,
        providers: Iterable[str] | None = None,
        availability: Callable[[], set[str]] | None = None,
        health: Any = None,
        weights: Mapping[str, Any] | None = None,
        primary: str | None = None,
    ) -> None:
        self.catalog = catalog
        self.primary = primary
        self.providers = tuple(providers) if providers is not None else None
        self.availability = availability
        self.health = health
        self.default = default
        self.pin = pin
        self.fallbacks = tuple(fallbacks)
        self._failures: dict[str, int] = {}
        self._successes: dict[str, int] = {}
        self._chosen: dict[str, int] = {}
        self.last_decision: dict[str, Any] | None = None
        self.weights: dict[str, dict[str, float]] | None = None
        self.affinity: dict[str, dict[str, float]] | None = None
        if weights:
            try:
                self.weights, self.affinity = normalize_weights(weights)
            except (TypeError, ValueError):
                self.weights, self.affinity = None, None

    # -- filtering ------------------------------------------------------

    def _reject_reason(
        self,
        model: ModelInfo,
        *,
        exclude: set[str],
        require_tools: bool,
        avoid_provider: str | None,
        ready: set[str] | None,
    ) -> str | None:
        if not is_free_model(model.id):
            return "not a free model"
        if require_tools and not model.tools:
            return "no tool calling"
        if model.id in exclude:
            return "already tried in this chain"
        provider = model.provider
        if provider is None:
            return None
        if avoid_provider is not None and provider == avoid_provider:
            return f"avoiding failed provider {provider!r}"
        if self.providers is not None and provider not in self.providers:
            return f"provider {provider!r} has no adapter"
        if ready is not None and provider not in ready:
            return f"provider {provider!r} is not configured"
        if self.health is not None and not self.health.allows(provider):
            return f"provider {provider!r} is {self.health.reason(provider) or 'unavailable'}"
        return None

    def _audit(
        self,
        *,
        exclude: set[str],
        require_tools: bool,
        avoid_provider: str | None,
        floor: bool,
    ) -> tuple[list[ModelInfo], list[dict[str, Any]], bool, set[str] | None]:
        ready = self.availability() if self.availability is not None else None
        accepted: list[ModelInfo] = []
        rejected: list[dict[str, Any]] = []
        for model in self.catalog.models():
            reason = self._reject_reason(
                model,
                exclude=exclude,
                require_tools=require_tools,
                avoid_provider=avoid_provider,
                ready=ready,
            )
            if reason:
                rejected.append(
                    {"model": model.id, "provider": model.provider, "rejected": reason}
                )
            else:
                accepted.append(model)
        fallback = False
        if not accepted and floor:
            accepted = [
                ModelInfo(id=name, tools=True)
                for name in (self.default, *self.fallbacks)
                if name not in exclude
            ]
            fallback = bool(accepted)
        return accepted, rejected, fallback, ready

    # -- selection ------------------------------------------------------

    def _decide(
        self,
        role: str,
        *,
        kind: str | None = None,
        hints: Iterable[str] = (),
        exclude: Iterable[str] = (),
        require_tools: bool = True,
        avoid_provider: str | None = None,
        floor: bool = True,
    ) -> dict[str, Any]:
        hint_tuple = tuple(hints)
        task_kind = kind or classify_task(role, hints=hint_tuple)
        if self.primary and not self.pin:
            blocked = self._primary_blocked(
                exclude=set(exclude), avoid_provider=avoid_provider
            )
            if blocked is None:
                return {
                    "role": role,
                    "kind": task_kind,
                    "chosen": self.primary,
                    "primary": True,
                    "pinned": False,
                    "fallback": False,
                    "pin": None,
                    "policy": "primary-then-free",
                    "weights_override": bool(self.weights),
                    "providers": list(self.providers) if self.providers is not None else None,
                    "ready_providers": sorted(self.availability()) if self.availability else None,
                    "candidates": [],
                    "rejected": [],
                    "summary": f"primary model {self.primary!r} (official OpenAI API, billed)",
                }
        accepted, rejected, fallback, ready = self._audit(
            exclude=set(exclude),
            require_tools=require_tools,
            avoid_provider=avoid_provider,
            floor=floor,
        )
        ranked = rank_models(
            accepted,
            kind=task_kind,
            hints=hint_tuple,
            health=self.health,
            failures=self._failures,
            successes=self._successes,
            weights=self.weights,
            affinity=self.affinity,
        )
        chosen = ranked[0].model.id if ranked else None
        return {
            "role": role,
            "kind": task_kind,
            "chosen": chosen,
            "pinned": bool(self.pin),
            "fallback": fallback,
            "pin": self.pin,
            "policy": "free-only",
            "weights_override": bool(self.weights),
            "providers": list(self.providers) if self.providers is not None else None,
            "ready_providers": sorted(ready) if ready is not None else None,
            "candidates": [item.to_dict() for item in ranked],
            "rejected": rejected,
            "summary": self._summary(ranked, task_kind, fallback),
        }

    def _primary_blocked(
        self, *, exclude: set[str], avoid_provider: str | None
    ) -> str | None:
        """Why the primary model cannot be used now, or None when it can."""
        if self.primary is None:
            return "no primary model configured"
        if self.primary in exclude:
            return "already tried in this chain"
        if avoid_provider == "openai":
            return "avoiding the failed primary provider"
        try:
            assert_free_model(self.primary)
        except Exception:
            return "primary model is not enabled"
        if self.providers is not None and "openai" not in self.providers:
            return "no OpenAI adapter"
        if self.availability is not None and "openai" not in self.availability():
            return "OpenAI is not configured right now"
        if self.health is not None and not self.health.allows("openai"):
            return f"provider 'openai' is {self.health.reason('openai') or 'unavailable'}"
        return None

    def _summary(self, ranked: list[Any], kind: str, fallback: bool) -> str:
        if not ranked:
            return "no candidate passed the free/availability/tools filters"
        best = ranked[0]
        parts = f"{best.model.id} scores {best.score:.1f} for {kind}"
        if best.reasons:
            parts += " (" + ", ".join(best.reasons) + ")"
        if fallback:
            parts += "; no catalog candidate passed the filters, using the built-in default"
        if len(ranked) > 1:
            runner = ranked[1]
            parts += f"; runner-up {runner.model.id} scores {runner.score:.1f}"
            if runner.reasons:
                parts += " (" + ", ".join(runner.reasons) + ")"
        return parts

    def choose(
        self,
        role: str,
        *,
        hints: Iterable[str] = (),
        exclude: Iterable[str] = (),
        require_tools: bool = True,
        avoid_provider: str | None = None,
        floor: bool = True,
        kind: str | None = None,
    ) -> str:
        if self.pin:
            assert_free_model(self.pin)
            self._check_pin(self.pin)
            self._chosen[self.pin] = self._chosen.get(self.pin, 0) + 1
            decision = self._decide(
                role, kind=kind, hints=hints, exclude=exclude, require_tools=require_tools
            )
            decision["chosen"] = self.pin
            decision["pinned"] = True
            decision["summary"] = f"model {self.pin!r} is pinned by the user"
            self.last_decision = decision
            return self.pin

        decision = self._decide(
            role,
            kind=kind,
            hints=hints,
            exclude=exclude,
            require_tools=require_tools,
            avoid_provider=avoid_provider,
            floor=floor,
        )
        chosen = decision["chosen"]
        if not chosen:
            raise LookupError(f"no free model available for role {role!r}")
        assert_free_model(chosen)
        self._chosen[chosen] = self._chosen.get(chosen, 0) + 1
        self.last_decision = decision
        return chosen

    def explain(
        self,
        role: str,
        *,
        kind: str | None = None,
        hints: Iterable[str] = (),
        exclude: Iterable[str] = (),
        require_tools: bool = True,
    ) -> dict[str, Any]:
        """The ranking that ``choose`` would use, without recording a choice."""
        decision = self._decide(
            role,
            kind=kind,
            hints=hints,
            exclude=exclude,
            require_tools=require_tools,
        )
        if self.pin:
            decision["chosen"] = self.pin
            decision["pinned"] = True
            decision["summary"] = f"model {self.pin!r} is pinned by the user"
        return decision

    def next_alternative(
        self,
        role: str,
        *,
        failed_model: str,
        tried: Iterable[str] = (),
        hints: Iterable[str] = (),
        require_tools: bool = True,
    ) -> str | None:
        """Another free model from a *different* provider, or None.

        ``tried`` and the failed model are never returned again, so one recovery
        chain cannot loop on the same model.
        """
        from ..ai.providers import provider_id_for

        try:
            failed_provider: str | None = provider_id_for(failed_model)
        except Exception:
            failed_provider = None
        exclude = set(tried) | {failed_model}
        try:
            return self.choose(
                role,
                hints=hints,
                exclude=exclude,
                require_tools=require_tools,
                avoid_provider=failed_provider,
                floor=False,
            )
        except LookupError:
            return None

    def _check_pin(self, model_id: str) -> None:
        if self.providers is None:
            return
        provider = None
        info = self.catalog.get(model_id)
        if info is not None:
            provider = info.provider
        if provider is None:
            from ..ai.providers import provider_id_for

            try:
                provider = provider_id_for(model_id)
            except Exception:
                return
        if provider not in self.providers:
            raise LookupError(
                f"model {model_id!r} belongs to provider {provider!r}, which cannot run yet; "
                f"pick a model from {sorted(self.providers)} or clear the pin"
            )
        if self.availability is not None and provider not in self.availability():
            raise LookupError(
                f"model {model_id!r} needs provider {provider!r}, which is not configured right now; "
                f"set its key (or start Ollama) and retry, or clear the pin"
            )

    def record_failure(self, model_id: str) -> None:
        self._failures[model_id] = self._failures.get(model_id, 0) + 1

    def record_success(self, model_id: str) -> None:
        self._successes[model_id] = self._successes.get(model_id, 0) + 1

    def stats(self) -> dict[str, Any]:
        return {
            "chosen": dict(self._chosen),
            "failures": dict(self._failures),
            "successes": dict(self._successes),
            "catalog_size": len(self.catalog),
            "providers": list(self.providers) if self.providers is not None else None,
            "last_decision": self.last_decision,
        }

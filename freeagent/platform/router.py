"""Free-model catalog and per-task model routing."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from ..models import assert_free_model, refresh_openrouter_free

DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"


@dataclass(frozen=True)
class ModelInfo:
    id: str
    context: int = 0
    tools: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "context": self.context, "tools": self.tools}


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

    def add(self, model: ModelInfo) -> None:
        self._models[model.id] = model

    def models(self) -> list[ModelInfo]:
        return sorted(self._models.values(), key=lambda m: m.id)

    def free(self, *, require_tools: bool = True) -> list[ModelInfo]:
        out = []
        for model in self.models():
            try:
                assert_free_model(model.id)
            except Exception:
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
    """Picks a free model for a role, honouring hints and observed failures."""

    def __init__(
        self,
        catalog: ModelCatalog,
        *,
        default: str = DEFAULT_MODEL,
        fallbacks: Iterable[str] = (),
        pin: str | None = None,
    ) -> None:
        self.catalog = catalog
        self.default = default
        self.pin = pin
        self.fallbacks = tuple(fallbacks)
        self._failures: dict[str, int] = {}
        self._successes: dict[str, int] = {}
        self._chosen: dict[str, int] = {}

    def _available(self, *, exclude: set[str], require_tools: bool) -> list[ModelInfo]:
        candidates = [m for m in self.catalog.free(require_tools=require_tools) if m.id not in exclude]
        if not candidates:
            candidates = [
                ModelInfo(id=m, tools=True)
                for m in (self.default, *self.fallbacks)
                if m not in exclude
            ]
        return candidates

    def choose(
        self,
        role: str,
        *,
        hints: Iterable[str] = (),
        exclude: Iterable[str] = (),
        require_tools: bool = True,
    ) -> str:
        if self.pin:
            assert_free_model(self.pin)
            self._chosen[self.pin] = self._chosen.get(self.pin, 0) + 1
            return self.pin

        exclude_set = set(exclude)
        candidates = self._available(exclude=exclude_set, require_tools=require_tools)
        if not candidates:
            raise LookupError(f"no free model available for role {role!r}")

        hint_list = [h.lower() for h in hints]

        def rank(model: ModelInfo) -> tuple[int, int, int, str]:
            lowered = model.id.lower()
            hint_rank = next((i for i, h in enumerate(hint_list) if h in lowered), len(hint_list))
            failures = self._failures.get(model.id, 0)
            return (failures, hint_rank, -model.context, model.id)

        chosen = sorted(candidates, key=rank)[0].id
        assert_free_model(chosen)
        self._chosen[chosen] = self._chosen.get(chosen, 0) + 1
        return chosen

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
        }

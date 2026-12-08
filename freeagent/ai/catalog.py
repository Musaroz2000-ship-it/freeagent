"""One catalog of free models across every provider.

The catalog merges the static allowlist from :mod:`freeagent.models` with live
provider listings where one exists (OpenRouter, local Ollama) and keeps the
rest on a static list. Each provider caches its own file, so a provider going
down never empties the pool: the last good listing is reused.

Nothing here chooses a model or switches providers; that stays in
``platform.router``.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from ..models import FREE_MODELS, is_free_model, refresh_openrouter_free
from .providers import PROVIDERS, provider_id_for

CACHE_TTL = 24 * 3600
# Paid providers (the opt-in primary) are never part of the free catalog.
PROVIDER_ORDER: tuple[str, ...] = tuple(spec.id for spec in PROVIDERS if not spec.paid)

SOURCE_LIVE = "live"
SOURCE_CACHE = "cache"
SOURCE_STALE = "stale-cache"
SOURCE_STATIC = "static"


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    provider: str
    context: int = 0
    tools: bool = True
    source: str = SOURCE_STATIC

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "context": self.context, "tools": self.tools}


@dataclass
class ProviderState:
    """Where a provider's models came from and whether the fetch failed."""

    provider: str
    source: str
    fetched_at: float | None = None
    error: str | None = None
    models: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "source": self.source,
            "fetched_at": self.fetched_at,
            "error": self.error,
            "models": self.models,
        }


def static_entries() -> list[CatalogEntry]:
    """The curated allowlist, one entry per provider."""
    entries: list[CatalogEntry] = []
    for model in FREE_MODELS:
        try:
            provider = provider_id_for(model.id)
        except Exception:
            continue
        entries.append(CatalogEntry(model.id, provider, 0, True, SOURCE_STATIC))
    return entries


def fetch_openrouter() -> list[dict[str, Any]]:
    """Live free models from the OpenRouter catalog API."""
    return [
        {
            "id": item["id"],
            "context": item.get("context") or 0,
            "tools": bool(item.get("tools", True)),
        }
        for item in refresh_openrouter_free()
    ]


def fetch_ollama(host: str | None = None, *, timeout: float = 1.5) -> list[dict[str, Any]]:
    """Models installed on the local Ollama daemon (no key, no cost)."""
    base = (host or os.getenv("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")
    with urllib.request.urlopen(f"{base}/api/tags", timeout=timeout) as response:
        data = json.load(response)
    out: list[dict[str, Any]] = []
    for item in data.get("models") or []:
        name = item.get("name") or item.get("model")
        if not name:
            continue
        details = item.get("details") or {}
        out.append(
            {
                "id": name if name.startswith("ollama/") else f"ollama/{name}",
                "context": int(details.get("context_length") or 0),
                "tools": True,
            }
        )
    return out


# Only these providers expose a live listing we can trust to be free.
DEFAULT_FETCHERS: dict[str, Callable[[], list[dict[str, Any]]]] = {
    "openrouter": fetch_openrouter,
    "ollama": fetch_ollama,
}


def _cache_path(cache_dir: Path, provider: str) -> Path:
    return cache_dir / f"models-{provider}.json"


def _read_cache(cache_dir: Path | None, provider: str) -> dict[str, Any] | None:
    if cache_dir is None:
        return None
    try:
        data = json.loads(_cache_path(cache_dir, provider).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_cache(
    cache_dir: Path | None, provider: str, entries: Iterable[CatalogEntry], fetched_at: float
) -> None:
    if cache_dir is None:
        return
    path = _cache_path(cache_dir, provider)
    payload = {
        "provider": provider,
        "fetched_at": fetched_at,
        "models": [entry.to_dict() for entry in entries],
    }
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _make_entry(provider: str, item: Any, source: str) -> CatalogEntry | None:
    if not isinstance(item, dict):
        return None
    model_id = str(item.get("id") or "").strip()
    if not model_id or not is_free_model(model_id):
        return None
    try:
        if provider_id_for(model_id) != provider:
            return None
    except Exception:
        return None
    try:
        context = max(0, int(item.get("context") or 0))
    except (TypeError, ValueError):
        context = 0
    return CatalogEntry(model_id, provider, context, bool(item.get("tools", True)), source)


def _entries_from(provider: str, raw: Iterable[Any], source: str) -> list[CatalogEntry]:
    entries = []
    for item in raw:
        entry = _make_entry(provider, item, source)
        if entry is not None:
            entries.append(entry)
    return entries


class UnifiedCatalog:
    """All free models, one entry per id, with per-provider provenance."""

    def __init__(
        self,
        entries: Iterable[CatalogEntry] = (),
        *,
        states: dict[str, ProviderState] | None = None,
    ) -> None:
        self._entries: dict[str, CatalogEntry] = {}
        for entry in entries:
            self._entries[entry.id] = entry
        self._states = dict(states or {})

    @classmethod
    def load(
        cls,
        cache_dir: str | Path | None = None,
        *,
        ttl: float = CACHE_TTL,
        fetchers: dict[str, Callable[[], list[dict[str, Any]]]] | None = None,
        now: Callable[[], float] = time.time,
        allow_fetch: bool = True,
    ) -> "UnifiedCatalog":
        path = Path(cache_dir) if cache_dir else None
        fetch_map = dict(DEFAULT_FETCHERS if fetchers is None else fetchers)
        static = static_entries()
        states: dict[str, ProviderState] = {}
        collected: list[CatalogEntry] = []

        for provider in PROVIDER_ORDER:
            stamp = now()
            cached = _read_cache(path, provider)
            cached_raw = (cached.get("models") or []) if cached is not None else []
            fetched_at: float | None = None
            if cached is not None:
                try:
                    fetched_at = float(cached.get("fetched_at"))
                except (TypeError, ValueError):
                    fetched_at = None
            fresh = fetched_at is not None and stamp - fetched_at < ttl

            if fresh:
                cached_entries = _entries_from(provider, cached_raw, SOURCE_CACHE)
                collected.extend(cached_entries)
                states[provider] = ProviderState(
                    provider, SOURCE_CACHE, fetched_at, None, len(cached_entries)
                )
                continue

            fetcher = fetch_map.get(provider)
            if fetcher is not None and allow_fetch:
                try:
                    raw = fetcher()
                except Exception as exc:  # a provider being down must not break the pool
                    raw = None
                    error = f"{type(exc).__name__}: {exc}"
                else:
                    error = None
                if raw is not None:
                    entries = _entries_from(provider, raw, SOURCE_LIVE)
                    _write_cache(path, provider, entries, stamp)
                    collected.extend(entries)
                    states[provider] = ProviderState(
                        provider, SOURCE_LIVE, stamp, None, len(entries)
                    )
                    continue
                if cached_raw:
                    stale_entries = _entries_from(provider, cached_raw, SOURCE_STALE)
                    collected.extend(stale_entries)
                    states[provider] = ProviderState(
                        provider, SOURCE_STALE, fetched_at, error, len(stale_entries)
                    )
                    continue
                states[provider] = ProviderState(provider, SOURCE_STATIC, None, error, 0)
                continue

            if cached_raw:
                cached_entries = _entries_from(provider, cached_raw, SOURCE_CACHE)
                collected.extend(cached_entries)
                states[provider] = ProviderState(
                    provider, SOURCE_CACHE, fetched_at, None, len(cached_entries)
                )
            else:
                states[provider] = ProviderState(provider, SOURCE_STATIC, None, None, 0)

        merged: dict[str, CatalogEntry] = {entry.id: entry for entry in static}
        for entry in collected:
            merged[entry.id] = entry
        return cls(merged.values(), states=states)

    # -- reads ------------------------------------------------------------

    def models(self) -> list[CatalogEntry]:
        return sorted(self._entries.values(), key=lambda e: (e.provider, -e.context, e.id))

    def free(
        self, *, require_tools: bool = True, provider: str | None = None
    ) -> list[CatalogEntry]:
        out = []
        for entry in self.models():
            if provider is not None and entry.provider != provider:
                continue
            if not is_free_model(entry.id):
                continue
            if require_tools and not entry.tools:
                continue
            out.append(entry)
        return out

    def get(self, model_id: str) -> CatalogEntry | None:
        return self._entries.get(model_id)

    def providers(self) -> list[str]:
        return [provider for provider in PROVIDER_ORDER if provider in self._states]

    def sources(self) -> dict[str, dict[str, Any]]:
        return {provider: state.to_dict() for provider, state in self._states.items()}

    def add(self, entry: CatalogEntry) -> None:
        self._entries[entry.id] = entry

    def to_model_catalog(self, *, require_tools: bool = True) -> Any:
        """Bridge to the platform catalog without importing it at module load."""
        from ..platform.router import ModelCatalog, ModelInfo

        return ModelCatalog(
            ModelInfo(id=entry.id, context=entry.context, tools=entry.tools)
            for entry in self.free(require_tools=require_tools)
        )

    def __len__(self) -> int:
        return len(self._entries)

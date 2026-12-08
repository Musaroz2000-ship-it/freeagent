"""Unified catalog: merge, filter, cache per provider, survive an outage."""

from __future__ import annotations

import json

import pytest

from freeagent.ai import (
    CACHE_TTL,
    CatalogEntry,
    UnifiedCatalog,
    fetch_ollama,
    static_entries,
)
from freeagent.models import FREE_MODELS
from freeagent.platform.router import ModelCatalog, ModelRouter

OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"


def live(ids, *, context: int = 1000, tools: bool = True):
    return [{"id": model_id, "context": context, "tools": tools} for model_id in ids]


def boom() -> list[dict]:
    raise RuntimeError("provider is down")


def counting(payload: list[dict]):
    calls: list[int] = []

    def fetcher() -> list[dict]:
        calls.append(1)
        return payload

    return fetcher, calls


def load(cache_dir=None, *, fetchers=None, now=None, allow_fetch=True, ttl=CACHE_TTL):
    kwargs = {"fetchers": fetchers or {}, "allow_fetch": allow_fetch, "ttl": ttl}
    if now is not None:
        kwargs["now"] = now
    return UnifiedCatalog.load(cache_dir, **kwargs)


# --- merging ---------------------------------------------------------------

def test_merges_static_allowlist_with_live_providers(tmp_path):
    fetchers = {
        "openrouter": lambda: live([OPENROUTER_MODEL], context=131072),
        "ollama": lambda: live(["ollama/qwen2.5:7b"], context=32768),
    }
    catalog = load(tmp_path, fetchers=fetchers)

    ids = {entry.id for entry in catalog.models()}
    for model in FREE_MODELS:
        assert model.id in ids
    assert OPENROUTER_MODEL in ids
    assert "ollama/qwen2.5:7b" in ids

    assert catalog.get(OPENROUTER_MODEL).provider == "openrouter"
    assert catalog.get(OPENROUTER_MODEL).source == "live"
    assert catalog.get(OPENROUTER_MODEL).context == 131072
    assert catalog.get("gemini/gemini-2.5-flash").source == "static"
    assert catalog.get("ollama/qwen2.5:7b").provider == "ollama"


def test_live_metadata_overrides_the_static_entry(tmp_path):
    fetchers = {"openrouter": lambda: live(["openrouter/openrouter/free"], context=200000)}
    catalog = load(tmp_path, fetchers=fetchers)
    entry = catalog.get("openrouter/openrouter/free")
    assert entry.source == "live"
    assert entry.context == 200000


def test_sources_report_live_cache_and_static(tmp_path):
    fetchers = {"openrouter": lambda: live([OPENROUTER_MODEL])}
    catalog = load(tmp_path, fetchers=fetchers)
    sources = catalog.sources()
    assert sources["openrouter"]["source"] == "live"
    assert sources["openrouter"]["models"] == 1
    for provider in ("google", "groq", "cerebras", "mistral", "ollama"):
        assert sources[provider]["source"] == "static"
    assert set(catalog.providers()) == {
        "openrouter", "google", "groq", "cerebras", "mistral", "ollama"
    }


def test_static_entries_cover_every_provider():
    providers = {entry.provider for entry in static_entries()}
    assert providers == {"openrouter", "google", "groq", "cerebras", "mistral", "ollama"}


# --- filtering -------------------------------------------------------------

def test_paid_and_foreign_models_are_dropped(tmp_path):
    fetchers = {
        "openrouter": lambda: live(
            [
                "openai/gpt-4o",                 # paid
                "gemini/gemini-2.5-flash",       # belongs to google
                OPENROUTER_MODEL,                # free
            ]
        ),
        "ollama": lambda: live(["ollama/llama3.2", "gpt-4"]),
    }
    catalog = load(tmp_path, fetchers=fetchers)
    ids = {entry.id for entry in catalog.models()}
    assert "openai/gpt-4o" not in ids
    assert "gpt-4" not in ids
    assert OPENROUTER_MODEL in ids
    # gemini/... is still present through the static allowlist, but not from OpenRouter.
    assert catalog.get("gemini/gemini-2.5-flash").source == "static"


def test_models_without_tool_support_can_be_filtered(tmp_path):
    fetchers = {
        "openrouter": lambda: [
            {"id": "nvidia/with-tools:free", "context": 10, "tools": True},
            {"id": "nvidia/no-tools:free", "context": 10, "tools": False},
        ]
    }
    catalog = load(tmp_path, fetchers=fetchers)
    with_tools = {entry.id for entry in catalog.free(require_tools=True)}
    everything = {entry.id for entry in catalog.free(require_tools=False)}
    assert "nvidia/with-tools:free" in with_tools
    assert "nvidia/no-tools:free" not in with_tools
    assert "nvidia/no-tools:free" in everything


def test_free_can_be_limited_to_one_provider(tmp_path):
    catalog = load(tmp_path, fetchers={"openrouter": lambda: live([OPENROUTER_MODEL])})
    assert {entry.provider for entry in catalog.free(provider="groq")} == {"groq"}


# --- caching ---------------------------------------------------------------

def test_each_provider_gets_its_own_cache_file(tmp_path):
    cache = tmp_path / "cache"
    fetcher, calls = counting(live([OPENROUTER_MODEL]))
    catalog = load(cache, fetchers={"openrouter": fetcher})
    assert len(calls) == 1
    assert (cache / "models-openrouter.json").is_file()
    assert not (cache / "models-groq.json").exists()
    assert catalog.get(OPENROUTER_MODEL).source == "live"

    payload = json.loads((cache / "models-openrouter.json").read_text())
    assert payload["provider"] == "openrouter"
    assert payload["models"][0]["id"] == OPENROUTER_MODEL


def test_fresh_cache_is_reused_without_calling_the_provider(tmp_path):
    cache = tmp_path / "cache"
    fetcher, calls = counting(live([OPENROUTER_MODEL]))
    load(cache, fetchers={"openrouter": fetcher})
    assert len(calls) == 1

    catalog = load(cache, fetchers={"openrouter": fetcher})
    assert len(calls) == 1
    assert catalog.get(OPENROUTER_MODEL).source == "cache"
    assert catalog.sources()["openrouter"]["source"] == "cache"


def test_expired_cache_is_refetched(tmp_path):
    cache = tmp_path / "cache"
    fetcher, calls = counting(live([OPENROUTER_MODEL]))
    clock = [1000.0]
    load(cache, fetchers={"openrouter": fetcher}, now=lambda: clock[0])
    assert len(calls) == 1

    clock[0] += CACHE_TTL + 1
    catalog = load(cache, fetchers={"openrouter": fetcher}, now=lambda: clock[0])
    assert len(calls) == 2
    assert catalog.get(OPENROUTER_MODEL).source == "live"


# --- provider outage -------------------------------------------------------

def test_provider_failure_without_cache_falls_back_to_static(tmp_path):
    catalog = load(tmp_path, fetchers={"openrouter": boom})
    entry = catalog.get("openrouter/openrouter/free")
    assert entry is not None and entry.source == "static"
    state = catalog.sources()["openrouter"]
    assert state["source"] == "static"
    assert "RuntimeError" in state["error"]


def test_provider_failure_uses_the_last_saved_catalog(tmp_path):
    cache = tmp_path / "cache"
    clock = [1000.0]
    load(cache, fetchers={"openrouter": lambda: live([OPENROUTER_MODEL])}, now=lambda: clock[0])

    clock[0] += CACHE_TTL + 1
    catalog = load(cache, fetchers={"openrouter": boom}, now=lambda: clock[0])
    entry = catalog.get(OPENROUTER_MODEL)
    assert entry is not None and entry.source == "stale-cache"
    state = catalog.sources()["openrouter"]
    assert state["source"] == "stale-cache"
    assert "RuntimeError" in state["error"]


def test_corrupt_cache_is_ignored(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "models-openrouter.json").write_text("{not json", encoding="utf-8")
    catalog = load(cache, fetchers={"openrouter": boom})
    assert catalog.get("openrouter/openrouter/free").source == "static"


def test_allow_fetch_false_never_calls_a_provider(tmp_path):
    def forbidden():
        raise AssertionError("network must not be touched")

    catalog = load(tmp_path, fetchers={"openrouter": forbidden, "ollama": forbidden}, allow_fetch=False)
    assert catalog.get("openrouter/openrouter/free").source == "static"
    assert catalog.get("ollama/llama3.2").source == "static"


def test_provider_without_a_fetcher_stays_static(tmp_path):
    catalog = load(tmp_path, fetchers={})
    for provider in ("google", "groq", "cerebras", "mistral"):
        assert catalog.sources()[provider]["source"] == "static"


# --- ollama tags -----------------------------------------------------------

class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode()

    def read(self, *_args):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_ollama_tags_are_normalised(monkeypatch):
    captured: dict = {}

    def fake_urlopen(url, timeout=None):
        captured["url"] = url
        return _FakeResponse(
            {
                "models": [
                    {"name": "llama3.2:latest", "details": {"context_length": 8192}},
                    {"name": "qwen2.5:7b"},
                    {"model": "already/prefixed"},
                ]
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11500")
    models = fetch_ollama()
    assert captured["url"] == "http://127.0.0.1:11500/api/tags"
    assert [m["id"] for m in models] == [
        "ollama/llama3.2:latest",
        "ollama/qwen2.5:7b",
        "ollama/already/prefixed",
    ]
    assert models[0]["context"] == 8192


# --- platform compatibility ------------------------------------------------

def test_bridge_to_the_platform_catalog_keeps_the_contract(tmp_path):
    catalog = load(tmp_path, fetchers={"openrouter": lambda: live([OPENROUTER_MODEL])})
    platform_catalog = catalog.to_model_catalog()
    assert isinstance(platform_catalog, ModelCatalog)
    assert {model.id for model in platform_catalog.free()} == {
        entry.id for entry in catalog.free(require_tools=True)
    }
    assert ModelRouter(platform_catalog).choose("backend") in {
        model.id for model in platform_catalog.free()
    }

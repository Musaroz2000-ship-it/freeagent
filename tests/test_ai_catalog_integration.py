"""Stage 4: the platform catalog is fed by the unified provider catalog."""

from __future__ import annotations

import json
import time

import pytest

from freeagent.ai.catalog import CatalogEntry, UnifiedCatalog
from freeagent.ai.providers import remote_model_id
from freeagent.mini.client import OpenRouterClient
from freeagent.platform import (
    Limits,
    ModelCatalog,
    ModelInfo,
    ModelRouter,
    Orchestrator,
    ProjectWorkspace,
    RecoveryPolicy,
    TemplatePlanner,
    builtin_registry,
)
from freeagent.platform.router import DEFAULT_MODEL, ROUTABLE_PROVIDERS


def unified(*entries: CatalogEntry) -> UnifiedCatalog:
    return UnifiedCatalog(entries)


def sample() -> UnifiedCatalog:
    return unified(
        CatalogEntry("nvidia/big:free", "openrouter", 1_000_000, True, "live"),
        CatalogEntry("gemini/gemini-2.5-flash", "google", 2_000_000, True, "static"),
        CatalogEntry("openrouter/openrouter/free", "openrouter", 200_000, True, "static"),
    )


# --- catalog bridging ------------------------------------------------------

def test_platform_pool_keeps_only_routable_providers():
    catalog = ModelCatalog.from_unified(sample(), providers=("openrouter",))
    assert {model.id for model in catalog.free()} == {"nvidia/big:free", "openrouter/free"}
    assert catalog.get("openrouter/free").provider == "openrouter"


def test_platform_pool_can_include_every_provider():
    catalog = ModelCatalog.from_unified(sample(), providers=None)
    ids = {model.id for model in catalog.free()}
    assert {"nvidia/big:free", "gemini/gemini-2.5-flash"} <= ids
    assert catalog.get("gemini/gemini-2.5-flash").provider == "google"


def test_platform_pool_drops_paid_and_toolless_models():
    catalog = ModelCatalog.from_unified(
        unified(
            CatalogEntry("openai/gpt-4o", "openrouter", 1, True, "live"),
            CatalogEntry("nvidia/no-tools:free", "openrouter", 1, False, "live"),
            CatalogEntry("nvidia/ok:free", "openrouter", 1, True, "live"),
        )
    )
    assert {model.id for model in catalog.free()} == {"nvidia/ok:free"}
    assert "nvidia/no-tools:free" not in {model.id for model in catalog.models()}

    wide = ModelCatalog.from_unified(
        unified(
            CatalogEntry("nvidia/no-tools:free", "openrouter", 1, False, "live"),
            CatalogEntry("nvidia/ok:free", "openrouter", 1, True, "live"),
        ),
        require_tools=False,
    )
    assert {model.id for model in wide.free(require_tools=False)} == {
        "nvidia/ok:free",
        "nvidia/no-tools:free",
    }
    assert {model.id for model in wide.free()} == {"nvidia/ok:free"}


def test_openrouter_alias_is_kept_native():
    catalog = ModelCatalog.from_unified(sample(), providers=ROUTABLE_PROVIDERS)
    assert remote_model_id("openrouter/openrouter/free") == "openrouter/free"
    assert catalog.get("openrouter/free") is not None
    assert OpenRouterClient("openrouter/free", api_key="k" * 10).remote_model == "openrouter/free"


# --- router ----------------------------------------------------------------

def mixed_catalog() -> ModelCatalog:
    return ModelCatalog(
        [
            ModelInfo("gemini/gemini-2.5-flash", 2_000_000, True, provider="google"),
            ModelInfo("nvidia/small:free", 8_000, True, provider="openrouter"),
        ]
    )


def test_router_never_picks_a_provider_that_cannot_run():
    router = ModelRouter(mixed_catalog(), providers=("openrouter",))
    assert router.choose("backend") == "nvidia/small:free"


def test_router_without_provider_filter_is_unchanged():
    assert ModelRouter(mixed_catalog()).choose("backend") == "gemini/gemini-2.5-flash"


def test_router_legacy_entries_without_a_provider_stay_routable():
    catalog = ModelCatalog([ModelInfo("legacy/model:free", 10, True)])
    assert ModelRouter(catalog, providers=ROUTABLE_PROVIDERS).choose("qa") == "legacy/model:free"


def test_router_refuses_a_pin_from_an_unroutable_provider():
    router = ModelRouter(mixed_catalog(), pin="gemini/gemini-2.5-flash", providers=("openrouter",))
    with pytest.raises(LookupError) as excinfo:
        router.choose("qa")
    assert "cannot run yet" in str(excinfo.value)


def test_router_honours_an_openrouter_pin():
    router = ModelRouter(mixed_catalog(), pin="nvidia/small:free", providers=ROUTABLE_PROVIDERS)
    assert router.choose("qa") == "nvidia/small:free"


def test_router_stats_report_the_provider_filter():
    stats = ModelRouter(mixed_catalog(), providers=("openrouter",)).stats()
    assert stats["providers"] == ["openrouter"]
    assert ModelRouter(mixed_catalog()).stats()["providers"] is None


def test_model_info_keeps_the_old_payload_keys():
    payload = ModelInfo("nvidia/x:free", 10, True).to_dict()
    assert {"id", "context", "tools"} <= set(payload)


# --- loading and fallback --------------------------------------------------

def test_load_platform_reads_the_unified_cache_without_network(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    UnifiedCatalog.load(
        cache,
        fetchers={"openrouter": lambda: [{"id": "nvidia/cached:free", "context": 5000, "tools": True}]},
    )

    def boom():
        raise AssertionError("no network during a cached load")

    monkeypatch.setattr("freeagent.ai.catalog.refresh_openrouter_free", boom)
    catalog = ModelCatalog.load_platform(cache, allow_fetch=False)
    assert "nvidia/cached:free" in {model.id for model in catalog.free()}


def test_load_platform_falls_back_to_the_legacy_cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "models.json").write_text(
        json.dumps(
            {
                "fetched_at": time.time(),
                "models": [{"id": "nvidia/legacy:free", "context": 100, "tools": True}],
            }
        ),
        encoding="utf-8",
    )

    def broken(cls, *args, **kwargs):
        raise RuntimeError("unified catalog is down")

    monkeypatch.setattr(UnifiedCatalog, "load", classmethod(broken))
    catalog = ModelCatalog.load_platform(cache, allow_fetch=False)
    assert {model.id for model in catalog.free()} == {"nvidia/legacy:free"}


def test_load_platform_falls_back_to_the_default_model(tmp_path, monkeypatch):
    def broken(cls, *args, **kwargs):
        raise RuntimeError("unified catalog is down")

    monkeypatch.setattr(UnifiedCatalog, "load", classmethod(broken))
    catalog = ModelCatalog.load_platform(tmp_path / "empty", allow_fetch=False)
    assert len(catalog) == 0
    assert ModelRouter(catalog, providers=ROUTABLE_PROVIDERS).choose("backend") == DEFAULT_MODEL


def test_orchestrator_uses_the_unified_pool(tmp_path, monkeypatch):
    monkeypatch.setattr(
        UnifiedCatalog, "load", classmethod(lambda cls, *args, **kwargs: sample())
    )
    monkeypatch.setattr(
        "freeagent.platform.orchestrator.available_providers", lambda **kwargs: {"openrouter"}
    )
    orchestrator = Orchestrator(
        ProjectWorkspace(tmp_path / "proj"),
        client_factory=lambda _model: None,
        planner=TemplatePlanner(
            registry=builtin_registry(), include_research=False, include_security=False
        ),
        recovery=RecoveryPolicy(max_attempts=1),
    )
    assert orchestrator.router.providers == ROUTABLE_PROVIDERS
    assert orchestrator.router.choose("backend") == "nvidia/big:free"
    # The catalog knows every provider; the router only uses the configured one.
    assert "gemini/gemini-2.5-flash" in {model.id for model in orchestrator.catalog.free()}


# --- HTTP API --------------------------------------------------------------

def test_models_api_lists_routable_models_only(server):
    data = server.get("/api/models").json()
    assert data["policy"] == "free-only"
    assert set(data["routable_providers"]) == set(ROUTABLE_PROVIDERS)
    assert data["models"]
    for model in data["models"]:
        assert model["routable"] is True
        assert model["ready"] is True


def test_models_api_can_list_every_provider(server):
    data = server.get("/api/models", params={"all": 1}).json()
    providers = {model["provider"] for model in data["models"]}
    assert {"openrouter", "google", "groq", "cerebras", "mistral", "ollama"} <= providers
    assert all(model["routable"] for model in data["models"])
    assert "gemini/gemini-2.5-flash" in {model["id"] for model in data["models"]}


def test_models_api_reports_provider_sources(server):
    data = server.get("/api/models").json()
    assert set(data["providers"]) == {
        "openrouter", "google", "groq", "cerebras", "mistral", "ollama"
    }
    for state in data["providers"].values():
        assert state["source"] in {"live", "cache", "stale-cache", "static"}


def test_models_api_keeps_the_old_response_fields(server):
    data = server.get("/api/models").json()
    assert {"models", "pinned", "default", "source", "policy"} <= set(data)
    for model in data["models"]:
        assert {"id", "context", "tools"} <= set(model)


def test_models_api_falls_back_when_the_unified_catalog_breaks(server, monkeypatch):
    from freeagent.server import api_models

    def broken(cls, *args, **kwargs):
        raise RuntimeError("catalog is down")

    monkeypatch.setattr(api_models.UnifiedCatalog, "load", classmethod(broken))
    data = server.get("/api/models").json()
    assert data["models"]
    assert data["models"][0]["id"] == DEFAULT_MODEL
    assert data["source"] == "bundled"
    assert data["policy"] == "free-only"


def test_run_pin_of_an_unconfigured_provider_fails_clearly(server_factory, monkeypatch):
    from tests.conftest import make_project

    from freeagent.ai.providers import clear_availability_cache

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    clear_availability_cache()
    client = server_factory(lambda role, step, messages: ("final", "done"))
    assert client.put("/api/settings", json={"model_pin": "gemini/gemini-2.5-flash"}).status_code == 200
    project_id = make_project(client)
    run_id = client.post(f"/api/projects/{project_id}/runs", json={"goal": "tiny"}).json()["run_id"]

    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] not in ("queued", "running", "stopping"):
            break
        time.sleep(0.05)

    assert run["status"] == "failed"
    assert "not configured" in (run["error"] or "")
    client.put("/api/settings", json={"model_pin": None})

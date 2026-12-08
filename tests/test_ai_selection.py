"""Stage 7: task classification, scored ranking and explained selection."""

from __future__ import annotations

import pytest

from freeagent.ai.health import ProviderHealth, ProviderLimits
from freeagent.ai.selection import (
    ANALYSIS,
    CHAT,
    CODING,
    PLANNING,
    REVIEW,
    TASK_KINDS,
    classify_task,
    rank_models,
)
from freeagent.platform import ModelCatalog, ModelInfo, ModelRouter
from freeagent.platform.router import DEFAULT_MODEL, ROUTABLE_PROVIDERS


def catalog() -> ModelCatalog:
    return ModelCatalog(
        [
            ModelInfo("nvidia/or-big:free", 1_000_000, True, provider="openrouter"),
            ModelInfo("google/gemma-big:free", 262_144, True, provider="openrouter"),
            ModelInfo("gemini/gemini-2.5-flash", 2_000_000, True, provider="google"),
            ModelInfo("groq/llama-3.3-70b-versatile", 131_072, True, provider="groq"),
            ModelInfo("mistral/mistral-small-latest", 131_072, True, provider="mistral"),
            ModelInfo("nvidia/no-tools:free", 500_000, False, provider="openrouter"),
            ModelInfo("openai/gpt-4o", 128_000, True, provider="openai"),
        ]
    )


def router(**kwargs) -> ModelRouter:
    kwargs.setdefault("providers", ROUTABLE_PROVIDERS)
    kwargs.setdefault("availability", lambda: {"openrouter", "google", "groq", "mistral"})
    return ModelRouter(catalog(), **kwargs)


def pair_catalog() -> ModelCatalog:
    """Two providers with the same window, so only affinity/latency/quota differ."""
    return ModelCatalog(
        [
            ModelInfo("groq/llama-3.3-70b-versatile", 131_072, True, provider="groq"),
            ModelInfo("mistral/mistral-small-latest", 131_072, True, provider="mistral"),
        ]
    )


def pair_router(**kwargs) -> ModelRouter:
    kwargs.setdefault("providers", ROUTABLE_PROVIDERS)
    kwargs.setdefault("availability", lambda: {"groq", "mistral"})
    return ModelRouter(pair_catalog(), **kwargs)


# --- classification --------------------------------------------------------

@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("lead", PLANNING),
        ("backend", CODING),
        ("frontend", CODING),
        ("mobile", CODING),
        ("game", CODING),
        ("devops", CODING),
        ("design", CHAT),
        ("research", ANALYSIS),
        ("security", ANALYSIS),
        ("qa", REVIEW),
        ("chat", CHAT),
    ],
)
def test_every_builtin_role_maps_to_a_kind(role, expected):
    assert classify_task(role) == expected


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("please review this pull request", REVIEW),
        ("plan the roadmap for v2", PLANNING),
        ("analyse the logs and compare", ANALYSIS),
        ("fix the bug in app.py", CODING),
        ("привет, как дела?", CHAT),
    ],
)
def test_unknown_roles_are_classified_by_goal_text(goal, expected):
    assert classify_task("", goal=goal) == expected


def test_explicit_kind_overrides_the_role_mapping():
    assert router().choose("backend", kind=ANALYSIS) == "gemini/gemini-2.5-flash"


# --- ranking ---------------------------------------------------------------

def test_hints_beat_context_and_affinity():
    assert router().choose("backend", hints=("mistral",)) == "mistral/mistral-small-latest"


def test_analysis_prefers_the_largest_context():
    assert router().choose("research") == "gemini/gemini-2.5-flash"


def test_coding_breaks_context_ties_with_provider_affinity():
    assert pair_router().choose("backend", kind=CODING) == "groq/llama-3.3-70b-versatile"


def test_models_without_tools_are_rejected():
    decision = router().explain("backend")
    rejected = {item["model"]: item["rejected"] for item in decision["rejected"]}
    assert rejected["nvidia/no-tools:free"] == "no tool calling"
    assert all(item["tools"] for item in decision["candidates"])

    without_tools = router().explain("backend", require_tools=False)
    assert "nvidia/no-tools:free" in {item["model"] for item in without_tools["candidates"]}


def test_paid_models_are_rejected():
    decision = router().explain("backend")
    rejected = {item["model"]: item["rejected"] for item in decision["rejected"]}
    assert rejected["openai/gpt-4o"] == "not a free model"


def test_unconfigured_provider_is_rejected():
    decision = router(availability=lambda: {"openrouter"}).explain("research")
    rejected = {item["model"]: item["rejected"] for item in decision["rejected"]}
    assert "not configured" in rejected["gemini/gemini-2.5-flash"]
    assert decision["chosen"].startswith("nvidia/")


def test_open_circuit_is_rejected():
    health = ProviderHealth(failure_threshold=1, cooldown_s=600)
    health.record("google", ok=False, error_kind="upstream_error")
    decision = router(health=health).explain("research")
    rejected = {item["model"]: item["rejected"] for item in decision["rejected"]}
    assert "circuit_open" in rejected["gemini/gemini-2.5-flash"]
    assert decision["chosen"] != "gemini/gemini-2.5-flash"


def test_daily_limit_is_rejected():
    health = ProviderHealth(limits={"google": ProviderLimits(1, "internal")})
    health.record("google", ok=True)
    decision = router(health=health).explain("research")
    rejected = {item["model"]: item["rejected"] for item in decision["rejected"]}
    assert "daily_limit" in rejected["gemini/gemini-2.5-flash"]


def test_latency_lowers_the_score():
    health = ProviderHealth()
    for _ in range(3):
        health.record("groq", ok=True, latency_ms=4_000)
        health.record("mistral", ok=True, latency_ms=50)
    decision = pair_router(health=health).explain("backend", kind=CODING)
    assert decision["chosen"] == "mistral/mistral-small-latest"


def test_failures_lower_the_score():
    r = router()
    r.record_failure("nvidia/or-big:free")
    assert r.choose("backend") != "nvidia/or-big:free"


def test_success_history_raises_the_score():
    r = router()
    for _ in range(4):
        r.record_success("google/gemma-big:free")
    assert r.choose("backend") == "google/gemma-big:free"


def test_quota_pressure_lowers_the_score():
    health = ProviderHealth(limits={"groq": ProviderLimits(50, "internal"), "mistral": ProviderLimits(50, "internal")})
    for _ in range(48):
        health.record("groq", ok=True)
    decision = pair_router(health=health).explain("backend", kind=CODING)
    assert decision["chosen"] == "mistral/mistral-small-latest"


def test_rank_models_is_deterministic_and_sorted():
    ranked = rank_models(catalog().models(), kind=CODING, hints=("free",))
    scores = [item.score for item in ranked]
    assert scores == sorted(scores, reverse=True)
    assert rank_models(catalog().models(), kind=CODING, hints=("free",))[0].model.id == ranked[0].model.id


# --- explanations ----------------------------------------------------------

def test_explain_ranks_candidates_and_explains_rejections():
    decision = router().explain("backend")

    assert decision["kind"] == CODING
    assert decision["chosen"] == decision["candidates"][0]["model"]
    assert decision["summary"].startswith(decision["chosen"])
    assert "runner-up" in decision["summary"]
    assert len(decision["candidates"]) >= 3
    assert decision["rejected"]
    for item in decision["candidates"]:
        assert {"model", "provider", "score", "reasons"} <= set(item)
    assert all(item["rejected"] for item in decision["rejected"])


def test_explain_marks_a_pinned_model():
    r = router(pin="google/gemma-big:free")
    decision = r.explain("backend")
    assert decision["pinned"] is True
    assert decision["chosen"] == "google/gemma-big:free"
    assert "pinned" in decision["summary"]


def test_pin_bypasses_the_ranking():
    r = router(pin="mistral/mistral-small-latest")
    assert r.choose("backend") == "mistral/mistral-small-latest"
    assert r.last_decision["pinned"] is True


def test_empty_catalog_falls_back_to_the_default_model():
    r = ModelRouter(ModelCatalog(), providers=ROUTABLE_PROVIDERS)
    decision = r.explain("backend")
    assert decision["fallback"] is True
    assert decision["chosen"] == DEFAULT_MODEL
    assert "built-in default" in decision["summary"]
    assert r.choose("backend") == DEFAULT_MODEL


def test_choose_records_the_decision():
    r = router()
    chosen = r.choose("qa")
    assert r.last_decision["chosen"] == chosen
    assert r.last_decision["kind"] == REVIEW
    assert r.last_decision["policy"] == "free-only"
    assert r.stats()["last_decision"]["chosen"] == chosen


# --- HTTP API --------------------------------------------------------------

@pytest.fixture
def fixed_catalog(monkeypatch):
    monkeypatch.setattr(
        "freeagent.server.api_models.ModelCatalog.load_platform",
        classmethod(lambda cls, *args, **kwargs: catalog()),
    )
    monkeypatch.setattr(
        "freeagent.server.api_models.available_providers",
        lambda **kwargs: {"openrouter", "google", "groq", "mistral"},
    )


def test_select_endpoint_explains_the_choice(server, fixed_catalog):
    response = server.get("/api/models/select", params={"role": "backend"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["kind"] == CODING
    assert data["policy"] == "free-only"
    assert data["chosen"] == data["candidates"][0]["model"]
    assert data["rejected"]
    assert "summary" in data


def test_select_endpoint_supports_hints_and_kinds(server, fixed_catalog):
    data = server.get(
        "/api/models/select", params={"role": "qa", "kind": ANALYSIS, "hints": "gemini"}
    ).json()
    assert data["kind"] == ANALYSIS
    assert data["chosen"] == "gemini/gemini-2.5-flash"


def test_select_endpoint_rejects_an_unknown_kind(server, fixed_catalog):
    response = server.get("/api/models/select", params={"role": "qa", "kind": "poetry"})
    assert response.status_code == 400
    assert "kind must be one of" in response.json()["detail"]


def test_select_endpoint_respects_the_pin(server, fixed_catalog):
    server.put("/api/settings", json={"model_pin": "mistral/mistral-small-latest"})
    data = server.get("/api/models/select", params={"role": "backend"}).json()
    assert data["pinned"] is True
    assert data["chosen"] == "mistral/mistral-small-latest"
    server.put("/api/settings", json={"model_pin": None})


def test_select_endpoint_never_returns_secrets(server, fixed_catalog, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-super-secret-value")
    response = server.get("/api/models/select", params={"role": "backend"})
    assert "sk-or-super-secret-value" not in response.text
    assert all(kind in TASK_KINDS for kind in [response.json()["kind"]])

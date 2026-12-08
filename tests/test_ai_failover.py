"""Stage 5: multi-provider routing and failover, all with fake transports."""

from __future__ import annotations

import asyncio

import pytest

from freeagent.ai.client import ProviderError
from freeagent.ai.journal import AIJournal
from freeagent.ai.providers import (
    available_providers,
    clear_availability_cache,
    provider_ready,
)
from freeagent.mini.client import OpenRouterClient, OpenRouterHTTPError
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
from freeagent.platform.quota import DailyQuota
from freeagent.platform.router import ROUTABLE_PROVIDERS
from freeagent.platform.task import Task

OR_MODEL = "nvidia/or-model:free"
GEMINI_MODEL = "gemini/gemini-2.5-flash"
GROQ_MODEL = "groq/llama-3.3-70b-versatile"
QUOTA_BODY = '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}'

KEY_ENVS = (
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY",
    "OLLAMA_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    clear_availability_cache()
    yield
    clear_availability_cache()


def ok_response(model: str) -> dict:
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0},
    }


def failing(exc: Exception):
    def transport(_payload):
        raise exc

    return transport


# --- readiness -------------------------------------------------------------

def test_available_providers_follow_keys_and_the_ollama_daemon(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k" * 10)
    monkeypatch.setenv("MISTRAL_API_KEY", "k" * 10)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    assert available_providers(refresh=True) == {"groq", "mistral"}

    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: True)
    assert "ollama" in available_providers(refresh=True)


def test_provider_ready_checks_the_daemon_for_ollama(monkeypatch):
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    assert provider_ready("ollama") is False
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: True)
    assert provider_ready("ollama") is True
    assert provider_ready("openrouter") is False
    monkeypatch.setenv("OPENROUTER_API_KEY", "k" * 10)
    assert provider_ready("openrouter") is True


def test_default_factory_picks_the_adapter_for_the_model(monkeypatch):
    from freeagent.ai.client import (
        CerebrasClient,
        GeminiClient,
        GroqClient,
        MistralClient,
        OllamaClient,
    )
    from freeagent.platform.orchestrator import default_client_factory

    monkeypatch.setenv("OPENROUTER_API_KEY", "k" * 10)
    monkeypatch.setenv("GEMINI_API_KEY", "k" * 10)
    monkeypatch.setenv("GROQ_API_KEY", "k" * 10)
    monkeypatch.setenv("CEREBRAS_API_KEY", "k" * 10)
    monkeypatch.setenv("MISTRAL_API_KEY", "k" * 10)

    cases = {
        OR_MODEL: OpenRouterClient,
        GEMINI_MODEL: GeminiClient,
        GROQ_MODEL: GroqClient,
        "cerebras/llama-3.3-70b": CerebrasClient,
        "mistral/mistral-small-latest": MistralClient,
        "ollama/llama3.2": OllamaClient,
    }
    for model, expected in cases.items():
        client = default_client_factory(model)
        assert isinstance(client, expected), model
        assert client.has_key is True, model


# --- router ----------------------------------------------------------------

def two_provider_catalog() -> ModelCatalog:
    return ModelCatalog(
        [
            ModelInfo(OR_MODEL, 1_000_000, True, provider="openrouter"),
            ModelInfo(GEMINI_MODEL, 100_000, True, provider="google"),
            ModelInfo(GROQ_MODEL, 200_000, True, provider="groq"),
        ]
    )


def test_router_skips_providers_without_keys():
    router = ModelRouter(
        two_provider_catalog(), providers=ROUTABLE_PROVIDERS, availability=lambda: {"groq"}
    )
    assert router.choose("backend") == GROQ_MODEL


def test_router_uses_every_configured_provider():
    router = ModelRouter(
        two_provider_catalog(),
        providers=ROUTABLE_PROVIDERS,
        availability=lambda: {"openrouter", "google", "groq"},
    )
    assert router.choose("backend") == OR_MODEL  # largest context wins


def test_next_alternative_switches_to_another_provider():
    router = ModelRouter(
        two_provider_catalog(),
        providers=ROUTABLE_PROVIDERS,
        availability=lambda: {"openrouter", "google"},
    )
    assert router.next_alternative("backend", failed_model=OR_MODEL) == GEMINI_MODEL


def test_next_alternative_never_repeats_a_failed_model():
    router = ModelRouter(
        two_provider_catalog(),
        providers=ROUTABLE_PROVIDERS,
        availability=lambda: {"openrouter", "google"},
    )
    assert (
        router.next_alternative("backend", failed_model=GEMINI_MODEL, tried={OR_MODEL}) is None
    )


def test_next_alternative_returns_none_with_a_single_provider():
    router = ModelRouter(
        two_provider_catalog(), providers=ROUTABLE_PROVIDERS, availability=lambda: {"openrouter"}
    )
    assert router.next_alternative("backend", failed_model=OR_MODEL) is None


# --- runtime failover ------------------------------------------------------

class Harness:
    def __init__(self, tmp_path, or_transport, gemini_transport):
        self.calls: list[str] = []
        self.journal = AIJournal(tmp_path / "ai" / "journal.db")
        self.quota = DailyQuota(tmp_path / "quota.json")
        self.or_transport = or_transport
        self.gemini_transport = gemini_transport
        self.or_calls = 0
        self.gemini_calls = 0

    def factory(self, model: str):
        if model.startswith("gemini/"):
            self.calls.append(model)
            self.gemini_calls += 1
            return self._client(model, self.gemini_transport)
        self.calls.append(model)
        self.or_calls += 1
        return self._client(model, self.or_transport)

    def _client(self, model: str, transport):
        from freeagent.ai.client import GeminiClient

        cls = GeminiClient if model.startswith("gemini/") else OpenRouterClient
        return cls(model, api_key="k" * 10, transport=transport, sleep=lambda _s: None, max_retries=0)


def run_task(tmp_path, monkeypatch, harness, *, availability=("openrouter", "google"), attempts=1):
    monkeypatch.setattr(
        "freeagent.platform.orchestrator.available_providers",
        lambda **kwargs: set(availability),
    )
    orchestrator = Orchestrator(
        ProjectWorkspace(tmp_path / "proj"),
        catalog=two_provider_catalog(),
        limits=Limits(max_requests=8, max_concurrency=1, max_seconds=30, max_steps_per_task=2),
        client_factory=harness.factory,
        planner=TemplatePlanner(
            registry=builtin_registry(), include_research=False, include_security=False
        ),
        recovery=RecoveryPolicy(max_attempts=attempts, max_escalations=0),
        use_catalog_cache=False,
        quota=harness.quota,
        journal=harness.journal,
        run_id="run-failover",
    )
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    return orchestrator, asyncio.run(orchestrator.execute("say hi", tasks=[task]))


@pytest.mark.parametrize(
    "error",
    [
        OpenRouterHTTPError(429, "Rate limited, slow down"),
        OpenRouterHTTPError(429, QUOTA_BODY),
        OpenRouterHTTPError(500, "upstream exploded"),
        OpenRouterHTTPError(503, "temporarily unavailable"),
        OpenRouterHTTPError(401, "invalid api key"),
        OpenRouterHTTPError(404, "model not found"),
        ProviderError("network error: connection reset"),
    ],
    ids=["429", "quota", "500", "503", "401", "404", "network"],
)
def test_failover_switches_provider_on_provider_errors(tmp_path, monkeypatch, error):
    harness = Harness(
        tmp_path, failing(error), lambda payload: ok_response(GEMINI_MODEL)
    )
    _, report = run_task(tmp_path, monkeypatch, harness)

    assert report.ok
    assert harness.calls == [OR_MODEL, GEMINI_MODEL]
    assert report.results[0]["model"] == GEMINI_MODEL
    # One failed attempt + one successful attempt, each counted once.
    assert harness.quota.used == 2
    rows = harness.journal.entries(run_id="run-failover")
    assert {row["model"] for row in rows} == {OR_MODEL, GEMINI_MODEL}
    assert [row["status"] for row in rows] == ["ok", "error"]
    harness.journal.close()


@pytest.mark.parametrize("status", [400, 422])
def test_no_failover_on_a_bad_request(tmp_path, monkeypatch, status):
    harness = Harness(
        tmp_path,
        failing(OpenRouterHTTPError(status, "unsupported parameter: seed")),
        lambda payload: ok_response(GEMINI_MODEL),
    )
    _, report = run_task(tmp_path, monkeypatch, harness)

    assert report.ok is False
    assert harness.calls == [OR_MODEL]
    assert harness.gemini_calls == 0
    assert harness.quota.used == 1
    harness.journal.close()


def test_failover_gives_up_when_no_provider_can_answer(tmp_path, monkeypatch):
    harness = Harness(
        tmp_path,
        failing(OpenRouterHTTPError(503, "down")),
        failing(OpenRouterHTTPError(502, "also down")),
    )
    _, report = run_task(tmp_path, monkeypatch, harness, attempts=1)

    assert report.ok is False
    assert harness.calls == [OR_MODEL, GEMINI_MODEL]
    assert harness.quota.used == 2
    harness.journal.close()


def test_failover_never_retries_a_failed_model(tmp_path, monkeypatch):
    harness = Harness(
        tmp_path,
        failing(OpenRouterHTTPError(500, "down")),
        failing(OpenRouterHTTPError(500, "down")),
    )
    _, report = run_task(tmp_path, monkeypatch, harness, attempts=1)

    assert report.ok is False
    assert harness.calls.count(OR_MODEL) == 1
    assert harness.calls.count(GEMINI_MODEL) == 1
    harness.journal.close()


def test_failover_is_skipped_when_the_other_provider_has_no_key(tmp_path, monkeypatch):
    harness = Harness(
        tmp_path,
        failing(OpenRouterHTTPError(503, "down")),
        lambda payload: ok_response(GEMINI_MODEL),
    )
    _, report = run_task(
        tmp_path, monkeypatch, harness, availability=("openrouter",), attempts=1
    )

    assert report.ok is False
    assert harness.calls == [OR_MODEL]
    assert harness.gemini_calls == 0
    harness.journal.close()


@pytest.mark.parametrize(
    "model",
    [OR_MODEL, GEMINI_MODEL, GROQ_MODEL, "cerebras/llama-3.3-70b", "mistral/mistral-small-latest", "ollama/llama3.2"],
)
def test_each_provider_answers_through_build_client(model):
    from freeagent.ai.providers import build_client

    client = build_client(
        model,
        api_key="k" * 10,
        transport=lambda _payload: ok_response(model),
        sleep=lambda _s: None,
        max_retries=0,
    )
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.message["content"] == "ok"
    assert result.model


def test_failover_never_selects_a_paid_model():
    catalog = ModelCatalog(
        [
            ModelInfo(OR_MODEL, 1_000_000, True, provider="openrouter"),
            ModelInfo("openai/gpt-4o", 200_000, True, provider="openai"),
        ]
    )
    router = ModelRouter(
        catalog, providers=ROUTABLE_PROVIDERS, availability=lambda: {"openrouter", "openai"}
    )
    assert router.next_alternative("backend", failed_model=OR_MODEL) is None


# --- HTTP surfaces ---------------------------------------------------------

def test_models_api_marks_ready_providers(server, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k" * 10)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    clear_availability_cache()

    data = server.get("/api/models").json()
    assert "groq" in data["ready_providers"]
    assert any(model["provider"] == "groq" and model["ready"] for model in data["models"])
    assert all(model["ready"] for model in data["models"])


def test_chat_endpoint_uses_a_configured_provider(server_factory, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k" * 10)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    clear_availability_cache()

    client = server_factory(lambda role, step, messages: ("final", "привет"))
    response = client.post("/api/chat", json={"message": "Привет"})
    assert response.status_code == 200, response.text
    assert response.json()["requested_model"].startswith("gemini/")

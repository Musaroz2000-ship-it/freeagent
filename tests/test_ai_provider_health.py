"""Stage 6: per-provider quotas, health monitoring and circuit breaker."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest

from freeagent.ai.health import ProviderHealth, ProviderLimits, attach_health, limits_for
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
from freeagent.platform.router import ROUTABLE_PROVIDERS
from freeagent.platform.task import Task

OR_MODEL = "nvidia/or-model:free"
GEMINI_MODEL = "gemini/gemini-2.5-flash"
GROQ_MODEL = "groq/llama-3.3-70b-versatile"

KEY_ENVS = (
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY",
    "OLLAMA_API_KEY",
)


def ok_response(model: str) -> dict:
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0},
    }


def catalog() -> ModelCatalog:
    return ModelCatalog(
        [
            ModelInfo(OR_MODEL, 1_000_000, True, provider="openrouter"),
            ModelInfo(GEMINI_MODEL, 100_000, True, provider="google"),
        ]
    )


# --- quotas ----------------------------------------------------------------

def test_quotas_are_independent_per_provider():
    health = ProviderHealth(limits={"openrouter": ProviderLimits(50, "official"), "google": ProviderLimits(2, "internal")})
    for _ in range(5):
        health.record("openrouter", ok=True)
    for _ in range(2):
        health.record("google", ok=True)

    snap = health.snapshot()
    assert snap["openrouter"]["attempts_today"] == 5
    assert snap["openrouter"]["remaining"] == 45
    assert snap["google"]["attempts_today"] == 2
    assert snap["google"]["remaining"] == 0
    assert health.allows("openrouter") is True
    assert health.allows("google") is False
    assert health.reason("google") == "daily_limit"


def test_a_busy_provider_never_hides_another_one():
    health = ProviderHealth(limits={"openrouter": ProviderLimits(1, "official"), "groq": ProviderLimits(10, "internal")})
    health.record("openrouter", ok=False, error_kind="rate_limited")
    assert health.allows("openrouter") is False
    assert health.allows("groq") is True
    assert health.snapshot()["groq"]["failed_today"] == 0


def test_daily_counters_reset_on_a_new_day():
    now = [1_000_000.0]
    health = ProviderHealth(limits={"google": ProviderLimits(2, "internal")}, clock=lambda: now[0])
    health.record("google", ok=True)
    health.record("google", ok=True)
    assert health.allows("google") is False
    assert health.snapshot()["google"]["attempts_today"] == 2

    now[0] += 86_400
    assert health.allows("google") is True
    snap = health.snapshot()
    assert snap["google"]["attempts_today"] == 0
    assert snap["google"]["total_attempts"] == 2


def test_env_can_override_a_provider_limit(monkeypatch):
    monkeypatch.setenv("FREEAGENT_DAILY_GEMINI", "7")
    assert limits_for("google").daily_requests == 7
    assert limits_for("google").source == "internal"
    monkeypatch.setenv("FREEAGENT_DAILY_REQUESTS", "12")
    assert limits_for("openrouter").daily_requests == 12
    assert limits_for("openrouter").source == "official"


# --- circuit breaker -------------------------------------------------------

def test_circuit_opens_after_consecutive_failures_and_half_opens():
    now = [0.0]
    health = ProviderHealth(failure_threshold=3, cooldown_s=30, clock=lambda: now[0])
    for _ in range(3):
        health.record("openrouter", ok=False, error_kind="upstream_error")

    assert health.allows("openrouter") is False
    assert health.reason("openrouter") == "circuit_open"
    assert health.snapshot()["openrouter"]["cooldown_remaining_s"] == 30.0

    now[0] += 31
    assert health.allows("openrouter") is True  # half-open probe allowed

    health.record("openrouter", ok=True)
    snap = health.snapshot()["openrouter"]
    assert snap["circuit_open"] is False
    assert snap["consecutive_failures"] == 0


def test_failing_again_extends_the_cooldown():
    now = [0.0]
    health = ProviderHealth(failure_threshold=1, cooldown_s=10, max_cooldown_s=40, clock=lambda: now[0])
    health.record("groq", ok=False, error_kind="rate_limited")
    assert health.snapshot()["groq"]["cooldown_remaining_s"] == 10.0

    now[0] += 11
    health.record("groq", ok=False, error_kind="rate_limited")
    assert health.snapshot()["groq"]["cooldown_remaining_s"] == 20.0

    now[0] += 21
    health.record("groq", ok=False, error_kind="rate_limited")
    assert health.snapshot()["groq"]["cooldown_remaining_s"] == 40.0


def test_success_resets_the_failure_streak():
    health = ProviderHealth(failure_threshold=2)
    health.record("mistral", ok=False, error_kind="network_error")
    health.record("mistral", ok=True)
    health.record("mistral", ok=False, error_kind="network_error")
    assert health.allows("mistral") is True
    snap = health.snapshot()["mistral"]
    assert snap["consecutive_failures"] == 1
    assert snap["last_error_kind"] == "network_error"
    assert snap["last_success_at"] is not None


def test_parallel_records_stay_consistent():
    health = ProviderHealth()

    def worker():
        for _ in range(50):
            health.record("openrouter", ok=True)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    snap = health.snapshot()["openrouter"]
    assert snap["attempts_today"] == 400
    assert snap["ok_today"] == 400


def test_state_survives_a_restart(tmp_path):
    path = tmp_path / "ai" / "health.json"
    first = ProviderHealth(path, failure_threshold=1, cooldown_s=60)
    first.record("gemini", ok=False, error_kind="rate_limited", detail="429 from google")
    first.record("gemini", ok=True)

    second = ProviderHealth(path, failure_threshold=1, cooldown_s=60)
    snap = second.snapshot()["gemini"]
    assert snap["attempts_today"] == 2
    assert snap["ok_today"] == 1
    assert snap["failed_today"] == 1
    assert json.loads(path.read_text())["gemini"]["attempts"] == 2


# --- router ----------------------------------------------------------------

def test_router_skips_a_provider_with_an_open_circuit():
    health = ProviderHealth(failure_threshold=1, cooldown_s=600)
    health.record("openrouter", ok=False, error_kind="upstream_error")
    router = ModelRouter(
        catalog(),
        providers=ROUTABLE_PROVIDERS,
        availability=lambda: {"openrouter", "google"},
        health=health,
    )
    assert router.choose("backend") == GEMINI_MODEL
    assert router.next_alternative("backend", failed_model=GEMINI_MODEL) is None


def test_router_skips_a_provider_that_hit_its_daily_limit():
    health = ProviderHealth(limits={"openrouter": ProviderLimits(1, "official")})
    health.record("openrouter", ok=True)
    router = ModelRouter(
        catalog(),
        providers=ROUTABLE_PROVIDERS,
        availability=lambda: {"openrouter", "google"},
        health=health,
    )
    assert router.choose("backend") == GEMINI_MODEL


# --- runtime ---------------------------------------------------------------

class Harness:
    def __init__(self, tmp_path, or_transport, gemini_transport, health):
        self.calls: list[str] = []
        self.or_transport = or_transport
        self.gemini_transport = gemini_transport
        self.health = health
        self.quota = __import__("freeagent.platform.quota", fromlist=["DailyQuota"]).DailyQuota(
            tmp_path / "quota.json"
        )

    def factory(self, model: str):
        from freeagent.ai.client import GeminiClient

        self.calls.append(model)
        if model.startswith("gemini/"):
            return GeminiClient(
                model, api_key="k" * 10, transport=self.gemini_transport, sleep=lambda _s: None, max_retries=0
            )
        return OpenRouterClient(
            model, api_key="k" * 10, transport=self.or_transport, sleep=lambda _s: None, max_retries=0
        )


def build(tmp_path, monkeypatch, harness):
    monkeypatch.setattr(
        "freeagent.platform.orchestrator.available_providers",
        lambda **kwargs: {"openrouter", "google"},
    )
    return Orchestrator(
        ProjectWorkspace(tmp_path / "proj"),
        catalog=catalog(),
        limits=Limits(max_requests=8, max_concurrency=1, max_seconds=30, max_steps_per_task=2),
        client_factory=harness.factory,
        planner=TemplatePlanner(
            registry=builtin_registry(), include_research=False, include_security=False
        ),
        recovery=RecoveryPolicy(max_attempts=1, max_escalations=0),
        use_catalog_cache=False,
        quota=harness.quota,
        health=harness.health,
    )


def test_health_records_every_attempt_and_its_outcome(tmp_path, monkeypatch):
    harness = Harness(
        tmp_path,
        lambda _p: (_ for _ in ()).throw(OpenRouterHTTPError(429, "rate limited")),
        lambda _p: ok_response(GEMINI_MODEL),
        ProviderHealth(failure_threshold=5),
    )
    orchestrator = build(tmp_path, monkeypatch, harness)
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    report = asyncio.run(orchestrator.execute("say hi", tasks=[task]))

    assert report.ok
    snap = harness.health.snapshot()
    assert snap["openrouter"]["attempts_today"] == 1
    assert snap["openrouter"]["failed_today"] == 1
    assert snap["openrouter"]["last_error_kind"] == "rate_limited"
    assert snap["google"]["attempts_today"] == 1
    assert snap["google"]["ok_today"] == 1
    assert snap["google"]["last_success_at"] is not None
    assert harness.quota.used == 2


def test_second_run_avoids_the_broken_provider(tmp_path, monkeypatch):
    harness = Harness(
        tmp_path,
        lambda _p: (_ for _ in ()).throw(OpenRouterHTTPError(503, "down")),
        lambda _p: ok_response(GEMINI_MODEL),
        ProviderHealth(failure_threshold=1, cooldown_s=600),
    )
    orchestrator = build(tmp_path, monkeypatch, harness)

    first = asyncio.run(
        orchestrator.execute("hi", tasks=[Task.create("Say hi", "one line", "backend")])
    )
    assert first.ok
    assert harness.calls == [OR_MODEL, GEMINI_MODEL]
    assert harness.health.allows("openrouter") is False

    harness.calls.clear()
    second = asyncio.run(
        orchestrator.execute("hi", tasks=[Task.create("Say hi", "one line", "backend")])
    )
    assert second.ok
    # The open circuit keeps the second run off OpenRouter entirely.
    assert harness.calls == [GEMINI_MODEL]


def test_attach_health_ignores_clients_without_observers():
    class Scripted:
        def chat(self, messages, tools=None):
            raise AssertionError("not called")

    health = ProviderHealth()
    assert attach_health(Scripted(), health) is False
    assert health.snapshot()["openrouter"]["attempts_today"] == 0


# --- diagnostics -----------------------------------------------------------

def test_providers_endpoint_reports_health_without_secrets(server, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-super-secret-value")
    health = server.app.state.services.runs.health
    health.record("openrouter", ok=False, error_kind="upstream_error", detail="boom")

    response = server.get("/api/models/providers")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["providers"]["openrouter"]["attempts_today"] >= 1
    assert data["providers"]["openrouter"]["last_error_kind"] == "upstream_error"
    assert "sk-or-super-secret-value" not in response.text
    assert "policy" in data


def test_doctor_prints_provider_health_without_keys(monkeypatch, capsys):
    from freeagent import cli

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-super-secret-value")
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    code = cli.main(["doctor"])
    out = capsys.readouterr().out
    assert code == 0
    assert "provider limits and health" in out
    assert "openrouter" in out and "source=official" in out
    assert "sk-or-super-secret-value" not in out

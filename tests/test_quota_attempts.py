"""Daily quota must follow the provider: every HTTP attempt counts once."""

from __future__ import annotations

import asyncio

import pytest

from freeagent.ai.journal import AIJournal, attach_journal
from freeagent.mini.client import OpenRouterClient, OpenRouterHTTPError
from freeagent.platform import (
    Limits,
    ModelCatalog,
    ModelInfo,
    Orchestrator,
    ProjectWorkspace,
    RecoveryPolicy,
    TemplatePlanner,
    builtin_registry,
)
from freeagent.platform.quota import DailyQuota
from freeagent.platform.resources import ResourceManager, attach_attempt_meter
from freeagent.platform.task import Task

MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
CATALOG = ModelCatalog([ModelInfo(MODEL, 128000, True)])
QUOTA_BODY = '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}'


def ok_response() -> dict:
    return {
        "model": MODEL,
        "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "cost": 0},
    }


def rate_limited() -> OpenRouterHTTPError:
    return OpenRouterHTTPError(429, '{"error":{"message":"Rate limited, slow down"}}')


def quota(tmp_path) -> DailyQuota:
    return DailyQuota(tmp_path / "quota.json")


def make_client(transport, *, retries: int = 2) -> OpenRouterClient:
    return OpenRouterClient(
        model=MODEL,
        api_key="k" * 10,
        transport=transport,
        sleep=lambda _s: None,
        max_retries=retries,
    )


def metered(transport, q: DailyQuota, *, retries: int = 2) -> OpenRouterClient:
    client = make_client(transport, retries=retries)
    assert attach_attempt_meter(client, q.consume) is True
    return client


# --- client-level accounting ----------------------------------------------

def test_a_successful_request_costs_one(tmp_path):
    q = quota(tmp_path)
    metered(lambda _p: ok_response(), q).chat([{"role": "user", "content": "hi"}])
    assert q.used == 1


def test_a_429_and_the_retry_both_count(tmp_path):
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) == 1:
            raise rate_limited()
        return ok_response()

    q = quota(tmp_path)
    metered(transport, q).chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 2
    assert q.used == 2


def test_three_attempts_count_three_times(tmp_path):
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) < 3:
            raise rate_limited()
        return ok_response()

    q = quota(tmp_path)
    metered(transport, q, retries=3).chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 3
    assert q.used == 3


def test_an_exhausted_quota_429_is_not_retried(tmp_path):
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        raise OpenRouterHTTPError(429, QUOTA_BODY)

    q = quota(tmp_path)
    client = metered(transport, q, retries=3)
    with pytest.raises(OpenRouterHTTPError):
        client.chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 1
    assert q.used == 1


def test_a_failed_chat_is_counted_even_without_a_retry(tmp_path):
    def transport(_payload):
        raise OpenRouterHTTPError(500, "upstream down")

    q = quota(tmp_path)
    with pytest.raises(OpenRouterHTTPError):
        metered(transport, q, retries=0).chat([{"role": "user", "content": "hi"}])
    assert q.used == 1


def test_network_errors_and_their_retries_are_counted(tmp_path):
    from freeagent.ai.client import ProviderError

    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        raise ProviderError("network error: connection refused")

    q = quota(tmp_path)
    with pytest.raises(ProviderError):
        metered(transport, q, retries=1).chat([{"role": "user", "content": "hi"}])
    assert len(calls) == 2
    assert q.used == 2


def test_record_request_alone_no_longer_touches_the_daily_quota(tmp_path):
    q = quota(tmp_path)
    resources = ResourceManager(Limits(), quota=q)
    resources.record_request(cost_usd=0.0)
    assert q.used == 0
    assert resources.requests == 1

    resources.record_attempt()
    assert q.used == 1
    assert resources.attempts == 1


def test_journal_and_meter_together_count_the_attempt_once(tmp_path):
    q = quota(tmp_path)
    journal = AIJournal(tmp_path / "ai" / "journal.db")
    client = metered(lambda _p: ok_response(), q)
    attach_journal(
        client, journal, run_id="r-1", task_id="t-1", agent="backend", role="backend", model=MODEL
    )
    client.chat([{"role": "user", "content": "hi"}])
    assert q.used == 1
    assert len(journal.entries(run_id="r-1")) == 1
    journal.close()


# --- runtime ---------------------------------------------------------------

def build_orchestrator(tmp_path, factory, q, **kwargs):
    return Orchestrator(
        ProjectWorkspace(tmp_path / "proj"),
        catalog=CATALOG,
        limits=Limits(max_requests=4, max_concurrency=1, max_seconds=30, max_steps_per_task=2),
        client_factory=factory,
        planner=TemplatePlanner(
            registry=builtin_registry(), include_research=False, include_security=False
        ),
        recovery=RecoveryPolicy(max_attempts=1),
        use_catalog_cache=False,
        quota=q,
        **kwargs,
    )


def test_runtime_counts_retries_but_keeps_the_chat_request_budget(tmp_path):
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) == 1:
            raise rate_limited()
        return ok_response()

    q = quota(tmp_path)
    orchestrator = build_orchestrator(tmp_path, lambda _model: make_client(transport), q)
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    report = asyncio.run(orchestrator.execute("say hi", tasks=[task]))

    assert report.ok
    assert len(calls) == 2
    assert q.used == 2
    assert report.requests == 1
    assert orchestrator.resources.attempts == 2


def test_runtime_stops_retrying_an_exhausted_quota(tmp_path):
    calls: list[dict] = []
    clients: list[OpenRouterClient] = []

    def transport(payload):
        calls.append(payload)
        raise OpenRouterHTTPError(429, QUOTA_BODY)

    def factory(_model):
        client = make_client(transport, retries=3)
        clients.append(client)
        return client

    q = quota(tmp_path)
    orchestrator = build_orchestrator(tmp_path, factory, q)
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    report = asyncio.run(orchestrator.execute("say hi", tasks=[task]))

    assert report.ok is False
    # One HTTP attempt per chat: the client does not retry an exhausted quota.
    assert len(calls) == len(clients) >= 1
    assert q.used == len(calls)


def test_scripted_clients_still_cost_one_unit_per_chat(tmp_path):
    from tests.conftest import build_factory

    q = quota(tmp_path)
    factory = build_factory(lambda role, step, messages: ("final", "done"))
    orchestrator = build_orchestrator(tmp_path, factory, q)
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    report = asyncio.run(orchestrator.execute("say hi", tasks=[task]))

    assert report.ok
    assert q.used == 1
    assert orchestrator.resources.attempts == 1


# --- chat endpoint ---------------------------------------------------------

def test_chat_endpoint_counts_every_attempt(server_factory, monkeypatch, tmp_path):
    from freeagent.server import api_chat

    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) == 1:
            raise rate_limited()
        return ok_response()

    monkeypatch.setattr(api_chat, "default_client_factory", lambda _model: make_client(transport))
    client = server_factory(None)

    response = client.post("/api/chat", json={"message": "Привет"})
    assert response.status_code == 200, response.text
    assert len(calls) == 2
    assert client.get("/api/models/budget").json()["daily"]["used"] == 2


def test_chat_endpoint_stops_at_an_exhausted_quota(server_factory, monkeypatch):
    from freeagent.server import api_chat

    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        raise OpenRouterHTTPError(429, QUOTA_BODY)

    monkeypatch.setattr(
        api_chat, "default_client_factory", lambda _model: make_client(transport, retries=3)
    )
    client = server_factory(None)

    response = client.post("/api/chat", json={"message": "Привет"})
    assert response.status_code == 502
    assert len(calls) == 1
    assert client.get("/api/models/budget").json()["daily"]["used"] == 1

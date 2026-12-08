"""AI request journal: one row per model attempt, retries included, secrets excluded."""

from __future__ import annotations

import asyncio
import json

import pytest

from freeagent.ai.journal import AIJournal, attach_journal, provider_for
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
from freeagent.platform.task import Task

MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
CATALOG = ModelCatalog([ModelInfo(MODEL, 128_000, True)])


def ok_response(text: str = "done", *, tokens: tuple[int, int] = (10, 5)) -> dict:
    return {
        "model": MODEL,
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "cost": 0.0},
    }


def make_client(transport, *, retries: int = 2) -> OpenRouterClient:
    return OpenRouterClient(
        model=MODEL,
        api_key="k" * 10,
        transport=transport,
        sleep=lambda _s: None,
        max_retries=retries,
    )


# --- journal storage -------------------------------------------------------

def test_journal_records_every_field(tmp_path):
    journal = AIJournal(tmp_path / "ai" / "journal.db", clock=lambda: 1_800_000_000.5)
    assert journal.record(
        run_id="run-1",
        task_id="task-1",
        agent="backend",
        role="backend",
        provider="openrouter",
        model=MODEL,
        response_model="nvidia/actual:free",
        attempt=2,
        ok=True,
        http_status=200,
        prompt_tokens=120,
        completion_tokens=40,
        cost_usd=0.0,
        latency_ms=321.5,
    )
    [row] = journal.entries(run_id="run-1")
    assert row["created_at"].startswith("2027-01-15T08:00:00")
    assert (row["run_id"], row["task_id"], row["agent"], row["role"]) == ("run-1", "task-1", "backend", "backend")
    assert row["provider"] == "openrouter"
    assert row["model"] == MODEL
    assert row["response_model"] == "nvidia/actual:free"
    assert row["attempt"] == 2
    assert row["status"] == "ok"
    assert row["http_status"] == 200
    assert (row["prompt_tokens"], row["completion_tokens"]) == (120, 40)
    assert row["cost_usd"] == 0.0
    assert row["latency_ms"] == 321.5
    assert row["error_kind"] is None
    journal.close()


def test_journal_records_errors_and_redacts_secrets(tmp_path, monkeypatch):
    secret = "sk-or-v1-supersecretvalue123456"
    password = "admin-password-987654"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    monkeypatch.setenv("FREEAGENT_ADMIN_PASSWORD", password)
    journal = AIJournal(tmp_path / "journal.db")
    journal.record(
        run_id="run-2",
        task_id="task-2",
        provider="openrouter",
        model=MODEL,
        ok=False,
        http_status=429,
        error_kind="quota_exhausted",
        error_detail=f"HTTP 429: key {secret} and password {password} hit the free daily limit",
    )
    [row] = journal.entries(run_id="run-2")
    assert row["status"] == "error"
    assert row["error_kind"] == "quota_exhausted"
    assert secret not in json.dumps(row)
    assert password not in json.dumps(row)
    assert "***redacted***" in row["error_detail"]

    for path in tmp_path.glob("journal.db*"):
        blob = path.read_bytes()
        assert secret.encode() not in blob
        assert password.encode() not in blob
    journal.close()


def test_journal_summary_aggregates_attempts(tmp_path):
    journal = AIJournal(tmp_path / "journal.db")
    for attempt, ok in ((1, False), (2, True), (1, True)):
        journal.record(
            provider="openrouter",
            model=MODEL,
            attempt=attempt,
            ok=ok,
            prompt_tokens=10,
            completion_tokens=5,
            error_kind=None if ok else "rate_limited",
        )
    summary = journal.summary()
    assert summary["attempts"] == 3
    assert summary["ok"] == 2
    assert summary["errors"] == 1
    assert summary["prompt_tokens"] == 30
    assert summary["completion_tokens"] == 15
    assert summary["by_model"][0]["model"] == MODEL
    journal.close()


def test_journal_persists_across_reopen(tmp_path):
    path = tmp_path / "ai" / "journal.db"
    first = AIJournal(path)
    first.record(provider="openrouter", model=MODEL, ok=True)
    first.close()

    second = AIJournal(path)
    assert len(second.entries()) == 1
    second.close()


def test_attach_journal_ignores_clients_without_observers(tmp_path):
    class Plain:
        def chat(self, messages, tools=None):  # pragma: no cover - never called
            raise AssertionError

    journal = AIJournal(tmp_path / "journal.db")
    assert attach_journal(Plain(), journal, model=MODEL) is False
    assert journal.entries() == []
    journal.close()


def test_provider_for_falls_back_to_the_first_segment():
    assert provider_for("openrouter/openrouter/free") == "openrouter"
    assert provider_for("nvidia/some-model:free") == "nvidia"
    assert provider_for("") == "unknown"


# --- every attempt reaches the journal -------------------------------------

def test_client_journals_each_retry_attempt(tmp_path):
    journal = AIJournal(tmp_path / "journal.db")
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) < 3:
            raise OpenRouterHTTPError(429, "rate limited")
        return ok_response()

    client = make_client(transport)
    assert attach_journal(client, journal, run_id="run-3", task_id="task-3", agent="qa", role="qa") is True
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.message["content"] == "done"

    rows = journal.entries(run_id="run-3")
    assert [r["attempt"] for r in rows] == [3, 2, 1]  # newest first
    assert [r["status"] for r in rows] == ["ok", "error", "error"]
    assert [r["http_status"] for r in rows] == [200, 429, 429]
    assert rows[0]["prompt_tokens"] == 10 and rows[0]["completion_tokens"] == 5
    assert rows[1]["error_kind"] == "rate_limited"
    assert len(calls) == 3  # retry behaviour is unchanged
    journal.close()


def test_client_journals_the_final_failure(tmp_path):
    journal = AIJournal(tmp_path / "journal.db")

    def transport(payload):
        raise OpenRouterHTTPError(
            429, '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}'
        )

    client = make_client(transport, retries=1)
    attach_journal(client, journal, run_id="run-4")
    with pytest.raises(OpenRouterHTTPError):
        client.chat([{"role": "user", "content": "hi"}])

    rows = journal.entries(run_id="run-4")
    # An exhausted daily quota is not retried, but the single attempt is recorded.
    assert len(rows) == 1
    assert {r["error_kind"] for r in rows} == {"quota_exhausted"}
    assert all(r["status"] == "error" for r in rows)
    journal.close()


def test_observer_failure_never_breaks_a_request(tmp_path):
    client = make_client(lambda payload: ok_response())

    def broken(event):
        raise RuntimeError("observer exploded")

    client.add_observer(broken)
    assert client.chat([{"role": "user", "content": "hi"}]).message["content"] == "done"


# --- runtime wiring --------------------------------------------------------

def test_runtime_journals_a_real_agent_step(tmp_path):
    journal = AIJournal(tmp_path / "journal.db")

    def transport(payload):
        return ok_response("all good")

    def factory(model):
        return make_client(transport)

    project = ProjectWorkspace(tmp_path / "proj")
    orchestrator = Orchestrator(
        project,
        catalog=CATALOG,
        limits=Limits(max_requests=4, max_concurrency=1, max_seconds=30, max_steps_per_task=2),
        client_factory=factory,
        planner=TemplatePlanner(registry=builtin_registry(), include_research=False, include_security=False),
        recovery=RecoveryPolicy(max_attempts=1),
        use_catalog_cache=False,
        journal=journal,
        run_id="run-live-1",
    )
    task = Task.create("Say hi", "Reply with one short sentence", "backend")
    report = asyncio.run(orchestrator.execute("say hi", tasks=[task]))
    assert report.ok

    [row] = journal.entries(run_id="run-live-1")
    assert row["task_id"] == task.id
    assert row["agent"] == "backend"
    assert row["role"] == "backend"
    assert row["provider"] == "openrouter"
    assert row["model"] == MODEL
    assert row["attempt"] == 1
    assert row["status"] == "ok"
    assert row["http_status"] == 200
    assert row["latency_ms"] is not None
    journal.close()


# --- chat wiring -----------------------------------------------------------

def test_chat_endpoint_journals_its_attempt(server_factory, monkeypatch):
    client = server_factory()  # no scripted factory: use the real client

    def factory(model):
        return make_client(lambda payload: ok_response("Привет!"))

    monkeypatch.setattr("freeagent.server.api_chat.default_client_factory", factory)
    response = client.post("/api/chat", json={"message": "Привет"})
    assert response.status_code == 200, response.text
    assert response.json()["reply"] == "Привет!"

    journal = client.app.state.services.runs.journal
    [row] = journal.entries()
    assert row["task_id"] == "chat"
    assert row["agent"] == "chat"
    assert row["run_id"] is None
    assert row["provider"] == "openrouter"
    assert row["status"] == "ok"
    assert row["prompt_tokens"] == 10

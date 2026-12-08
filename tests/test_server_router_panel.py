"""Stage 8: AI Router control panel API (providers, stats, history, settings)."""

from __future__ import annotations

import time

import pytest

from freeagent.ai.catalog import UnifiedCatalog
from freeagent.platform import ModelCatalog, ModelInfo
from tests.conftest import make_project

PANEL_MODELS = ModelCatalog(
    [
        ModelInfo("nvidia/or-big:free", 1_000_000, True, provider="openrouter"),
        ModelInfo("gemini/gemini-2.5-flash", 1_000_000, True, provider="google"),
    ]
)


def svc_of(client):
    return client.app.state.services


@pytest.fixture
def fixed_catalog(monkeypatch):
    monkeypatch.setattr(
        "freeagent.server.api_models.ModelCatalog.load_platform",
        classmethod(lambda cls, *args, **kwargs: PANEL_MODELS),
    )
    monkeypatch.setattr(
        "freeagent.server.api_models.available_providers",
        lambda **kwargs: {"openrouter", "google"},
    )


def test_admin_endpoints_require_auth(server_factory):
    client = server_factory(login=False)
    for path in ("/api/models/providers", "/api/models/stats", "/api/models/history", "/api/models/weights"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/models/refresh").status_code == 401
    assert client.put("/api/settings", json={"theme": "dark"}).status_code == 401


def test_provider_panel_lists_every_provider(server):
    data = server.get("/api/models/providers").json()
    assert {"openrouter", "google", "groq", "cerebras", "mistral", "ollama"} <= set(data["providers"])
    row = data["providers"]["openrouter"]
    for key in (
        "attempts_today",
        "daily_limit",
        "remaining",
        "limit_source",
        "circuit_open",
        "cooldown_remaining_s",
        "last_success_at",
        "last_error_kind",
        "latency_ms_avg",
    ):
        assert key in row, key
    assert data["policy"] == "free-only"
    assert data["providers"]["openrouter"]["ready"] is True


def test_stats_count_attempts_latency_and_failovers(server):
    journal = svc_of(server).runs.journal
    journal.record(
        provider="openrouter",
        model="nvidia/or-big:free",
        ok=False,
        latency_ms=900,
        error_kind="rate_limited",
        run_id="run-1",
        task_id="task-1",
    )
    journal.record(
        provider="google", model="gemini/gemini-2.5-flash", ok=True, latency_ms=120, run_id="run-1", task_id="task-1"
    )
    journal.record(
        provider="google", model="gemini/gemini-2.5-flash", ok=True, latency_ms=80, run_id="run-2", task_id="task-2"
    )

    stats = server.get("/api/models/stats", params={"hours": 24}).json()
    assert stats["attempts"] == 3
    assert stats["ok"] == 2
    assert stats["failed"] == 1
    assert stats["success_rate"] == pytest.approx(2 / 3, abs=1e-3)
    assert stats["failovers"] == 1
    assert stats["by_provider"]["openrouter"]["failed"] == 1
    assert stats["by_provider"]["google"]["ok"] == 2
    assert stats["error_kinds"] == {"rate_limited": 1}
    assert stats["latency_ms"]["p50"] is not None
    assert stats["by_model"][0]["model"] == "gemini/gemini-2.5-flash"

    empty = server.get("/api/models/stats", params={"hours": 1}).json()
    assert empty["attempts"] >= 3  # same window in a fast test


def test_stats_reject_a_bad_window(server):
    assert server.get("/api/models/stats", params={"hours": -5}).status_code == 422
    assert server.get("/api/models/stats", params={"hours": 99999}).status_code == 422


def test_history_reports_task_model_reason_and_result(server_factory):
    def script(role, step, messages):
        return ("final", f"{role} done")

    client = server_factory(script)
    project_id = make_project(client)
    run_id = client.post(f"/api/projects/{project_id}/runs", json={"goal": "say hello"}).json()["run_id"]
    for _ in range(400):
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] not in ("queued", "running", "stopping"):
            break
        time.sleep(0.05)

    history = client.get("/api/models/history", params={"limit": 20}).json()["history"]
    assert history, "the run must record at least one model choice"
    item = history[0]
    assert item["run_id"] == run_id
    assert item["project_id"] == project_id
    assert item["model"]
    assert item["reason"], "the router must explain its choice"
    assert item["kind"] in ("chat", "coding", "analysis", "planning", "review")
    assert isinstance(item["ok"], bool)
    assert item["ok"] is (run["status"] == "done")


def test_history_limit_is_validated(server):
    assert server.get("/api/models/history", params={"limit": 0}).status_code == 422
    assert server.get("/api/models/history", params={"limit": 500}).status_code == 422


def test_provider_limits_are_validated_and_applied(server):
    for body in (
        {"provider_limits": {"nope": 5}},
        {"provider_limits": {"google": -1}},
        {"provider_limits": {"google": 100001}},
        {"provider_limits": {"openrouter": 0}},
    ):
        assert server.put("/api/settings", json=body).status_code == 400, body

    response = server.put("/api/settings", json={"provider_limits": {"google": 7, "openrouter": 50}})
    assert response.status_code == 200, response.text
    settings = response.json()["settings"]
    assert settings["provider_limits"]["google"] == 7
    health = svc_of(server).runs.health
    assert health.limits_config()["google"] == 7
    assert health.limits_config()["openrouter"] == 50
    assert svc_of(server).runs.quota.limit == 50


def test_circuit_settings_are_validated_and_applied(server):
    for body in (
        {"circuit": {"failure_threshold": 0}},
        {"circuit": {"failure_threshold": 21}},
        {"circuit": {"cooldown_s": 1}},
        {"circuit": {"cooldown_s": 30, "max_cooldown_s": 10}},
        {"circuit": {"mystery": 1}},
    ):
        assert server.put("/api/settings", json=body).status_code == 400, body

    response = server.put(
        "/api/settings", json={"circuit": {"failure_threshold": 5, "cooldown_s": 30, "max_cooldown_s": 120}}
    )
    assert response.status_code == 200, response.text
    circuit = svc_of(server).runs.health.circuit_config()
    assert circuit == {"failure_threshold": 5, "cooldown_s": 30.0, "max_cooldown_s": 120.0}


def test_weights_are_validated_and_change_the_choice(server, fixed_catalog):
    for body in (
        {"ai_weights": {"kinds": {"poetry": {}}}},
        {"ai_weights": {"kinds": {"coding": {"context": 9}}}},
        {"ai_weights": {"providers": {"coding": {"groq": 99}}}},
        {"ai_weights": {"kinds": {"coding": {"unknown": 1}}}},
    ):
        assert server.put("/api/settings", json=body).status_code == 400, body

    before = server.get("/api/models/select", params={"role": "backend"}).json()
    assert before["chosen"] == "nvidia/or-big:free"

    response = server.put(
        "/api/settings",
        json={"ai_weights": {"kinds": {"coding": {"context": 0.0}}, "providers": {"coding": {"google": 10}}}},
    )
    assert response.status_code == 200, response.text
    after = server.get("/api/models/select", params={"role": "backend"}).json()
    assert after["chosen"] == "gemini/gemini-2.5-flash"
    assert after["weights_override"] is True

    server.put("/api/settings", json={"ai_weights": {"kinds": {}, "providers": {}}})
    reset = server.get("/api/models/select", params={"role": "backend"}).json()
    assert reset["chosen"] == "nvidia/or-big:free"


def test_weights_endpoint_reports_effective_values(server):
    data = server.get("/api/models/weights").json()
    assert set(data["kinds"]) == {"chat", "coding", "analysis", "planning", "review"}
    assert data["defaults"]["kinds"]["analysis"]["context"] == 1.2
    assert "groq" in data["defaults"]["providers"]["coding"]


def test_catalog_refresh_respects_the_setting(server, monkeypatch):
    monkeypatch.setattr(
        "freeagent.server.api_models.UnifiedCatalog.load",
        classmethod(lambda cls, *args, **kwargs: UnifiedCatalog()),
    )
    server.put("/api/settings", json={"allow_catalog_fetch": False})
    blocked = server.post("/api/models/refresh")
    assert blocked.status_code == 400
    assert "disabled" in blocked.json()["detail"]

    server.put("/api/settings", json={"allow_catalog_fetch": True})
    response = server.post("/api/models/refresh")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["models"] == 0
    assert "providers" in body and "source" in body


def test_project_pin_roundtrip(server):
    project_id = make_project(server)
    model = "nvidia/nemotron-3-ultra-550b-a55b:free"

    response = server.put(f"/api/projects/{project_id}/model", json={"model": model})
    assert response.status_code == 200, response.text
    assert response.json()["model_pin"] == model
    project = server.get(f"/api/projects/{project_id}").json()["project"]
    assert project["config"]["model_pin"] == model
    assert svc_of(server).runs._project_pin(project_id) == model

    cleared = server.delete(f"/api/projects/{project_id}/model")
    assert cleared.status_code == 200
    assert cleared.json()["model_pin"] is None
    assert svc_of(server).runs._project_pin(project_id) is None


def test_project_pin_rejects_bad_models(server):
    project_id = make_project(server)
    assert server.put(f"/api/projects/{project_id}/model", json={"model": "openai/gpt-4o"}).status_code == 400
    unconfigured = server.put(
        f"/api/projects/{project_id}/model", json={"model": "gemini/gemini-2.5-flash"}
    )
    assert unconfigured.status_code == 400
    assert "not configured" in unconfigured.json()["detail"]
    not_free = server.put(f"/api/projects/{project_id}/model", json={"model": "openai/gpt-4o-mini"})
    assert not_free.status_code == 400


def test_project_pin_wins_over_the_global_pin(server):
    project_id = make_project(server)
    server.put("/api/settings", json={"model_pin": "google/gemma-4-31b-it:free"})
    server.put(f"/api/projects/{project_id}/model", json={"model": "nvidia/nemotron-3-ultra-550b-a55b:free"})
    runs = svc_of(server).runs
    assert runs._project_pin(project_id) == "nvidia/nemotron-3-ultra-550b-a55b:free"
    server.delete(f"/api/projects/{project_id}/model")
    assert runs._project_pin(project_id) is None
    assert server.get("/api/settings").json()["settings"]["model_pin"] == "google/gemma-4-31b-it:free"
    server.put("/api/settings", json={"model_pin": None})


def test_saved_settings_survive_a_restart(server):
    svc = svc_of(server)
    server.put(
        "/api/settings",
        json={
            "provider_limits": {"groq": 11, "openrouter": 50},
            "circuit": {"failure_threshold": 4, "cooldown_s": 20, "max_cooldown_s": 40},
        },
    )
    from freeagent.server.jobs import RunManager

    fresh = RunManager(svc.db, svc.config, svc.projects)
    assert fresh.health.limits_config()["groq"] == 11
    assert fresh.health.circuit_config()["failure_threshold"] == 4
    assert fresh.quota.limit == 50


def test_panel_endpoints_never_leak_secrets(server, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-panel-secret-value")
    for path in ("/api/settings", "/api/models", "/api/models/providers", "/api/models/weights"):
        response = server.get(path)
        assert response.status_code == 200, path
        assert "sk-or-panel-secret-value" not in response.text, path

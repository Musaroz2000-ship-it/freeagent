"""Free-model policy, budget reporting and settings validation."""

from __future__ import annotations

from tests.conftest import make_project


def test_model_catalog_is_free_only(server):
    data = server.get("/api/models").json()
    assert data["policy"] == "free-only"
    assert data["models"], "a bundled fallback must always be present"
    for model in data["models"]:
        assert model["id"].endswith(":free") or model["id"] in ("openrouter/free",)


def test_paid_model_pin_is_rejected(server):
    response = server.put("/api/settings", json={"model_pin": "openai/gpt-4o"})
    assert response.status_code == 400
    assert "not free" in response.json()["detail"].lower()


def test_free_model_pin_is_accepted(server):
    response = server.put("/api/settings", json={"model_pin": "nvidia/nemotron-3-ultra-550b-a55b:free"})
    assert response.status_code == 200
    assert response.json()["settings"]["model_pin"].endswith(":free")
    server.put("/api/settings", json={"model_pin": None})


def test_settings_validation(server):
    assert server.put("/api/settings", json={"github_mode": "admin"}).status_code == 400
    assert server.put("/api/settings", json={"theme": "neon"}).status_code == 400
    assert server.put("/api/settings", json={"github_mode": "write", "theme": "light"}).status_code == 200


def test_budget_and_usage_are_reported(server):
    budget = server.get("/api/models/budget").json()
    assert budget["limits"]["max_requests_per_run"] > 0
    usage = server.get("/api/usage").json()
    assert usage["today"]["runs"] == 0
    assert usage["max_global_runs"] >= 1


def test_usage_counts_after_a_run(server_factory):
    def script(role, step, messages):
        return ("final", f"{role} done")

    client = server_factory(script)
    project_id = make_project(client)
    run_id = client.post(f"/api/projects/{project_id}/runs", json={"goal": "tiny"}).json()["run_id"]
    import time

    for _ in range(400):
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] not in ("queued", "running", "stopping"):
            break
        time.sleep(0.05)
    usage = client.get("/api/usage").json()
    assert usage["today"]["runs"] == 1
    assert usage["today"]["requests"] == run["requests"]
    stats = client.get(f"/api/projects/{project_id}/stats").json()
    assert stats["runs"] == 1


def test_agents_endpoint_lists_ten_roles_with_permissions(server):
    agents = server.get("/api/agents").json()["agents"]
    assert len(agents) == 10
    names = {agent["name"] for agent in agents}
    assert {"lead", "backend", "frontend", "mobile", "game", "design", "research", "qa", "security", "devops"} <= names
    for agent in agents:
        assert agent["tools"], agent["name"]
        assert "can_write" in agent["permissions"]
        assert agent["metrics"]["tasks"] == 0

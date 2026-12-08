"""End-to-end runs through the API: streaming, stop, resume, budgets, recovery.

The model transport is scripted (no network, no quota). The orchestrator,
executor, workspace, verification and persistence are the real code.
"""

from __future__ import annotations

import json
import time

import pytest

from tests.conftest import build_factory, make_project


def plan_script(role, step, messages):
    if step == 0:
        if role == "research":
            return ("tool", "write_file", {"path": "research.md", "content": "# plan"})
        if role == "backend":
            return ("tool", "write_file", {"path": "app.py", "content": "print('hi')\n"})
        if role == "design":
            return ("tool", "write_file", {"path": "design.md", "content": "# ui"})
        if role == "qa":
            return ("tool", "run_command", {"command": "python -c \"print('qa ok')\""})
    return ("final", f"{role} finished")


def fail_script(role, step, messages):
    """Every agent errors and writes nothing: the run must fail and block dependents."""
    return ("raise", f"{role} exploded")


def slow_script(role, step, messages):
    time.sleep(0.35)
    return plan_script(role, step, messages)


def wait_run(client, run_id, timeout=60.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] not in ("queued", "running", "stopping"):
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def start_run(client, project_id, goal="build a small python app"):
    response = client.post(f"/api/projects/{project_id}/runs", json={"goal": goal})
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def test_full_run_produces_files_report_and_messages(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)

    run = wait_run(client, run_id)
    assert run["status"] == "done", run
    assert run["requests"] > 0
    report = run["report"]
    assert report["ok"] is True
    assert {result["agent"] for result in report["results"]} >= {"backend", "qa"}

    files = {item["name"] for item in client.get(f"/api/projects/{project_id}/tree").json()["tree"]}
    assert {"research.md", "app.py"} <= files

    messages = client.get(f"/api/projects/{project_id}/messages").json()["messages"]
    assert messages[0]["role"] == "user"
    assert messages[-1]["role"] == "assistant"
    assert "Project delivered" in messages[-1]["body"]


def test_events_are_recorded_and_streamed(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    wait_run(client, run_id)

    events = client.get(f"/api/runs/{run_id}/log").json()
    kinds = {event["kind"] for event in events}
    assert {"plan", "task_started", "task_finished", "run_finished"} <= kinds
    plan = next(event for event in events if event["kind"] == "plan")
    assert len(plan["tasks"]) >= 2

    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        body = "".join(response.iter_text())
    assert body.startswith("id: "), "SSE frames must carry ids"
    assert '"kind": "plan"' in body
    assert '"kind": "run_finished"' in body


def test_runs_are_isolated_between_projects(server_factory):
    client = server_factory(plan_script)
    first = make_project(client, name="First")
    second = make_project(client, name="Second")
    run_a = start_run(client, first)
    wait_run(client, run_a)
    assert client.get(f"/api/projects/{first}/file", params={"path": "app.py"}).status_code == 200
    assert client.get(f"/api/projects/{second}/file", params={"path": "app.py"}).status_code == 404
    assert client.get(f"/api/projects/{second}/tree").json()["tree"] == []


def test_failed_task_blocks_dependents(server_factory):
    client = server_factory(fail_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    run = wait_run(client, run_id)
    assert run["status"] == "failed"
    report = run["report"]
    assert report["ok"] is False
    blocked = [task for task in report["tasks"] if task["status"] == "blocked"]
    assert blocked, report["tasks"]
    assert run["error"] or any(not result["ok"] for result in report["results"])


def test_stop_cancels_a_running_run(server_factory):
    client = server_factory(slow_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    time.sleep(0.2)
    stopped = client.post(f"/api/runs/{run_id}/stop").json()
    assert stopped["ok"] is True
    run = wait_run(client, run_id)
    assert run["status"] in ("stopped", "done"), run


def test_resume_does_not_redo_completed_work(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    first = wait_run(client, run_id)
    assert first["status"] == "done"

    response = client.post(f"/api/projects/{project_id}/resume", json={})
    assert response.status_code == 202
    second = wait_run(client, response.json()["run_id"])
    assert second["status"] == "done"
    assert second["requests"] == 0, "resume must skip finished tasks"


def test_retry_endpoint_starts_a_new_run(server_factory):
    client = server_factory(fail_script)
    project_id = make_project(client)
    wait_run(client, start_run(client, project_id))
    response = client.post(f"/api/projects/{project_id}/retry", json={})
    assert response.status_code == 202
    run = wait_run(client, response.json()["run_id"])
    assert run["status"] in ("failed", "done")


def test_run_without_goal_is_rejected(server):
    project_id = make_project(server, goal="")
    response = server.post(f"/api/projects/{project_id}/runs", json={})
    assert response.status_code == 400


def test_second_run_on_same_project_is_rejected_while_active(server_factory):
    client = server_factory(slow_script)
    project_id = make_project(client)
    start_run(client, project_id)
    conflict = client.post(f"/api/projects/{project_id}/runs", json={"goal": "again"})
    assert conflict.status_code == 409


def test_request_budget_stops_the_run(server_factory):
    client = server_factory(plan_script, max_requests_per_run=2)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    run = wait_run(client, run_id)
    assert run["status"] == "failed"
    assert run["requests"] <= 3
    assert run["error"], "budget exhaustion must be reported"


def test_concurrent_projects_run_independently(server_factory):
    client = server_factory(plan_script, max_global_runs=2)
    first = make_project(client, name="Concurrent A")
    second = make_project(client, name="Concurrent B")
    run_a = start_run(client, first)
    run_b = start_run(client, second)
    assert wait_run(client, run_a)["status"] == "done"
    assert wait_run(client, run_b)["status"] == "done"
    assert client.get(f"/api/projects/{first}/file", params={"path": "app.py"}).status_code == 200
    assert client.get(f"/api/projects/{second}/file", params={"path": "app.py"}).status_code == 200


def test_interrupted_runs_are_marked_on_restart(tmp_path):
    from fastapi.testclient import TestClient

    from freeagent.server.app import create_app
    from freeagent.server.config import ServerConfig

    config = ServerConfig(data_dir=tmp_path / "recover", admin_password="test-password-123")
    config.ensure_dirs()
    with TestClient(create_app(config)) as client:
        client.post("/api/auth/login", json={"username": "admin", "password": "test-password-123"})
        project_id = make_project(client)
        services = client.app.state.services
        run_id = "r-interrupted"
        services.db.execute(
            "INSERT INTO runs(id, project_id, goal, mode, status, created_at) VALUES(?,?,?,?,?,?)",
            (run_id, project_id, "half done", "build", "running", time.time()),
        )
    with TestClient(create_app(config)) as client:
        client.post("/api/auth/login", json={"username": "admin", "password": "test-password-123"})
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        assert run["status"] == "interrupted"
        assert "restarted" in (run["error"] or "")


def test_api_never_leaks_secrets(server_factory, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-super-secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_super_secret_value")
    client = server_factory(plan_script)
    project_id = make_project(client)
    run = wait_run(client, start_run(client, project_id))
    payload = json.dumps(
        {
            "run": run,
            "events": client.get(f"/api/runs/{run['id']}/log").json(),
            "settings": client.get("/api/settings").json(),
            "health": client.get("/api/health").json(),
        }
    )
    assert "sk-or-super-secret-value" not in payload
    assert "ghp_super_secret_value" not in payload


def test_agent_metrics_come_from_real_events(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    wait_run(client, start_run(client, project_id))
    agents = {agent["name"]: agent for agent in client.get("/api/agents").json()["agents"]}
    assert agents["backend"]["metrics"]["tasks"] >= 1
    assert agents["backend"]["metrics"]["ok"] >= 1
    assert agents["lead"]["metrics"]["tasks"] == 0 or agents["lead"]["metrics"]["success_rate"] is not None


def test_run_history_lists_runs_newest_first(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    first = start_run(client, project_id, goal="first task")
    wait_run(client, first)
    second = start_run(client, project_id, goal="second task")
    wait_run(client, second)

    runs = client.get(f"/api/projects/{project_id}/runs").json()["runs"]
    assert [run["id"] for run in runs] == [second, first]
    assert runs[0]["goal"] == "second task"
    assert runs[0]["status"] == "done"
    assert runs[0]["requests"] > 0
    assert runs[0]["active"] is False
    assert "report" not in runs[0], "list view stays small"


def test_run_log_is_readable_for_history_replay(server_factory):
    client = server_factory(plan_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    wait_run(client, run_id)
    log = client.get(f"/api/runs/{run_id}/log").json()
    assert len(log) >= 3
    assert log[0]["kind"] == "run_status" and log[0]["status"] == "running"
    kinds = [event["kind"] for event in log]
    assert "plan" in kinds
    assert kinds.index("plan") < kinds.index("task_started")


def test_quota_exhaustion_surfaces_a_friendly_error(server_factory):
    from freeagent.mini.client import OpenRouterHTTPError

    def quota_script(role, step, messages):
        raise OpenRouterHTTPError(429, '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}')

    client = server_factory(quota_script)
    project_id = make_project(client)
    run = wait_run(client, start_run(client, project_id))
    assert run["status"] == "failed"
    assert "free-model daily limit" in (run["error"] or "")
    assert run["cost_usd"] == 0
    events = client.get(f"/api/runs/{run['id']}/log").json()
    assert any(event["kind"] == "run_status" and event.get("error") for event in events)


def test_a_run_is_marked_running_while_it_works(server_factory):
    """The API must not report 'queued' for a run that is already executing."""
    client = server_factory(slow_script)
    project_id = make_project(client)
    run_id = start_run(client, project_id)

    seen_running = False
    deadline = time.time() + 20
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()["run"]
        if run["status"] == "running":
            assert run["started_at"] is not None
            seen_running = True
            break
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(0.02)
    assert seen_running, "the run never reported 'running'"
    wait_run(client, run_id)


def test_a_spent_budget_halts_the_run_with_an_explanation(server_factory):
    """Running out of requests must stop cleanly and say why, not look like a model bug."""
    client = server_factory(plan_script)
    project_id = make_project(client, max_requests=1, max_steps=4)
    run = wait_run(client, start_run(client, project_id))
    assert run["status"] == "failed"
    assert "request budget" in (run["error"] or "")
    assert run["report"]["halted"]

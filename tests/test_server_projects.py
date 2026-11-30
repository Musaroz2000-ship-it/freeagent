"""Project CRUD, ownership isolation and planning endpoints."""

from __future__ import annotations

import time

from tests.conftest import make_project


def test_create_list_get_project(server):
    project_id = make_project(server, name="Store", goal="build a store")
    listing = server.get("/api/projects").json()["projects"]
    assert [p["name"] for p in listing] == ["Store"]
    detail = server.get(f"/api/projects/{project_id}").json()["project"]
    assert detail["id"] == project_id
    assert detail["workspace"].endswith(project_id + "/workspace")


def test_invalid_project_name_is_rejected(server):
    response = server.post("/api/projects", json={"name": "bad/../name", "goal": ""})
    assert response.status_code == 400
    response = server.post("/api/projects", json={"name": "  ", "goal": ""})
    assert response.status_code in (400, 422)


def test_rename_and_delete_requires_confirmation(server):
    project_id = make_project(server, name="Old name")
    renamed = server.patch(f"/api/projects/{project_id}", json={"name": "New name"})
    assert renamed.json()["project"]["name"] == "New name"
    assert server.request("DELETE", f"/api/projects/{project_id}", json={"confirm": False}).status_code == 400
    assert server.request("DELETE", f"/api/projects/{project_id}", json={"confirm": True}).status_code == 200
    assert server.get(f"/api/projects/{project_id}").status_code == 404


def test_projects_are_isolated_between_users(server):
    project_id = make_project(server, name="Mine")
    services = server.app.state.services
    from freeagent.server.security import hash_password, token_digest

    services.db.execute(
        "INSERT INTO users(id, username, password_hash, created_at) VALUES(?,?,?,?)",
        ("u-other", "other", hash_password("other-password"), time.time()),
    )
    token = "other-user-session-token"
    services.db.execute(
        "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)",
        (token_digest(token), "u-other", time.time(), time.time() + 3600),
    )
    server.cookies.clear()
    headers = {"Authorization": f"Bearer {token}"}
    assert server.get(f"/api/projects/{project_id}", headers=headers).status_code == 404
    assert server.get("/api/projects", headers=headers).json()["projects"] == []
    assert server.get(f"/api/projects/{project_id}/tree", headers=headers).status_code == 404
    # and the owner still sees it
    server.post("/api/auth/login", json={"username": "admin", "password": "test-password-123"})
    assert server.get(f"/api/projects/{project_id}").status_code == 200


def test_plan_preview_needs_no_project(server):
    plan = server.post("/api/plan", json={"goal": "build a mobile app with push notifications"}).json()["plan"]
    roles = [task["role"] for task in plan]
    assert roles[0] == "research"
    assert "mobile" in roles
    assert roles[-1] == "qa"


def test_store_goal_plans_frontend_and_security(server):
    plan = server.post(
        "/api/plan",
        json={"goal": "Create an online store with cart, authentication and admin dashboard"},
    ).json()["plan"]
    roles = [task["role"] for task in plan]
    assert "frontend" in roles
    assert "security" in roles


def test_plan_respects_toggles(server):
    plan = server.post(
        "/api/plan", json={"goal": "build an api", "research": False, "security": False}
    ).json()["plan"]
    roles = [task["role"] for task in plan]
    assert "research" not in roles
    assert "backend" in roles


def test_project_stats_and_messages(server):
    project_id = make_project(server)
    stats = server.get(f"/api/projects/{project_id}/stats").json()
    assert stats["files"] == 0 and stats["runs"] == 0
    assert server.get(f"/api/projects/{project_id}/messages").json()["messages"] == []


def test_project_config_overrides_are_stored(server):
    project_id = make_project(server, name="Configured", research=False, max_requests=5)
    detail = server.get(f"/api/projects/{project_id}").json()["project"]
    assert detail["config"]["max_requests"] == 5
    assert detail["config"]["research"] is False


def test_workspaces_are_separate_directories(server):
    first = make_project(server, name="One")
    second = make_project(server, name="Two")
    services = server.app.state.services
    dir_a = services.projects.workspace_dir(first)
    dir_b = services.projects.workspace_dir(second)
    assert dir_a != dir_b
    assert dir_a.parent.parent == dir_b.parent.parent


def test_telegram_bot_goal_plans_backend_work(server):
    plan = server.post("/api/plan", json={"goal": "build a telegram bot with commands and storage"}).json()["plan"]
    roles = [task["role"] for task in plan]
    assert "backend" in roles
    assert "frontend" not in roles

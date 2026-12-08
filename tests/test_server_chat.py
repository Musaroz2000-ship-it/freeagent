"""Chat mode endpoint: a free-model answer with no project, run, files or cloud."""

from __future__ import annotations

from tests.conftest import make_project


def _script(role, step, messages):
    return ("final", "Привет! Я Free-Ares, отвечаю на бесплатной модели.")


def test_chat_answers_without_creating_a_project(server_factory):
    client = server_factory(_script)
    response = client.post("/api/chat", json={"message": "Привет, что ты умеешь?"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["reply"] == "Привет! Я Free-Ares, отвечаю на бесплатной модели."
    assert data["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
    assert data["requested_model"].endswith(":free")
    assert data["policy"] == "free-only"
    assert client.get("/api/projects").json()["projects"] == []
    assert client.get("/api/models/budget").json()["daily"]["used"] == 1


def test_chat_does_not_start_a_run_or_write_files(server_factory):
    client = server_factory(_script)
    project_id = make_project(client)
    before = client.get(f"/api/projects/{project_id}/tree").json()
    response = client.post("/api/chat", json={"message": "Что ты умеешь?"})
    assert response.status_code == 200, response.text
    assert client.get(f"/api/projects/{project_id}/runs").json()["runs"] == []
    assert client.get(f"/api/projects/{project_id}/tree").json() == before
    cloud = client.get(f"/api/projects/{project_id}/cloud").json()
    assert not cloud.get("sandbox_id")


def test_chat_rejects_empty_message(server_factory):
    client = server_factory(_script)
    assert client.post("/api/chat", json={"message": "   "}).status_code == 400
    assert client.get("/api/models/budget").json()["daily"]["used"] == 0

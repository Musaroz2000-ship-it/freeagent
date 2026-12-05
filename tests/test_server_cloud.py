"""Server-side TaskCloud endpoints and health wiring."""

from __future__ import annotations

from fastapi.testclient import TestClient

from freeagent.cloud import CloudService, CloudServiceConfig, TaskCloudBudgetError
from freeagent.server.app import create_app
from freeagent.server.config import ServerConfig
from tests.conftest import SERVER_PASSWORD, make_project
from tests.test_cloud import FakeTaskCloud, make_client


def cloud_service(tmp_path):
    fake = FakeTaskCloud()
    service = CloudService(
        tmp_path / "cloud-data",
        config=CloudServiceConfig(enabled=True, bootstrap=False, probe_preview=False),
        client=make_client(fake),
    )
    return service, fake


def app_client(tmp_path, service):
    config = ServerConfig(data_dir=tmp_path / "data", admin_password=SERVER_PASSWORD)
    config.ensure_dirs()
    app = create_app(config, cloud=service)
    client = TestClient(app)
    client.__enter__()
    response = client.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
    assert response.status_code == 200
    return client


def test_health_reports_cloud_and_quota(tmp_path):
    service, _ = cloud_service(tmp_path)
    client = app_client(tmp_path, service)
    try:
        health = client.get("/api/health").json()
        assert health["cloud_configured"] is True
        assert health["daily_requests"]["limit"] >= 1
    finally:
        client.__exit__(None, None, None)


def test_cloud_status_ensure_and_pause(tmp_path):
    service, fake = cloud_service(tmp_path)
    client = app_client(tmp_path, service)
    try:
        project_id = make_project(client)
        status = client.get(f"/api/projects/{project_id}/cloud").json()
        assert status["enabled"] is True
        assert status["state"] is None

        ensured = client.post(f"/api/projects/{project_id}/cloud/ensure")
        assert ensured.status_code == 200, ensured.text
        body = ensured.json()
        assert body["sandbox_id"] == fake.sandbox_id
        assert body["state"] == "running"

        paused = client.post(f"/api/projects/{project_id}/cloud/pause")
        assert paused.status_code == 200
        assert paused.json()["state"] == "paused"
    finally:
        client.__exit__(None, None, None)


def test_cloud_exec_endpoint(tmp_path):
    service, fake = cloud_service(tmp_path)
    client = app_client(tmp_path, service)
    try:
        project_id = make_project(client)
        response = client.post(
            f"/api/projects/{project_id}/cloud/exec",
            json={"command": "python3 --version", "timeout_seconds": 30},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["exit_code"] == 0
        assert "python3 --version" in fake.execs
    finally:
        client.__exit__(None, None, None)


def test_cloud_budget_error_maps_to_402(tmp_path):
    service, fake = cloud_service(tmp_path)
    fake.free_hours = 0.0
    client = app_client(tmp_path, service)
    try:
        project_id = make_project(client)
        response = client.post(f"/api/projects/{project_id}/cloud/ensure")
        assert response.status_code == 402
        assert "free hours" in response.json()["detail"].lower()
    finally:
        client.__exit__(None, None, None)


def test_cloud_disabled_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("TASKCLOUD_API_KEY", raising=False)
    config = ServerConfig(data_dir=tmp_path / "data2", admin_password=SERVER_PASSWORD)
    config.ensure_dirs()
    app = create_app(config, cloud=CloudService(tmp_path / "data2", config=CloudServiceConfig(enabled=False)))
    client = TestClient(app)
    with client:
        client.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
        project_id = make_project(client)
        assert client.get("/api/cloud").json()["enabled"] is False
        assert client.get(f"/api/projects/{project_id}/cloud").json()["enabled"] is False
        assert client.get("/api/health").json()["cloud_configured"] is False

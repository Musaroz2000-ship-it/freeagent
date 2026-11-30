"""Shared fixtures for platform tests.

``ScriptedModel`` replaces only the OpenRouter HTTP call. Everything else —
the agent loop, tool dispatch, verification, recovery, persistence — is the
real code under test.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import pytest

from freeagent.mini.client import ChatResult

ROLE_TITLES = {
    "Research Agent": "research",
    "Backend Developer": "backend",
    "Frontend Developer": "frontend",
    "Mobile Developer": "mobile",
    "Game Developer": "game",
    "UI/UX Designer": "design",
    "QA Engineer": "qa",
    "Security Reviewer": "security",
    "DevOps Engineer": "devops",
    "Lead Developer": "lead",
}


def detect_role(system_text: str) -> str:
    for title, role in ROLE_TITLES.items():
        if title in system_text:
            return role
    return "unknown"


class ScriptedModel:
    def __init__(self, script: Callable[[str, int, list], tuple], model: str, log: list) -> None:
        self.script = script
        self.model = model
        self.log = log

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ChatResult:
        role = detect_role(messages[0]["content"])
        step = sum(1 for m in messages if m.get("role") == "assistant")
        self.log.append({"model": self.model, "role": role, "step": step})
        action = self.script(role, step, messages)

        if action[0] == "tool":
            _, name, args = action
            message: dict[str, Any] = {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"call-{role}-{step}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }
        elif action[0] == "raise":
            raise RuntimeError(action[1])
        else:
            message = {"role": "assistant", "content": action[1]}

        return ChatResult(
            message=message,
            cost_usd=0.0,
            prompt_tokens=10,
            completion_tokens=5,
            finish_reason="stop",
        )


class ScriptedFactory:
    """Client factory: records which models were used and replays the script."""

    def __init__(self, script: Callable[[str, int, list], tuple]) -> None:
        self.script = script
        self.log: list[dict[str, Any]] = []
        self.models: list[str] = []

    def __call__(self, model: str) -> ScriptedModel:
        self.models.append(model)
        return ScriptedModel(self.script, model, self.log)


@pytest.fixture
def scripted_factory():
    return ScriptedFactory


def build_factory(script) -> ScriptedFactory:
    return ScriptedFactory(script)


SERVER_PASSWORD = "test-password-123"


@pytest.fixture
def server_factory(tmp_path, monkeypatch):
    """Create isolated platform instances sharing one tmp root.

    ``GITHUB_TOKEN`` is cleared so no test can ever reach the network.
    """
    from fastapi.testclient import TestClient

    from freeagent.server.app import create_app
    from freeagent.server.config import ServerConfig

    monkeypatch.setenv("GITHUB_TOKEN", "")
    created: list[Any] = []

    def make(script=None, *, login=True, **config_kwargs):
        config_kwargs.setdefault("admin_password", SERVER_PASSWORD)
        config = ServerConfig(data_dir=tmp_path / f"data{len(created)}", **config_kwargs)
        config.ensure_dirs()
        factory = build_factory(script) if script is not None else None
        app = create_app(config, client_factory=factory)
        client = TestClient(app)
        client.__enter__()
        created.append(client)
        if login:
            response = client.post(
                "/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD}
            )
            assert response.status_code == 200, response.text
        return client

    yield make
    for client in created:
        client.__exit__(None, None, None)


@pytest.fixture
def server(server_factory):
    return server_factory()


def make_project(client, name="Demo", goal="build a small python app", **config) -> str:
    response = client.post("/api/projects", json={"name": name, "goal": goal, "config": config})
    assert response.status_code == 201, response.text
    return response.json()["project"]["id"]

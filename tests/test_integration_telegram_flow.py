"""End-to-end: Telegram message -> Free-Ares API -> multi-agent engine -> TaskCloud.

Only the model HTTP call and the TaskCloud HTTP call are scripted. The FastAPI
app, SQLite state, run manager, orchestrator, agent loop, tool dispatch,
verification and Telegram formatting are the real implementations.
"""

from __future__ import annotations

import time
import urllib.parse

from fastapi.testclient import TestClient

from freeagent.cloud import CloudService, CloudServiceConfig
from freeagent.server.app import create_app
from freeagent.server.config import ServerConfig
from freeagent.telegram import BotConfig, ChatState, FreeAgentAPI, TelegramBot
from tests.conftest import SERVER_PASSWORD, ScriptedFactory
from tests.test_cloud import FakeTaskCloud, make_client
from tests.test_telegram import FakeTelegram, wait_until

ALLOWED = 42


def script(role, step, messages):
    """Deterministic plan for every specialist; no real model call."""
    if role == "research":
        return (
            ("tool", "write_file", {"path": "research.md", "content": "# Research\nUse Python stdlib."})
            if step == 0
            else ("final", "research complete")
        )
    if role == "design":
        return (
            ("tool", "write_file", {"path": "design.md", "content": "# Design\nSingle page app."})
            if step == 0
            else ("final", "design complete")
        )
    if role in {"backend", "frontend"}:
        steps = [
            (
                "tool",
                "write_file",
                {
                    "path": "app.py",
                    "content": (
                        "from http.server import BaseHTTPRequestHandler, HTTPServer\n\n"
                        "class Handler(BaseHTTPRequestHandler):\n"
                        "    def do_GET(self):\n"
                        "        self.send_response(200)\n"
                        "        self.send_header('Content-Type', 'text/html')\n"
                        "        self.end_headers()\n"
                        "        self.wfile.write(b'<h1>Free-Ares app</h1>')\n\n"
                        "if __name__ == '__main__':\n"
                        "    HTTPServer(('0.0.0.0', 8000), Handler).serve_forever()\n"
                    ),
                },
            ),
            ("tool", "write_file", {"path": "requirements.txt", "content": "pytest\n"}),
            ("tool", "write_file", {"path": "test_app.py", "content": "def test_ok():\n    assert True\n"}),
            ("tool", "cloud_sync", {}),
            (
                "tool",
                "cloud_exec",
                {"command": "python3 -m pip install -r requirements.txt && python3 -m pytest -q"},
            ),
            (
                "tool",
                "cloud_start_server",
                {"command": "python3 app.py", "port": 8000},
            ),
        ]
        if step < len(steps):
            return steps[step]
        return ("final", "Built the site, installed dependencies, tests pass, preview is live.")
    if role == "qa":
        return (
            ("tool", "cloud_exec", {"command": "python3 -m pytest -q"})
            if step == 0
            else ("final", "tests pass")
        )
    if role == "security":
        return (
            ("tool", "write_file", {"path": "security-review.md", "content": "# Security\nNo issues."})
            if step == 0
            else ("final", "security review complete")
        )
    return ("final", "done")


class ClientTransport:
    def __init__(self, client: TestClient):
        self.client = client

    def __call__(self, method, url, headers, body):
        parsed = urllib.parse.urlparse(url)
        path = parsed.path + (("?" + parsed.query) if parsed.query else "")
        clean = {k: v for k, v in headers.items() if k.lower() not in {"host", "content-length"}}
        response = self.client.request(method, path, headers=clean, content=body)
        return response.status_code, dict(response.headers), response.content


def test_telegram_to_taskcloud_full_cycle(tmp_path):
    fake_cloud = FakeTaskCloud()
    cloud_service = CloudService(
        tmp_path / "cloud",
        config=CloudServiceConfig(enabled=True, bootstrap=False, probe_preview=False),
        client=make_client(fake_cloud),
    )
    config = ServerConfig(
        data_dir=tmp_path / "data",
        admin_password=SERVER_PASSWORD,
        max_requests_per_run=40,
        max_steps_per_task=10,
        max_seconds_per_run=180,
    )
    config.ensure_dirs()
    factory = ScriptedFactory(script)
    app = create_app(config, client_factory=factory, cloud=cloud_service)
    server = TestClient(app)
    server.__enter__()
    try:
        login = server.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
        assert login.status_code == 200, login.text

        telegram = FakeTelegram()
        api = FreeAgentAPI(
            "http://testserver",
            username="admin",
            password=SERVER_PASSWORD,
            transport=ClientTransport(server),
        )
        bot_config = BotConfig(
            token="123:test",
            allowed_ids=frozenset({ALLOWED}),
            password=SERVER_PASSWORD,
            data_dir=tmp_path,
            state_path=tmp_path / "telegram-state.json",
            progress_interval=0.01,
            max_run_minutes=2.0,
        )
        bot = TelegramBot(telegram, api, bot_config, state=ChatState(bot_config.state_path))

        bot.handle_message(
            {
                "message_id": 1,
                "chat": {"id": ALLOWED},
                "from": {"id": ALLOWED},
                "text": "/new Full cycle",
            }
        )
        project = api.list_projects()[0]
        assert project["name"] == "Full cycle"

        goal = "Build a full website with registration, database and an admin panel"
        bot.handle_message(
            {"message_id": 2, "chat": {"id": ALLOWED}, "from": {"id": ALLOWED}, "text": goal}
        )
        assert wait_until(lambda: bot.state.chat(ALLOWED).get("run_id") is None, timeout=30.0)

        runs = server.get(f"/api/projects/{project['id']}/runs").json()["runs"]
        assert runs and runs[0]["status"] == "done", runs[0]
        report = server.get(f"/api/runs/{runs[0]['id']}/report").json()["report"]
        assert report["ok"] is True, report
        assert report["requests"] <= 40
        models = {result.get("model") for result in report["results"]}
        assert models and all(model.endswith(":free") for model in models), models

        # The engine synced the real workspace to TaskCloud and ran the commands there.
        assert "/home/user/app/app.py" in fake_cloud.files
        assert any("pip install" in command for command in fake_cloud.execs)
        assert any("pytest" in command for command in fake_cloud.execs)
        assert any("python3 app.py" in command for command in fake_cloud.execs)

        # The user got the free-model name and the public HTTPS preview link.
        combined = "\n".join(
            [item["text"] for item in telegram.sent] + [item["text"] for item in telegram.edits]
        )
        assert "Готово" in combined
        assert "taskhost.cloud" in combined
        assert any(":free" in item["text"] for item in telegram.sent + telegram.edits)

        # Files are still available through the normal Free-Ares file API.
        tree = server.get(f"/api/projects/{project['id']}/tree").json()["tree"]
        names = {entry["name"] for entry in tree}
        assert {"app.py", "requirements.txt", "research.md", "design.md"} <= names
    finally:
        server.__exit__(None, None, None)

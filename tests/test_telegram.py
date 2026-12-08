"""Telegram client, API client and bot tests (no network, no real token)."""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from freeagent.server.projects import NAME_RE
from freeagent.telegram import BotConfig, ChatState, FreeAgentAPI, FreeAgentAPIError, TelegramBot, TelegramClient
from freeagent.telegram.client import TelegramError, split_text
from freeagent.telegram.routing import CHAT, TASK, classify_message

ALLOWED = 42


class FakeTelegramTransport:
    def __init__(self):
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self.updates: list[dict] = []
        self.files = {"uploads/x.txt": b"file-bytes"}
        self.message_id = 100
        self.fail_once: tuple[int, dict] | None = None
        self.fail_reply_once: tuple[int, dict] | None = None

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        parsed = urllib.parse.urlparse(url)
        if self.fail_reply_once is not None and body and b"reply_to_message_id" in body:
            status, payload = self.fail_reply_once
            self.fail_reply_once = None
            return status, {"Content-Type": "application/json"}, json.dumps(payload).encode()
        if self.fail_once is not None:
            status, payload = self.fail_once
            self.fail_once = None
            return status, {"Content-Type": "application/json"}, json.dumps(payload).encode()
        if method == "GET" and "/file/bot" in parsed.path:
            name = parsed.path.split("/file/bot", 1)[1].split("/", 1)[1]
            return 200, {"Content-Type": "application/octet-stream"}, self.files.get(name, b"")
        if parsed.path.endswith("/getUpdates"):
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"ok": True, "result": self.updates}
            ).encode()
        if parsed.path.endswith("/getFile"):
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"ok": True, "result": {"file_path": "uploads/x.txt"}}
            ).encode()
        if parsed.path.endswith("/sendMessage") or parsed.path.endswith("/editMessageText"):
            self.message_id += 1
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"ok": True, "result": {"message_id": self.message_id, "chat": {"id": ALLOWED}}}
            ).encode()
        return 200, {"Content-Type": "application/json"}, json.dumps({"ok": True, "result": True}).encode()


class FakeTelegram:
    def __init__(self):
        self.sent: list[dict] = []
        self.edits: list[dict] = []
        self.documents: list[dict] = []
        self.callbacks: list[dict] = []
        self.actions: list[dict] = []
        self.updates: list[dict] = []
        self.message_id = 1

    def send_message(self, chat_id, text, **kwargs):
        self.message_id += 1
        item = {"chat_id": chat_id, "text": text, "message_id": self.message_id, **kwargs}
        self.sent.append(item)
        return {"message_id": self.message_id}

    def edit_message_text(self, chat_id, message_id, text, **kwargs):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text, **kwargs})
        return {}

    def send_document(self, chat_id, filename, data, **kwargs):
        self.documents.append({"chat_id": chat_id, "filename": filename, "data": data, **kwargs})
        return {"message_id": self.message_id}

    def get_file(self, file_id):
        return {"file_path": "uploads/x.txt"}

    def download_file(self, path):
        return b"file-bytes"

    def answer_callback_query(self, callback_query_id, text=None):
        self.callbacks.append({"id": callback_query_id, "text": text})

    def get_updates(self, **kwargs):
        updates = list(self.updates)
        self.updates.clear()
        return updates


class FakeAPI:
    def __init__(self):
        self.projects: list[dict] = []
        self.runs: dict[str, dict] = {}
        self.logs: dict[str, list[dict]] = {}
        self.started: list[tuple[str, str]] = []
        self.stopped: list[str] = []
        self.chats: list[str] = []
        self.uploads: list[tuple[str, str, bytes]] = []
        self.pinned: list[str | None] = []
        self.cloud: dict[str, dict] = {}
        self.cloud_ensured: list[str] = []
        self.cloud_paused: list[str] = []
        self.fail_next: FreeAgentAPIError | None = None
        self.fail_start: FreeAgentAPIError | None = None

    def _check(self):
        if self.fail_next is not None:
            exc = self.fail_next
            self.fail_next = None
            raise exc

    def create_project(self, name, goal="", config=None):
        self._check()
        if not NAME_RE.match(name or ""):
            raise FreeAgentAPIError(
                "project name must be 1-80 chars: letters, digits, spaces, dot, dash, underscore",
                status=400,
            )
        project = {
            "id": f"p-{len(self.projects) + 1}",
            "name": name,
            "goal": goal,
            "status": "new",
            "running": False,
            "latest_run": None,
        }
        self.projects.append(project)
        return project

    def list_projects(self):
        return self.projects

    def get_project(self, project_id):
        self._check()
        for project in self.projects:
            if project["id"] == project_id:
                return project
        raise FreeAgentAPIError("project not found", status=404)

    def list_runs(self, project_id, limit=20):
        return [run for run in self.runs.values() if run["project_id"] == project_id][-limit:]

    def plan(self, goal, research=True, security=True):
        return [
            {"title": "Research", "role": "research", "acceptance": []},
            {"title": "Implement", "role": "backend", "acceptance": ["min-files:1"]},
        ]

    def chat(self, message, history=None):
        self.chats.append(message)
        return {
            "reply": "Привет! Я Free-Ares, работаю на бесплатной модели.",
            "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
        }

    def start_run(self, project_id, goal=None, resume=False):
        if self.fail_start is not None:
            exc = self.fail_start
            self.fail_start = None
            raise exc
        self._check()
        run_id = f"r-{len(self.runs) + 1}"
        self.runs[run_id] = {
            "id": run_id,
            "project_id": project_id,
            "goal": goal or "",
            "status": "running",
            "report": None,
            "requests": 0,
            "error": None,
        }
        self.logs[run_id] = []
        self.started.append((project_id, goal or ""))
        return {"run_id": run_id, "status": "queued"}

    def resume_run(self, project_id, goal=None):
        return self.start_run(project_id, goal, resume=True)

    def stop_run(self, run_id):
        self.stopped.append(run_id)
        if run_id in self.runs:
            self.runs[run_id]["status"] = "stopped"
        return {"ok": True}

    def get_run(self, run_id):
        self._check()
        if run_id not in self.runs:
            raise FreeAgentAPIError("run not found", status=404)
        return dict(self.runs[run_id])

    def run_log(self, run_id, after=0):
        return [event for event in self.logs.get(run_id, []) if int(event.get("seq", 0)) > after]

    def tree(self, project_id, depth=3):
        return {"tree": [{"name": "src", "type": "dir", "children": [{"name": "main.py", "type": "file"}]}]}

    def read_file(self, project_id, path):
        return {"path": path, "content": "print('hi')\n", "binary": False, "size": 12}

    def download(self, project_id, path):
        return b"download-bytes"

    def upload(self, project_id, path, data):
        self.uploads.append((project_id, path, data))
        return {"ok": True, "path": path, "size": len(data)}

    def settings(self):
        return {"github_mode": getattr(self, "github_mode", "read")}

    def set_github_mode(self, mode):
        self.github_mode = mode
        return {"settings": {"github_mode": mode}}

    def models(self):
        return {
            "models": [
                {"id": "nvidia/nemotron-3-ultra-550b-a55b:free", "tools": True, "context": 200000},
                {"id": "qwen/qwen3:free", "tools": True, "context": 32000},
            ],
            "pinned": None,
            "default": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "policy": "free-only",
            "source": "bundled",
        }

    def pin_model(self, model):
        self.pinned.append(model)
        return {"settings": {"model_pin": model}}

    def cloud_status(self, project_id, refresh_usage=False):
        return self.cloud.get(project_id, {"enabled": False})

    def cloud_ensure(self, project_id):
        self.cloud_ensured.append(project_id)
        return {"ok": True, "state": "running"}

    def cloud_pause(self, project_id):
        self.cloud_paused.append(project_id)
        return {"ok": True, "state": "paused"}

    def cloud_exec(self, project_id, command, cwd=None, timeout_seconds=120):
        return {"ok": True, "exit_code": 0, "stdout": f"cloud: {command}\n", "stderr": "", "duration_ms": 5}

    def terminal(self, project_id, command):
        return {"exit_code": 0, "stdout": f"local: {command}\n", "stderr": ""}


def make_bot(tmp_path, *, cloud=None):
    config = BotConfig(
        token="123:test",
        allowed_ids=frozenset({ALLOWED}),
        password="test-password",
        data_dir=tmp_path,
        state_path=tmp_path / "state.json",
        progress_interval=0.01,
        max_run_minutes=1.0,
    )
    telegram = FakeTelegram()
    api = FakeAPI()
    if cloud is not None:
        api.cloud = cloud
    bot = TelegramBot(telegram, api, config, state=ChatState(config.state_path))
    return bot, telegram, api


def message(text: str, *, user=ALLOWED, chat=ALLOWED, message_id=10, **extra):
    return {"message_id": message_id, "chat": {"id": chat}, "from": {"id": user}, "text": text, **extra}


def wait_until(predicate, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


# -- Telegram client ------------------------------------------------------


def test_telegram_client_send_edit_and_updates():
    transport = FakeTelegramTransport()
    client = TelegramClient("123:abc", transport=transport)
    sent = client.send_message(1, "hello", reply_markup={"inline_keyboard": []})
    assert sent["message_id"]
    client.edit_message_text(1, 5, "edited")
    transport.updates = [{"update_id": 7}]
    updates = client.get_updates(offset=6, timeout=0)
    assert updates == [{"update_id": 7}]
    body = json.loads(transport.calls[0][3])
    assert body["text"] == "hello"
    assert transport.calls[0][1].startswith("https://api.telegram.org/bot123:abc/")


def test_telegram_client_rate_limit_and_download():
    transport = FakeTelegramTransport()
    transport.fail_once = (429, {"ok": False, "description": "slow", "parameters": {"retry_after": 3}})
    client = TelegramClient("123:abc", transport=transport)
    with pytest.raises(TelegramError) as info:
        client.send_message(1, "x")
    assert info.value.retry_after == 3

    assert client.download_file("uploads/x.txt") == b"file-bytes"
    info = client.get_file("file-id")
    assert info["file_path"] == "uploads/x.txt"


def test_send_message_retries_without_a_dead_reply_target():
    transport = FakeTelegramTransport()
    transport.fail_reply_once = (
        400,
        {"ok": False, "description": "Bad Request: message to be replied not found"},
    )
    client = TelegramClient("123:abc", transport=transport)
    sent = client.send_message(1, "hello", reply_to_message_id=9001)
    assert sent["message_id"]
    assert b"reply_to_message_id" in transport.calls[0][3]
    assert b"reply_to_message_id" not in transport.calls[1][3]


def test_telegram_client_multipart_document():
    transport = FakeTelegramTransport()
    client = TelegramClient("123:abc", transport=transport)
    client.send_document(1, "a.txt", b"hello", caption="cap")
    method, url, headers, body = transport.calls[0]
    assert url.endswith("/sendDocument")
    assert "multipart/form-data" in headers["Content-Type"]
    assert b'filename="a.txt"' in body
    assert b"hello" in body


class RecordingHandler(BaseHTTPRequestHandler):
    """Real HTTP server: records the verb so a wrong one cannot slip through."""

    protocol_version = "HTTP/1.1"

    def _record(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.requests.append((self.command, self.path, dict(self.headers), body))
        payload = json.dumps({"ok": True, "result": {"message_id": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _record
    do_POST = _record

    def log_message(self, *args):  # keep pytest output clean
        pass


@pytest.fixture
def recording_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), RecordingHandler)
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _client_for(server) -> TelegramClient:
    return TelegramClient("123:abc", base_url=f"http://127.0.0.1:{server.server_address[1]}")


def test_telegram_client_posts_when_request_has_a_body(recording_server):
    client = _client_for(recording_server)
    client.send_message(1, "hello")
    method, path, headers, body = recording_server.requests[-1]
    assert method == "POST"
    assert path.endswith("/bot123:abc/sendMessage")
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body)["text"] == "hello"


def test_telegram_client_gets_when_request_has_no_body(recording_server):
    client = _client_for(recording_server)
    client.call("getMe")
    method, path, _, body = recording_server.requests[-1]
    assert method == "GET"
    assert path.endswith("/bot123:abc/getMe")
    assert body == b""


def test_telegram_client_get_updates_uses_post(recording_server):
    client = _client_for(recording_server)
    client.get_updates(offset=5, timeout=0)
    method, path, _, body = recording_server.requests[-1]
    assert method == "POST"
    assert path.endswith("/bot123:abc/getUpdates")
    assert json.loads(body)["offset"] == 5


def test_telegram_client_download_uses_get(recording_server):
    client = _client_for(recording_server)
    client.download_file("uploads/x.txt")
    method, path, _, body = recording_server.requests[-1]
    assert method == "GET"
    assert "/file/bot123:abc/uploads/x.txt" in path
    assert body == b""


def test_split_text_respects_limit():
    parts = split_text("a" * 9000, limit=4000)
    assert all(len(part) <= 4000 for part in parts)
    assert "".join(parts) == "a" * 9000


# -- FreeAgent API client -------------------------------------------------


class FakeAPITransport:
    def __init__(self):
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self.login_count = 0

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        path = urllib.parse.urlparse(url).path
        if path.endswith("/api/auth/login"):
            self.login_count += 1
            return 200, {"Set-Cookie": "fa_session=tok123; Path=/; HttpOnly"}, json.dumps(
                {"user": {"id": "u1", "username": "admin"}}
            ).encode()
        if path.endswith("/api/projects"):
            assert headers.get("Authorization") == "Bearer tok123"
            return 200, {"Content-Type": "application/json"}, json.dumps({"projects": [{"id": "p1"}]}).encode()
        if path.endswith("/api/plan"):
            assert headers.get("Authorization") == "Bearer tok123"
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"plan": [{"title": "Implement", "role": "backend", "acceptance": ["min-files:1"]}]}
            ).encode()
        if path.endswith("/api/health"):
            return 200, {"Content-Type": "application/json"}, json.dumps({"status": "ok"}).encode()
        return 404, {"Content-Type": "application/json"}, json.dumps({"detail": "no"}).encode()


def test_api_client_logs_in_and_sends_bearer():
    transport = FakeAPITransport()
    api = FreeAgentAPI("http://server.test", username="admin", password="pw", transport=transport)
    assert api.list_projects() == [{"id": "p1"}]
    assert transport.login_count == 1
    assert transport.calls[-1][2]["Authorization"] == "Bearer tok123"
    assert api.health() == {"status": "ok"}


def test_api_client_plan_posts_goal_and_returns_list():
    transport = FakeAPITransport()
    api = FreeAgentAPI("http://server.test", username="admin", password="pw", transport=transport)
    plan = api.plan("build a store", research=False, security=True)
    assert plan == [{"title": "Implement", "role": "backend", "acceptance": ["min-files:1"]}]
    method, url, headers, body = transport.calls[-1]
    assert method == "POST"
    assert url.endswith("/api/plan")
    assert headers["Authorization"] == "Bearer tok123"
    assert json.loads(body) == {"goal": "build a store", "research": False, "security": True}


def test_api_client_reports_error_detail():
    transport = FakeAPITransport()
    api = FreeAgentAPI("http://server.test", username="admin", password="pw", transport=transport)
    with pytest.raises(FreeAgentAPIError) as info:
        api.get_project("missing")
    assert info.value.status == 404
    assert "no" in str(info.value)


# -- Bot ------------------------------------------------------------------


def test_config_fails_closed_without_allowed_ids(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEAGENT_TELEGRAM_ALLOWED_IDS", raising=False)
    monkeypatch.delenv("TELEGRAM_ALLOWED_IDS", raising=False)
    config = BotConfig(token="x", password="p", allowed_ids=frozenset(), data_dir=tmp_path, state_path=tmp_path / "s")
    with pytest.raises(RuntimeError) as info:
        config.validate()
    assert "refuses" in str(info.value)


def test_bot_rejects_unknown_user(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/start", user=999))
    assert telegram.sent and "Доступ запрещён" in telegram.sent[-1]["text"]
    assert not api.started


def test_bot_start_new_and_task_flow(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/start"))
    assert "Free-Ares" in telegram.sent[-1]["text"]

    bot.handle_message(message("/new My site"))
    project = api.projects[-1]
    assert project["name"] == "My site"
    assert bot.state.chat(ALLOWED)["project_id"] == project["id"]

    bot.handle_message(message("build a site"))
    assert api.started[-1] == (project["id"], "build a site")
    run = api.started and "r-1"
    api.runs[run].update(
        {
            "status": "done",
            "requests": 4,
            "report": {
                "requests": 4,
                "cost_usd": 0.0,
                "duration_s": 12.5,
                "results": [
                    {
                        "agent": "backend",
                        "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
                        "ok": True,
                        "summary": "created app",
                        "files": ["app.py", "index.html"],
                    }
                ],
            },
        }
    )
    api.logs[run] = [
        {"seq": 1, "kind": "plan", "tasks": [{"id": "t1"}, {"id": "t2"}]},
        {"seq": 2, "kind": "task_started", "agent": "backend", "title": "Implement", "model": "nvidia/nemotron-3-ultra-550b-a55b:free"},
        {"seq": 3, "kind": "cloud_exec", "command": "pip install -r requirements.txt"},
        {"seq": 4, "kind": "cloud_port", "port": 8000, "url": "https://abc-8000.taskhost.cloud"},
        {"seq": 5, "kind": "task_finished", "agent": "backend", "ok": True, "summary": "created app", "model": "nvidia/nemotron-3-ultra-550b-a55b:free"},
        {"seq": 6, "kind": "run_finished", "requests": 4, "duration_s": 12.5},
    ]
    assert wait_until(lambda: bot.state.chat(ALLOWED).get("run_id") is None)
    texts = [item["text"] for item in telegram.sent] + [item["text"] for item in telegram.edits]
    combined = "\n".join(texts)
    assert "Готово" in combined
    assert "nvidia/nemotron-3-ultra-550b-a55b:free" in combined
    assert "https://abc-8000.taskhost.cloud" in combined
    assert any(item.get("disable_web_page_preview") is False for item in telegram.sent)


def test_bot_status_files_models_and_model_pin(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])

    bot.handle_message(message("/status"))
    assert "Demo" in telegram.sent[-1]["text"]

    bot.handle_message(message("/files"))
    assert "src/" in telegram.sent[-1]["text"]
    bot.handle_message(message("/files src/main.py"))
    assert "print('hi')" in telegram.sent[-1]["text"]
    bot.handle_message(message("/download src/main.py"))
    assert telegram.documents[-1]["filename"] == "main.py"

    bot.handle_message(message("/models"))
    assert "nemotron" in telegram.sent[-1]["text"]
    bot.handle_message(message("/model qwen/qwen3:free"))
    assert api.pinned[-1] == "qwen/qwen3:free"
    bot.handle_message(message("/model auto"))
    assert api.pinned[-1] is None

    bot.handle_message(message("/github"))
    assert "read" in telegram.sent[-1]["text"]
    bot.handle_message(message("/github push"))
    assert api.github_mode == "push"


def test_bot_plan_preview(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/plan build a store"))
    text = telegram.sent[-1]["text"]
    assert "Research" in text
    assert "min-files:1" in text
    assert not api.started


def test_bot_plan_uses_real_api_client(tmp_path):
    config = BotConfig(
        token="123:test",
        allowed_ids=frozenset({ALLOWED}),
        password="test-password",
        data_dir=tmp_path,
        state_path=tmp_path / "state.json",
    )
    telegram = FakeTelegram()
    api = FreeAgentAPI(
        "http://server.test", username="admin", password="test-password", transport=FakeAPITransport()
    )
    bot = TelegramBot(telegram, api, config, state=ChatState(config.state_path))
    bot.handle_message(message("/plan build a store"))
    text = telegram.sent[-1]["text"]
    assert "Implement" in text
    assert "min-files:1" in text


def test_bot_runs_local_and_cloud_commands(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    bot.handle_message(message("/run echo hi"))
    assert "local: echo hi" in telegram.sent[-1]["text"]
    bot.handle_message(message("/cloud uname -a"))
    assert "cloud: uname -a" in telegram.sent[-1]["text"]


def test_bot_cancel_resume_and_callbacks(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    run = api.start_run(project["id"], "goal")["run_id"]
    bot.state.update(ALLOWED, project_id=project["id"], run_id=run)
    bot.handle_message(message("/cancel"))
    assert api.stopped == [run]

    bot.handle_message(message("/resume"))
    assert len(api.started) == 2

    bot.handle_callback(
        {
            "id": "cb1",
            "from": {"id": ALLOWED},
            "message": {"chat": {"id": ALLOWED}},
            "data": f"proj:{project['id']}",
        }
    )
    assert bot.state.chat(ALLOWED)["project_id"] == project["id"]
    assert telegram.callbacks


def test_bot_computer_status_and_actions(tmp_path):
    cloud = {
        "p-1": {
            "enabled": True,
            "state": "running",
            "sandbox_id": "sbx_1",
            "size": "default",
            "app_dir": "/home/user/app",
            "previews": {"8000": "https://abc-8000.taskhost.cloud"},
            "budget": {"remaining_hours": 18.5, "reserve_hours": 0.25, "session_seconds": 60},
        }
    }
    bot, telegram, api = make_bot(tmp_path, cloud=cloud)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    bot.handle_message(message("/computer"))
    assert api.cloud_ensured == [project["id"]]
    assert "18.5" in telegram.sent[-1]["text"]
    assert "taskhost.cloud" in telegram.sent[-1]["text"]

    bot.handle_message(message("/computer pause"))
    assert api.cloud_paused == [project["id"]]
    bot.handle_callback(
        {
            "id": "cb2",
            "from": {"id": ALLOWED},
            "message": {"chat": {"id": ALLOWED}},
            "data": "cloud:ensure",
        }
    )
    assert api.cloud_ensured == [project["id"], project["id"]]


def test_default_project_name_satisfies_server_rule(tmp_path):
    bot, _, _ = make_bot(tmp_path)
    name = bot._default_project_name()
    assert NAME_RE.match(name), name
    assert len(name) <= 80
    assert ":" not in name


def test_bot_plain_text_without_project_asks_to_create_one(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("build a site"))
    assert api.projects == []
    assert not api.started
    text = telegram.sent[-1]["text"]
    assert "Проект не выбран" in text
    assert "/new" in text and "/projects" in text


def test_bot_plain_text_with_selected_project_starts_run(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    bot.handle_message(message("build a site"))
    assert api.started[-1] == (project["id"], "build a site")


def test_bot_new_without_arguments_creates_new_project(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/new"))
    assert [p["name"] for p in api.projects] == ["new-project"]
    assert bot.state.chat(ALLOWED)["project_id"] == api.projects[-1]["id"]
    assert "Проект создан" in telegram.sent[-1]["text"]


def test_bot_new_with_explicit_name_uses_it(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/new MyProject"))
    assert [p["name"] for p in api.projects] == ["MyProject"]
    assert "MyProject" in telegram.sent[-1]["text"]


@pytest.mark.parametrize("bad", ["My:Project", "a" * 81, "!!!", "-dash"])
def test_bot_new_rejects_invalid_name(tmp_path, bad):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message(f"/new {bad}"))
    assert api.projects == []
    assert "Недопустимое название" in telegram.sent[-1]["text"]


def test_bot_computer_without_project_creates_freeagent_cloud(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("/computer"))
    assert [p["name"] for p in api.projects] == ["freeagent-cloud"]
    assert api.cloud_ensured == [api.projects[-1]["id"]]
    assert all("1-80" not in item["text"] for item in telegram.sent)


def test_bot_upload_with_caption_starts_task(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    bot.handle_message(
        {
            "message_id": 12,
            "chat": {"id": ALLOWED},
            "from": {"id": ALLOWED},
            "document": {"file_id": "f1", "file_name": "data.csv"},
            "caption": "use this data",
        }
    )
    assert api.uploads[-1][1] == "data.csv"
    assert api.started[-1][1] == "use this data"


def test_bot_reports_api_failure(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    api.fail_start = FreeAgentAPIError("daily budget is used up", status=429)
    bot.handle_message(message("исправь ошибку в файле main.py"))
    assert "Не удалось запустить" in telegram.sent[-1]["text"]


# -- chat vs task routing -------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Привет", "Какая ты модель?", "Что ты умеешь?", "Привет, что ты можешь и какая ты модель?"],
)
def test_chat_messages_are_classified_as_chat(text):
    assert classify_message(text) == CHAT


@pytest.mark.parametrize("text", ["Создай сайт с регистрацией", "Напиши Telegram-бота"])
def test_development_requests_are_classified_as_task(text):
    assert classify_message(text) == TASK


def test_bot_greeting_is_answered_without_creating_anything(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("Привет, что ты можешь и какая ты модель?"))
    assert api.chats == ["Привет, что ты можешь и какая ты модель?"]
    assert api.projects == []
    assert not api.started
    assert api.uploads == [] and api.cloud_ensured == []
    text = telegram.sent[-1]["text"]
    assert "Free-Ares" in text
    assert "nvidia/nemotron-3-ultra-550b-a55b:free" in text


def test_bot_model_question_reports_provider_model(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("Какая ты модель?"))
    assert api.chats == ["Какая ты модель?"]
    assert "Модель: <code>nvidia/nemotron-3-ultra-550b-a55b:free</code>" in telegram.sent[-1]["text"]
    assert not api.started


def test_bot_chat_reports_unknown_model_honestly(tmp_path):
    bot, telegram, api = make_bot(tmp_path)

    def no_model(message, history=None):
        api.chats.append(message)
        return {"reply": "Я не знаю точно.", "model": None}

    api.chat = no_model
    bot.handle_message(message("Что ты умеешь?"))
    text = telegram.sent[-1]["text"]
    assert "неизвестна" in text
    assert "nemotron" not in text


def test_bot_task_request_starts_pipeline(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    project = api.create_project("Demo")
    bot.state.update(ALLOWED, project_id=project["id"])
    bot.handle_message(message("Создай сайт с регистрацией"))
    assert api.started[-1] == (project["id"], "Создай сайт с регистрацией")
    assert api.chats == []


def test_bot_chat_does_not_touch_the_cloud(tmp_path):
    bot, telegram, api = make_bot(tmp_path)
    bot.handle_message(message("Что ты умеешь?"))
    assert api.cloud_ensured == []
    assert api.projects == []

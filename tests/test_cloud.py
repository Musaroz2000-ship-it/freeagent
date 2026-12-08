"""TaskCloud client, budget, manager and tool tests (no network)."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from freeagent.cloud import (
    CloudBudget,
    CloudBudgetConfig,
    CloudComputer,
    CloudConfig,
    CloudService,
    CloudServiceConfig,
    CloudTools,
    TaskCloudAuthError,
    TaskCloudBudgetError,
    TaskCloudClient,
    TaskCloudError,
)
from freeagent.cloud.manager import safe_remote_path
from freeagent.mini.tools import Workspace


class FakeTaskCloud:
    def __init__(self, *, plan="free", free_hours=19.5, can_create=True):
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self.files: dict[str, bytes] = {}
        self.sandbox_id = "sbx_test123"
        self.state = "running"
        self.plan = plan
        self.free_hours = free_hours
        self.can_create = can_create
        self.execs: list[str] = []
        self.fail_once: tuple[int, dict] | None = None
        self.retry_after: str | None = None
        self.spend_limits: list[float] = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if self.fail_once is not None:
            status, payload = self.fail_once
            self.fail_once = None
            extra = {"Retry-After": self.retry_after} if self.retry_after else {}
            return status, {"Content-Type": "application/json", **extra}, json.dumps(payload).encode()

        if path.endswith("/limits") and method == "GET":
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {
                    "plan": self.plan,
                    "can_create": self.can_create,
                    "free_hours_remaining": self.free_hours,
                    "concurrent_sandboxes": {"limit": 2, "used": 1},
                }
            ).encode()
        if path.endswith("/usage") and method == "GET":
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"totals": {"running_seconds": 3600, "batch_seconds": 0, "total_cost_usd": 0.0}}
            ).encode()
        if path.endswith("/sandboxes") and method == "POST":
            return 201, {"Content-Type": "application/json"}, json.dumps(
                {"id": self.sandbox_id, "state": "running", "size": "default", "ports": []}
            ).encode()
        if "/sandboxes/" in path and path.endswith("/exec") and method == "POST":
            payload = json.loads(body or b"{}")
            command = payload.get("command") or " ".join(payload.get("args") or [])
            self.execs.append(command)
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"command_id": "cmd_1", "exit_code": 0, "stdout": "ok\n", "stderr": "", "duration_ms": 12}
            ).encode()
        if "/files/content" in path and method == "PUT":
            remote = query.get("path", [""])[0]
            self.files[remote] = body or b""
            return 200, {"Content-Type": "application/json"}, b"{}"
        if "/files/content" in path and method == "GET":
            remote = query.get("path", [""])[0]
            if remote not in self.files:
                return 404, {"Content-Type": "application/json"}, json.dumps(
                    {"error": {"code": "not_found", "message": "missing", "retryable": False}}
                ).encode()
            return 200, {"Content-Type": "application/octet-stream"}, self.files[remote]
        if path.endswith("/files") and method == "GET":
            base = query.get("path", ["/home/user"])[0].rstrip("/")
            entries = [
                {"name": p.rsplit("/", 1)[-1], "path": p, "type": "file", "size": len(v)}
                for p, v in self.files.items()
                if p.startswith(base + "/")
            ]
            return 200, {"Content-Type": "application/json"}, json.dumps({"data": entries}).encode()
        if "/commands" in path and method == "GET":
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"data": [{"id": "cmd_1", "command": "pytest -q", "exit_code": 0, "status": "exited"}]}
            ).encode()
        if path.endswith("/ports") and method == "POST":
            payload = json.loads(body or b"{}")
            port = payload.get("port")
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"port": port, "url": f"https://x-{port}.taskhost.cloud", "visibility": "public"}
            ).encode()
        if path.endswith("/pause") and method == "POST":
            self.state = "paused"
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"id": self.sandbox_id, "state": "paused"}
            ).encode()
        if path.endswith("/resume") and method == "POST":
            self.state = "running"
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"id": self.sandbox_id, "state": "running"}
            ).encode()
        if path.endswith("/spend-limit") and method == "PUT":
            self.spend_limits.append(json.loads(body or b"{}")["monthly_limit_usd"])
            return 200, {"Content-Type": "application/json"}, b"{}"
        if "/sandboxes/" in path and method == "DELETE":
            self.state = "deleted"
            return 200, {"Content-Type": "application/json"}, b"{}"
        if "/sandboxes/" in path and method == "GET":
            return 200, {"Content-Type": "application/json"}, json.dumps(
                {"id": self.sandbox_id, "state": self.state, "size": "default", "ports": []}
            ).encode()
        return 200, {"Content-Type": "application/json"}, b"{}"


def make_client(fake, **kwargs):
    return TaskCloudClient("taskcloud_sk_test", base_url="https://api.taskcloud.test/v1", transport=fake, **kwargs)


def make_computer(tmp_path, fake, **config):
    budget = CloudBudget(tmp_path / "budget.json", config=CloudBudgetConfig(reserve_hours=0.0))
    budget.refresh_limits(fake_limits(), force=True)
    defaults = {"bootstrap": False, "probe_preview": False}
    defaults.update(config)
    cfg = CloudConfig(**defaults)
    return CloudComputer(
        make_client(fake),
        budget,
        tmp_path / "cloud.json",
        project_id="p-test",
        config=cfg,
    )


def fake_limits(plan="free", free_hours=19.5, can_create=True):
    return {"plan": plan, "free_hours_remaining": free_hours, "can_create": can_create}


def test_client_requires_key():
    with pytest.raises(TaskCloudAuthError):
        TaskCloudClient("", base_url="https://x.test/v1", transport=FakeTaskCloud()).limits()


def test_client_maps_free_hours_error():
    fake = FakeTaskCloud()
    fake.fail_once = (
        402,
        {"error": {"code": "free_hours_exhausted", "message": "no hours", "retryable": False}},
    )
    client = make_client(fake)
    with pytest.raises(TaskCloudError) as info:
        client.create_sandbox()
    assert info.value.exhausted
    assert "20 one-time hours" in str(info.value)
    assert "charged" in str(info.value)


def test_client_retries_retryable_error():
    fake = FakeTaskCloud()
    fake.fail_once = (429, {"error": {"code": "rate_limited", "message": "slow down", "retryable": True}})
    fake.retry_after = "0"
    sleeps: list[float] = []
    client = make_client(fake, sleep=sleeps.append)
    limits = client.limits()
    assert limits["plan"] == "free"
    assert sleeps == [0.0]


def test_client_files_and_ports_roundtrip():
    fake = FakeTaskCloud()
    client = make_client(fake)
    client.write_file("sbx_test123", "/home/user/app/a.txt", "hello")
    assert client.read_file("sbx_test123", "/home/user/app/a.txt") == b"hello"
    entries = client.list_files("sbx_test123", "/home/user/app")
    assert entries[0]["path"].endswith("a.txt")
    port = client.expose_port("sbx_test123", 3000)
    assert port["url"] == "https://x-3000.taskhost.cloud"


def test_create_never_enables_paid_features():
    fake = FakeTaskCloud()
    client = make_client(fake)
    client.create_sandbox(name="p", ttl_seconds=60)
    body = json.loads(fake.calls[-1][3])
    assert body["always_on"] is False
    assert body["size"] == "default"
    assert body["auto_pause"] == {"enabled": True, "idle_timeout_seconds": 120}
    assert body["priority"] == "standard"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def test_budget_tracks_running_time_and_persists(tmp_path):
    clock = Clock()
    path = tmp_path / "budget.json"
    budget = CloudBudget(path, config=CloudBudgetConfig(free_hours=20.0, reserve_hours=0.0), clock=clock)
    budget.refresh_limits(fake_limits(free_hours=None), force=True)
    budget.note_running("sbx")
    clock.now += 3600
    assert budget.used_hours == pytest.approx(1.0)
    budget.note_paused()
    clock.now += 3600
    assert budget.used_hours == pytest.approx(1.0)
    reloaded = CloudBudget(path, config=CloudBudgetConfig(free_hours=20.0, reserve_hours=0.0), clock=clock)
    assert reloaded.used_hours == pytest.approx(1.0)


def test_budget_refuses_reserve_paid_plan_and_long_session(tmp_path):
    clock = Clock()
    budget = CloudBudget(tmp_path / "b.json", config=CloudBudgetConfig(reserve_hours=0.5), clock=clock)
    budget.refresh_limits(fake_limits(free_hours=0.4), force=True)
    with pytest.raises(TaskCloudBudgetError) as info:
        budget.check()
    assert "almost exhausted" in str(info.value)

    paid = CloudBudget(tmp_path / "b2.json", config=CloudBudgetConfig(reserve_hours=0.0), clock=clock)
    paid.refresh_limits(fake_limits(plan="starter", free_hours=100), force=True)
    with pytest.raises(TaskCloudBudgetError) as info:
        paid.check()
    assert "paid plan" in str(info.value)

    session = CloudBudget(
        tmp_path / "b3.json",
        config=CloudBudgetConfig(reserve_hours=0.0, max_session_seconds=60),
        clock=clock,
    )
    session.refresh_limits(fake_limits(), force=True)
    session.note_running("sbx")
    clock.now += 61
    with pytest.raises(TaskCloudBudgetError) as info:
        session.check()
    assert "session exceeded" in str(info.value)


def test_computer_reuses_sandbox_and_resumes(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    first = computer.ensure_running()
    assert first["state"] == "running"
    creates = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/sandboxes")]
    assert len(creates) == 1

    computer.pause()
    assert fake.state == "paused"
    resumed = computer.ensure_running()
    assert resumed["state"] == "running"
    resumes = [c for c in fake.calls if c[1].endswith("/resume")]
    assert len(resumes) == 1
    creates = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/sandboxes")]
    assert len(creates) == 1


def test_computer_bootstrap_runs_once(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake, bootstrap=True)
    computer.ensure_running()
    assert any("apt-get" in command for command in fake.execs)
    count = len(fake.execs)
    computer.ensure_running()
    assert len(fake.execs) == count


def test_computer_exec_files_and_sync(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    result = computer.exec("echo hi")
    assert result.exit_code == 0
    computer.write_file("main.py", "print('hi')")
    assert "print('hi')" in computer.read_file("main.py")
    entries = computer.list_files(".")
    assert entries

    local = tmp_path / "workspace"
    (local / "src").mkdir(parents=True)
    (local / "src" / "main.py").write_text("print(1)")
    (local / ".git").mkdir()
    (local / ".git" / "config").write_text("secret")
    summary = computer.sync_from_local(local)
    assert summary["files"] == 1
    assert "/home/user/app/src/main.py" in fake.files
    assert not any("/.git/" in path for path in fake.files)


def test_computer_path_guard(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    with pytest.raises(ValueError):
        computer.write_file("../../etc/passwd", "x")
    assert safe_remote_path("src/app.py") == "/home/user/src/app.py"
    assert safe_remote_path("/home/user/app/x") == "/home/user/app/x"


def test_cloud_tools_dispatch_and_workspace(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    local = tmp_path / "workspace"
    local.mkdir()
    (local / "index.html").write_text("<h1>hi</h1>")
    tools = CloudTools(computer, local)
    workspace = Workspace(local, cloud=tools)

    names = {schema["function"]["name"] for schema in workspace.schemas()}
    assert {"cloud_exec", "cloud_sync", "cloud_start_server"} <= names

    assert "exit=0" in workspace.dispatch("cloud_exec", {"command": "echo hi"})
    assert "files" in workspace.dispatch("cloud_sync", {})
    preview = workspace.dispatch("cloud_start_server", {"command": "python -m http.server 3000", "port": 3000})
    assert "taskhost.cloud" in preview
    assert "escapes" in workspace.dispatch("cloud_read_file", {"path": "../etc/passwd"})
    assert "remaining_hours" in workspace.dispatch("cloud_status", {})


def test_service_disabled_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("TASKCLOUD_API_KEY", raising=False)
    service = CloudService(tmp_path, config=CloudServiceConfig(enabled=False))
    assert service.enabled is False
    assert service.tools_for("p", tmp_path) is None
    assert service.status("p", tmp_path)["enabled"] is False


def test_computer_logs(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    history = computer.logs()
    assert history[0]["id"] == "cmd_1"


def test_service_shutdown_pauses_known_vms(tmp_path):
    fake = FakeTaskCloud()
    service = CloudService(
        tmp_path,
        config=CloudServiceConfig(enabled=True, bootstrap=False, probe_preview=False),
        client=make_client(fake),
    )
    computer = service.for_project("p1", tmp_path / "p1")
    computer.ensure_running()
    assert fake.state == "running"
    service.shutdown()
    assert fake.state == "paused"


def test_service_uses_one_computer_per_project(tmp_path):
    fake = FakeTaskCloud()
    service = CloudService(
        tmp_path,
        config=CloudServiceConfig(enabled=True, bootstrap=False, probe_preview=False),
        client=make_client(fake),
    )
    assert service.enabled
    first = service.for_project("p1", tmp_path / "p1")
    second = service.for_project("p1", tmp_path / "p1")
    assert first is second
    assert service.tools_for("p1", tmp_path / "p1") is not None


def _sync_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "ok.txt").write_text("fine\n")
    return workspace


def test_sync_skips_symlinks_and_never_reads_the_target(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    workspace = _sync_workspace(tmp_path)
    (workspace / "passwd").symlink_to("/etc/passwd")
    (workspace / "environ").symlink_to("/proc/self/environ")

    summary = computer.sync_from_local(workspace)

    assert summary["files"] == 1
    assert list(fake.files) == ["/home/user/app/ok.txt"]
    uploaded = b"".join(fake.files.values())
    assert b"root:" not in uploaded
    assert b"PATH=" not in uploaded
    skipped = " ".join(summary["skipped"])
    assert "passwd (symlink)" in skipped
    assert "environ (symlink)" in skipped


def test_sync_skips_a_symlinked_directory(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    workspace = _sync_workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("S3CRET\n")
    (workspace / "sub").symlink_to(outside)

    summary = computer.sync_from_local(workspace)

    assert summary["files"] == 1
    assert list(fake.files) == ["/home/user/app/ok.txt"]
    assert b"S3CRET" not in b"".join(fake.files.values())
    assert "sub (symlink)" in " ".join(summary["skipped"])


def test_sync_skips_special_files(tmp_path):
    import os

    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    workspace = _sync_workspace(tmp_path)
    os.mkfifo(workspace / "pipe")

    summary = computer.sync_from_local(workspace)

    assert summary["files"] == 1
    assert list(fake.files) == ["/home/user/app/ok.txt"]
    assert "pipe (other)" in " ".join(summary["skipped"])


def test_sync_uploads_nothing_when_the_workspace_cannot_be_read(tmp_path):
    fake = FakeTaskCloud()
    computer = make_computer(tmp_path, fake)
    workspace = _sync_workspace(tmp_path)
    (workspace / "passwd").symlink_to("/etc/passwd")

    summary = computer.sync_from_local(workspace)

    assert summary["files"] == 1
    assert fake.files == {"/home/user/app/ok.txt": b"fine\n"}

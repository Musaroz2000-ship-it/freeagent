"""E2B adapter tests with a fake official-SDK surface (no network)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from freeagent.cloud import (
    CloudBudget,
    CloudBudgetConfig,
    CloudComputer,
    CloudConfig,
    CloudService,
    CloudServiceConfig,
    E2BBackend,
    E2BError,
)
from freeagent.cloud.manager import safe_remote_path
from freeagent.server.app import create_app
from freeagent.server.config import ServerConfig
from tests.conftest import SERVER_PASSWORD, make_project


class CommandExitException(Exception):
    def __init__(self, exit_code: int, stdout: str = "", stderr: str = "") -> None:
        super().__init__(f"exit {exit_code}")
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr


class FakeNotFound(Exception):
    """Stands in for the SDK's ``SandboxNotFoundException`` (name is matched)."""


@dataclass
class FakeInfo:
    sandbox_id: str
    state: str = "running"
    cpu_count: int = 2
    memory_mb: int = 512
    metadata: dict[str, str] = field(default_factory=dict)
    started_at: str = "2026-01-01T00:00:00Z"
    end_at: str = "2026-01-01T01:00:00Z"


@dataclass
class FakeResult:
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""


@dataclass
class FakeEntry:
    name: str
    path: str
    type: str = "file"
    size: int = 0
    mode: int = 0o644


class FakePaginator:
    def __init__(self, infos: list[FakeInfo]) -> None:
        self._infos = infos
        self.has_next = True

    def next_items(self) -> list[FakeInfo]:
        if not self.has_next:
            return []
        self.has_next = False
        return self._infos


class FakeCommands:
    def __init__(self, sandbox: "FakeSandbox") -> None:
        self.sandbox = sandbox

    def run(self, cmd: str, **kwargs: object) -> FakeResult:
        self.sandbox.calls.append((cmd, kwargs))
        if cmd.startswith("kill -0"):
            return FakeResult(0)
        if cmd.startswith("tail -n 200"):
            return FakeResult(0, "server started\n")
        if cmd.startswith("mkdir -p /tmp/freeagent"):
            return FakeResult(0, "4242\n")
        if "exit 3" in cmd:
            raise CommandExitException(3, stdout="", stderr="bad command")
        return FakeResult(0, f"ran: {cmd}\n")


class FakeFiles:
    def __init__(self, sandbox: "FakeSandbox") -> None:
        self.sandbox = sandbox

    def make_dir(self, path: str, **kwargs: object) -> bool:
        self.sandbox.dirs.add(path)
        return True

    def write(self, path: str, content: str | bytes, **kwargs: object) -> None:
        self.sandbox.store[path] = content.encode() if isinstance(content, str) else content

    def read(self, path: str, format: str = "text", **kwargs: object) -> bytes | str:
        data = self.sandbox.store[path]
        return data if format == "bytes" else data.decode()

    def list(self, path: str, depth: int = 1, **kwargs: object) -> list[FakeEntry]:
        prefix = path.rstrip("/") + "/"
        return [
            FakeEntry(name=p.rsplit("/", 1)[-1], path=p, size=len(v))
            for p, v in sorted(self.sandbox.store.items())
            if p.startswith(prefix)
        ]


class FakeSandbox:
    registry: dict[str, "FakeSandbox"] = {}
    created: list[dict[str, object]] = []
    connects: list[str] = []

    def __init__(self, sandbox_id: str, metadata: dict[str, str] | None = None) -> None:
        self.sandbox_id = sandbox_id
        self.state = "running"
        self.metadata = metadata or {}
        self.timeouts: list[int] = []
        self.store: dict[str, bytes] = {}
        self.dirs: set[str] = set()
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.commands = FakeCommands(self)
        self.files = FakeFiles(self)

    @classmethod
    def reset(cls) -> None:
        cls.registry = {}
        cls.created = []
        cls.connects = []

    @classmethod
    def create(cls, **kwargs: object) -> "FakeSandbox":
        cls.created.append(dict(kwargs))
        sandbox = cls("sbx-e2b", metadata=dict(kwargs.get("metadata") or {}))
        cls.registry[sandbox.sandbox_id] = sandbox
        return sandbox

    @classmethod
    def connect(cls, sandbox_id: str, **kwargs: object) -> "FakeSandbox":
        cls.connects.append(sandbox_id)
        sandbox = cls.registry[sandbox_id]
        sandbox.state = "running"
        return sandbox

    @classmethod
    def list(cls, limit: int | None = None, **kwargs: object) -> FakePaginator:
        return FakePaginator([FakeInfo(sid, state=s.state, metadata=s.metadata) for sid, s in cls.registry.items()])

    def get_info(self, sandbox_id: str | None = None, **kwargs: object) -> FakeInfo:
        # The SDK exposes get_info both on an instance and on the class with an
        # id (class_method_variant); mirror both so the direct lookup is tested.
        sid = self if isinstance(self, str) else self.sandbox_id
        target = FakeSandbox.registry.get(sid)
        if target is None:
            raise FakeNotFound(f"sandbox {sid} not found")
        return FakeInfo(target.sandbox_id, state=target.state, metadata=target.metadata)

    def set_timeout(self, timeout: int) -> None:
        self.timeouts.append(int(timeout))

    def pause(self) -> bool:
        self.state = "paused"
        return True

    def kill(self) -> bool:
        self.state = "deleted"
        FakeSandbox.registry.pop(self.sandbox_id, None)
        return True

    def get_host(self, port: int) -> str:
        return f"{port}-{self.sandbox_id}.e2b.app"


def make_backend(**kwargs: object) -> E2BBackend:
    FakeSandbox.reset()
    return E2BBackend("e2b_test_key", sandbox_cls=FakeSandbox, **kwargs)


def make_computer(tmp_path: Path, backend: E2BBackend) -> CloudComputer:
    budget = CloudBudget(
        tmp_path / "budget.json",
        config=CloudBudgetConfig(free_hours=20.0, reserve_hours=0.0, provider="E2B"),
    )
    return CloudComputer(
        backend,
        budget,
        tmp_path / "cloud.json",
        project_id="p-test",
        config=CloudConfig(bootstrap=False, probe_preview=False),
    )


def test_create_uses_pause_lifecycle_and_caps_session() -> None:
    backend = make_backend(session_seconds=3600)
    sandbox = backend.create_sandbox(
        template="base",
        name="freeagent-demo",
        ttl_seconds=7 * 24 * 3600,
        labels={"project": "p1"},
        metadata={"managed_by": "freeagent"},
    )
    assert sandbox["id"] == "sbx-e2b"
    assert sandbox["state"] == "running"
    kwargs = FakeSandbox.created[-1]
    assert kwargs["template"] == "base"
    assert kwargs["timeout"] == 3600
    assert kwargs["lifecycle"] == {
        "on_timeout": "pause",
        "auto_resume": False,
        "paused_retention": 7 * 24 * 3600,
    }
    assert kwargs["metadata"]["project"] == "p1"
    assert kwargs["api_key"] == "e2b_test_key"


def test_computer_exec_files_pause_and_resume(tmp_path: Path) -> None:
    backend = make_backend()
    computer = make_computer(tmp_path, backend)

    created = computer.ensure_running()
    assert created["state"] == "running"

    result = computer.exec("echo hello")
    assert result.exit_code == 0
    assert "ran: echo hello" in result.stdout

    written = computer.write_file("hello.txt", "hello")
    assert written["path"] == "/home/user/app/hello.txt"
    assert computer.read_file("hello.txt") == "hello"
    assert computer.list_files(".")[0]["path"].endswith("hello.txt")

    paused = computer.pause()
    assert paused["state"] == "paused"
    assert FakeSandbox.registry["sbx-e2b"].state == "paused"

    resumed = computer.ensure_running()
    assert resumed["state"] == "running"
    assert "sbx-e2b" in FakeSandbox.connects


def test_status_does_not_wake_a_paused_sandbox() -> None:
    backend = make_backend()
    backend.create_sandbox()
    FakeSandbox.registry["sbx-e2b"].state = "paused"
    connects = len(FakeSandbox.connects)

    status = backend.get_sandbox("sbx-e2b")

    assert status["state"] == "paused"
    assert len(FakeSandbox.connects) == connects


def test_get_sandbox_uses_direct_info_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = make_backend()
    backend.create_sandbox()

    def fail_list(*args: object, **kwargs: object) -> None:
        raise AssertionError("get_sandbox must not scan the list endpoint")

    monkeypatch.setattr(FakeSandbox, "list", classmethod(fail_list))

    assert backend.get_sandbox("sbx-e2b")["state"] == "running"


def test_get_sandbox_falls_back_to_list_when_direct_lookup_is_unavailable() -> None:
    class InstanceOnlySandbox(FakeSandbox):
        def get_info(self, *args: object, **kwargs: object) -> FakeInfo:
            raise AttributeError("instance-only fake")

    FakeSandbox.reset()
    backend = E2BBackend("e2b_test_key", sandbox_cls=InstanceOnlySandbox)
    backend.create_sandbox()

    assert backend.get_sandbox("sbx-e2b")["state"] == "running"


def test_follow_up_does_not_create_a_second_sandbox_when_list_lags(tmp_path: Path) -> None:
    class LaggingListSandbox(FakeSandbox):
        @classmethod
        def list(cls, limit: int | None = None, **kwargs: object) -> FakePaginator:
            return FakePaginator([])

    FakeSandbox.reset()
    backend = E2BBackend("e2b_test_key", sandbox_cls=LaggingListSandbox)
    computer = make_computer(tmp_path, backend)

    first = computer.ensure_running()
    second = computer.ensure_running()

    assert second["id"] == first["id"]
    assert len(LaggingListSandbox.created) == 1


def test_delete_is_idempotent_when_sandbox_is_already_gone() -> None:
    backend = make_backend()
    backend.create_sandbox()
    FakeSandbox.registry.clear()

    assert backend.delete_sandbox("sbx-e2b") == {"id": "sbx-e2b", "state": "deleted"}


def test_start_server_exposes_https_and_logs(tmp_path: Path) -> None:
    backend = make_backend()
    computer = make_computer(tmp_path, backend)
    computer.ensure_running()

    info = computer.start_server("python -m http.server 8000", 8000, probe=False)
    assert info["url"] == "https://8000-sbx-e2b.e2b.app"
    assert info["command_id"].startswith("bg:")
    assert 3600 in FakeSandbox.registry["sbx-e2b"].timeouts

    logs = computer.logs(info["command_id"])
    assert logs["running"] is True
    assert "server started" in logs["output"]


def test_command_exit_is_a_result_not_an_exception(tmp_path: Path) -> None:
    backend = make_backend()
    computer = make_computer(tmp_path, backend)
    computer.ensure_running()
    result = computer.exec("exit 3")
    assert result.exit_code == 3
    assert result.stderr == "bad command"


def test_errors_redact_api_key() -> None:
    class AuthenticationException(Exception):
        pass

    class BrokenSandbox(FakeSandbox):
        @classmethod
        def list(cls, **kwargs: object) -> FakePaginator:
            raise AuthenticationException("bad key e2b_test_key")

    backend = E2BBackend("e2b_test_key", sandbox_cls=BrokenSandbox)
    with pytest.raises(E2BError) as info:
        backend.account()
    assert info.value.status == 401
    assert "e2b_test_key" not in str(info.value)
    assert "[redacted]" in str(info.value)


def test_switching_provider_resets_old_sandbox_state(tmp_path: Path) -> None:
    state = tmp_path / "cloud.json"
    state.write_text(
        json.dumps({"provider": "taskcloud", "sandbox_id": "old-taskcloud-id", "state": "running"}),
        encoding="utf-8",
    )
    backend = make_backend()
    computer = make_computer(tmp_path, backend)
    assert computer._state["sandbox_id"] is None
    assert computer._state["provider"] == "e2b"
    created = computer.ensure_running()
    assert created["id"] == "sbx-e2b"


def test_legacy_state_without_provider_is_treated_as_taskcloud(tmp_path: Path) -> None:
    state = tmp_path / "cloud.json"
    state.write_text(
        json.dumps({"sandbox_id": "old-taskcloud-id", "state": "running"}),
        encoding="utf-8",
    )
    computer = make_computer(tmp_path, make_backend())

    assert computer._state["sandbox_id"] is None
    assert computer._state["provider"] == "e2b"


def test_service_auto_selects_e2b_without_taskcloud_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TASKCLOUD_API_KEY", raising=False)
    monkeypatch.setenv("E2B_API_KEY", "e2b_test_key")
    monkeypatch.delenv("FREEAGENT_CLOUD_BACKEND", raising=False)
    config = CloudServiceConfig.from_env()
    assert config.backend == "auto"
    assert config.enabled is True

    service = CloudService(tmp_path / "data", config=config)
    assert service.provider == "e2b"
    assert service.enabled is True
    assert service.backend.api_key == "e2b_test_key"
    assert service.budget.path.name == "budget-e2b.json"

    status = service.status("p1", tmp_path / "project")
    assert status["enabled"] is True
    assert status["provider"] == "e2b"
    assert status["state"] is None
    assert service.tools_for("p1", tmp_path / "project") is not None


def test_service_explicit_taskcloud_wins_over_e2b(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TASKCLOUD_API_KEY", "taskcloud_sk_test")
    monkeypatch.setenv("E2B_API_KEY", "e2b_test_key")
    monkeypatch.setenv("FREEAGENT_CLOUD_BACKEND", "auto")
    service = CloudService(tmp_path / "data", config=CloudServiceConfig.from_env())
    assert service.provider == "taskcloud"

    config = CloudServiceConfig.from_env()
    config.backend = "e2b"
    service = CloudService(tmp_path / "data2", config=config)
    assert service.provider == "e2b"


def test_service_requires_selected_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TASKCLOUD_API_KEY", raising=False)
    monkeypatch.delenv("E2B_API_KEY", raising=False)
    monkeypatch.setenv("FREEAGENT_CLOUD_BACKEND", "e2b")
    config = CloudServiceConfig.from_env()
    assert config.enabled is False
    service = CloudService(tmp_path / "data", config=config)
    assert service.enabled is False
    status = service.status("p1", tmp_path / "project")
    assert status["provider"] == "e2b"
    assert "E2B_API_KEY" in status["reason"]


def test_remote_path_guard() -> None:
    assert safe_remote_path("a.txt", root="/home/user/app") == "/home/user/app/a.txt"
    with pytest.raises(ValueError):
        safe_remote_path("../../etc/passwd", root="/home/user/app")


def test_api_endpoints_use_e2b_provider(tmp_path: Path) -> None:
    backend = make_backend()
    service = CloudService(
        tmp_path / "cloud-data",
        config=CloudServiceConfig(enabled=True, e2b_bootstrap=False, probe_preview=False),
        backend=backend,
    )
    cfg = ServerConfig(data_dir=tmp_path / "server-data", admin_password=SERVER_PASSWORD)
    cfg.ensure_dirs()
    app = create_app(cfg, cloud=service)
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD}
        )
        assert login.status_code == 200
        project_id = make_project(client)
        health = client.get("/api/health").json()
        assert health["cloud_provider"] == "e2b"
        assert health["browser_available"] is True

        status = client.get(f"/api/projects/{project_id}/cloud").json()
        assert status["enabled"] is True
        assert status["provider"] == "e2b"

        ensured = client.post(f"/api/projects/{project_id}/cloud/ensure")
        assert ensured.status_code == 200, ensured.text
        assert ensured.json()["sandbox_id"] == "sbx-e2b"

        executed = client.post(
            f"/api/projects/{project_id}/cloud/exec",
            json={"command": "echo api", "timeout_seconds": 30},
        )
        assert executed.status_code == 200, executed.text
        assert "ran: echo api" in executed.json()["stdout"]

        paused = client.post(f"/api/projects/{project_id}/cloud/pause")
        assert paused.status_code == 200, paused.text
        assert paused.json()["state"] == "paused"


def test_account_lists_sandboxes_without_creating() -> None:
    backend = make_backend()
    backend.create_sandbox()

    account = backend.account()

    assert account["provider"] == "e2b"
    assert "paused sandboxes stop billing" in account["note"]
    assert len(FakeSandbox.registry) == 1


def test_auto_keeps_taskcloud_when_both_keys_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TASKCLOUD_API_KEY", "tc_test")
    monkeypatch.setenv("E2B_API_KEY", "e2b_test")
    monkeypatch.delenv("FREEAGENT_CLOUD_BACKEND", raising=False)

    service = CloudService(tmp_path / "cloud-data", config=CloudServiceConfig.from_env())

    assert service.provider == "taskcloud"


def test_explicit_backend_wins_over_auto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TASKCLOUD_API_KEY", "tc_test")
    monkeypatch.setenv("E2B_API_KEY", "e2b_test")
    monkeypatch.setenv("FREEAGENT_CLOUD_BACKEND", "e2b")

    service = CloudService(tmp_path / "cloud-data", config=CloudServiceConfig.from_env())

    assert service.provider == "e2b"
    assert service.budget.path.name == "budget-e2b.json"


def test_create_forwards_idempotency_key() -> None:
    backend = make_backend()
    backend.create_sandbox(idempotency_key="attempt-1")

    assert FakeSandbox.created[-1]["idempotency_key"] == "attempt-1"

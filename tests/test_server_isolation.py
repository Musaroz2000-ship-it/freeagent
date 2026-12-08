"""Namespace isolation for the local terminal and the preview server.

The allowlist is not a security boundary: ``python3 -c``, ``node -e``,
``find -exec`` and ``git -c alias.x=!cmd`` all execute arbitrary code. These
tests check the real boundary -- the bubblewrap sandbox -- and the fail-closed
behaviour when no sandbox can be built.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from freeagent.server.config import ServerConfig
from freeagent.isolation import (
    SANDBOX_ENV,
    BubblewrapIsolation,
    IsolationUnavailable,
    UnavailableIsolation,
    detect_isolation,
)
from freeagent.server.sandbox import TerminalSandbox, _validate_preview_argv
from tests.conftest import make_project

CANARY = "sk-or-v1-canary-must-never-leak"


# -- probe -----------------------------------------------------------------


def test_missing_bubblewrap_is_reported(monkeypatch):
    backend = detect_isolation(which=lambda name: None, runner=lambda *_: (0, ""))
    assert backend.available is False
    assert backend.name == "none"
    assert "bubblewrap" in (backend.reason or "")
    with pytest.raises(IsolationUnavailable):
        backend.wrap(Path("/tmp"), ["/bin/true"])


def test_broken_namespaces_disable_the_terminal(monkeypatch):
    def runner(args, env):
        return 1, "bwrap: setting up uid map: Permission denied"

    backend = detect_isolation(which=lambda name: "/usr/bin/bwrap", runner=runner)
    assert backend.available is False
    assert "Permission denied" in (backend.reason or "")
    assert "user namespaces" in (backend.reason or "")


def test_working_probe_enables_bubblewrap():
    def runner(args, env):
        if list(args)[-1] == "--version":
            return 0, "bubblewrap 0.12.0"
        return 0, ""

    backend = detect_isolation(which=lambda name: "/usr/bin/bwrap", runner=runner)
    assert backend.available is True
    assert backend.name == "bubblewrap"
    assert backend.describe()["version"] == "bubblewrap 0.12.0"


def test_probe_runs_the_real_sandbox_layout():
    seen: list[list[str]] = []

    def runner(args, env):
        seen.append(list(args))
        return 0, ""

    detect_isolation(which=lambda name: "/usr/bin/bwrap", runner=runner)
    probe = seen[0]
    assert "--unshare-pid" in probe
    assert "--proc" in probe
    assert "--clearenv" in probe
    assert "--cap-drop" in probe


# -- command line ----------------------------------------------------------


def _wrap(tmp_path: Path, *, network: bool = True, extra_env=None) -> list[str]:
    backend = BubblewrapIsolation("/usr/bin/bwrap")
    return backend.wrap(tmp_path, ["python3", "-c", "print(1)"], network=network, extra_env=extra_env)


def test_wrap_creates_namespaces_and_mounts_the_workspace(tmp_path):
    args = _wrap(tmp_path)
    joined = " ".join(args)
    assert "--unshare-pid" in args
    assert "--unshare-ipc" in args
    assert "--unshare-uts" in args
    assert "--proc" in args and "/proc" in args
    assert "--clearenv" in args
    assert "--cap-drop" in args
    assert "--die-with-parent" in args
    assert "--bind" in args and str(tmp_path.resolve()) in args
    assert "--chdir" in args
    assert "--" in args
    assert "print(1)" in args
    # The host root is never mounted, so the data dir stays invisible.
    assert "--ro-bind / /" not in joined
    assert args.index("--") < args.index("python3")


def test_wrap_unshares_the_network_only_when_asked(tmp_path):
    assert "--unshare-net" not in _wrap(tmp_path, network=True)
    assert "--unshare-net" in _wrap(tmp_path, network=False)


def test_wrap_sets_a_clean_child_environment(tmp_path):
    args = _wrap(tmp_path, extra_env={"PORT": "8123"})
    assert "--setenv" in args
    assert "HOME" in args and str(tmp_path.resolve()) in args
    assert "PORT" in args and "8123" in args
    # PATH is fixed, never inherited from the server process.
    index = args.index("PATH")
    assert args[index + 1] == SANDBOX_ENV["PATH"]


def test_launcher_environment_never_contains_server_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", CANARY)
    monkeypatch.setenv("FREEAGENT_ADMIN_PASSWORD", CANARY)
    env = BubblewrapIsolation("/usr/bin/bwrap").env(tmp_path)
    assert CANARY not in " ".join(env.values())
    assert set(env) <= set(SANDBOX_ENV)


def test_spawn_passes_the_clean_environment_to_the_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", CANARY)
    captured: dict[str, object] = {}

    class FakeProc:
        args: list[str] = []
        pid = 1
        returncode = 0
        stdout = None

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def fake_popen(args, **kwargs):
        captured["args"] = list(args)
        captured["env"] = dict(kwargs.get("env") or {})
        return FakeProc()

    monkeypatch.setattr("freeagent.server.sandbox.subprocess.Popen", fake_popen)
    config = ServerConfig(data_dir=tmp_path / "data", terminal_timeout=1)
    sandbox = TerminalSandbox(config, isolation=BubblewrapIsolation("/usr/bin/bwrap"))
    sandbox._spawn(tmp_path, "echo hi")
    env = captured["env"]
    assert CANARY not in " ".join(str(v) for v in env.values())
    assert "--unshare-pid" in captured["args"]


# -- fail closed -----------------------------------------------------------


def _disabled_app(server_factory):
    return server_factory(isolation=UnavailableIsolation("test host has no sandbox"))


def test_terminal_refuses_to_run_without_isolation(server_factory):
    client = _disabled_app(server_factory)
    project_id = make_project(client)
    status = client.get(f"/api/projects/{project_id}/terminal").json()["terminal"]
    assert status["enabled"] is False
    assert "cloud computer" in status["reason"]

    marker = Path(client.app.state.services.projects.workspace_dir(project_id)) / "ran.txt"
    response = client.post(
        f"/api/projects/{project_id}/terminal/execute",
        json={"command": f"touch {marker.name}"},
    )
    assert response.status_code == 503
    assert "cloud computer" in response.json()["detail"]
    assert not marker.exists(), "a disabled terminal must not execute anything"


def test_terminal_stream_refuses_without_isolation(server_factory):
    client = _disabled_app(server_factory)
    project_id = make_project(client)
    response = client.post(
        f"/api/projects/{project_id}/terminal/stream", json={"command": "echo hi"}
    )
    assert response.status_code == 503


def test_preview_refuses_without_isolation(server_factory):
    client = _disabled_app(server_factory)
    project_id = make_project(client)
    response = client.post(f"/api/projects/{project_id}/preview/start", json={})
    assert response.status_code == 503


def test_health_reports_the_terminal_state(server_factory):
    client = _disabled_app(server_factory)
    terminal = client.get("/api/health").json()["terminal"]
    assert terminal["enabled"] is False
    assert terminal["backend"] == "none"
    assert terminal["reason"]


def test_explicit_switch_off_disables_the_terminal(server_factory):
    client = server_factory(terminal_enabled=False)
    project_id = make_project(client)
    response = client.post(
        f"/api/projects/{project_id}/terminal/execute", json={"command": "echo hi"}
    )
    assert response.status_code == 503
    assert "FREEAGENT_TERMINAL" in response.json()["detail"]


# -- policy (defence in depth, not the boundary) ---------------------------


def test_absolute_paths_outside_the_workspace_are_refused(server):
    project_id = make_project(server)
    response = server.post(
        f"/api/projects/{project_id}/terminal/execute", json={"command": "cat /etc/passwd"}
    )
    assert response.status_code == 403
    assert "leaves the project workspace" in response.json()["detail"]


def test_relative_traversal_out_of_the_workspace_is_refused(server):
    project_id = make_project(server)
    for command in ("cat ../outside.txt", "cat ../../freeagent.db", "head -1 ../data/freeagent.db"):
        response = server.post(
            f"/api/projects/{project_id}/terminal/execute", json={"command": command}
        )
        assert response.status_code == 403, command


def test_shell_syntax_is_refused(server):
    project_id = make_project(server)
    for command in ("ls; cat /etc/passwd", "cat $(echo /etc/passwd)"):
        response = server.post(
            f"/api/projects/{project_id}/terminal/execute", json={"command": command}
        )
        assert response.status_code == 403, command


def test_preview_cannot_serve_an_absolute_directory(server):
    project_id = make_project(server)
    response = server.post(
        f"/api/projects/{project_id}/preview/start",
        json={"command": "python -m http.server 8000 --directory /etc"},
    )
    assert response.status_code == 400


def test_preview_cannot_serve_a_relative_escape(server):
    project_id = make_project(server)
    response = server.post(
        f"/api/projects/{project_id}/preview/start",
        json={"command": "python -m http.server 8000 --directory ../../.."},
    )
    assert response.status_code == 400


def test_preview_directory_validation_blocks_escapes(tmp_path):
    (tmp_path / "site").mkdir()
    for argv in (
        ["python", "-m", "http.server", "--directory", ".."],
        ["python", "-m", "http.server", "--directory=../.."],
        ["python", "-m", "http.server", "-d", "/etc"],
        ["python", "-m", "http.server", "--dir", "/"],
    ):
        with pytest.raises(Exception):
            _validate_preview_argv(argv, tmp_path)
    _validate_preview_argv(["python", "-m", "http.server", "--directory", "site"], tmp_path)
    _validate_preview_argv(["python", "-m", "http.server", "--directory", "."], tmp_path)


def test_preview_bind_validation_requires_loopback(tmp_path):
    for value in ("0.0.0.0", "::", "192.168.1.10"):
        with pytest.raises(Exception):
            _validate_preview_argv(["python", "-m", "http.server", "--bind", value], tmp_path)
    _validate_preview_argv(["python", "-m", "http.server", "--bind", "127.0.0.1"], tmp_path)


def test_preview_cannot_bind_a_public_interface(server):
    project_id = make_project(server)
    response = server.post(
        f"/api/projects/{project_id}/preview/start",
        json={"command": "python -m http.server 8000 --bind 0.0.0.0"},
    )
    assert response.status_code == 400
    assert "loopback" in response.json()["detail"]


# -- real sandbox (skipped when the host cannot create namespaces) ---------

real_sandbox = pytest.mark.skipif(
    not detect_isolation().available,
    reason="this host cannot create the namespaces bubblewrap needs",
)


@pytest.fixture
def sandboxed(tmp_path):
    config = ServerConfig(data_dir=tmp_path / "data", terminal_timeout=30)
    config.ensure_dirs()
    sandbox = TerminalSandbox(config, isolation=detect_isolation())
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return sandbox, workspace, config


def _run(sandbox, workspace, command):
    return sandbox.run("p1", workspace, command)


@real_sandbox
def test_sandbox_hides_the_data_directory(sandboxed):
    sandbox, workspace, config = sandboxed
    secret = config.data_dir / "admin-password.txt"
    secret.write_text("admin:top-secret\n", encoding="utf-8")
    result = _run(sandbox, workspace, f'python3 -c "print(open({str(secret)!r}).read())"')
    assert result.exit_code != 0
    assert "top-secret" not in result.output


@real_sandbox
def test_sandbox_clears_the_server_environment(sandboxed, monkeypatch):
    sandbox, workspace, _ = sandboxed
    monkeypatch.setenv("OPENROUTER_API_KEY", CANARY)
    result = _run(
        sandbox,
        workspace,
        'python3 -c "import os;print(os.environ.get(\'OPENROUTER_API_KEY\', \'absent\'))"',
    )
    assert result.output.strip() == "absent"


@real_sandbox
def test_sandbox_hides_the_server_process(sandboxed, monkeypatch):
    sandbox, workspace, _ = sandboxed
    monkeypatch.setenv("OPENROUTER_API_KEY", CANARY)
    result = _run(
        sandbox,
        workspace,
        'python3 -c "import glob;print(open(glob.glob(\'/proc/[0-9]*/environ\')[0], \'rb\').read())"',
    )
    assert CANARY not in result.output


@real_sandbox
def test_sandbox_keeps_the_workspace_writable(sandboxed):
    sandbox, workspace, _ = sandboxed
    result = _run(sandbox, workspace, 'python3 -c "open(\'made.txt\',\'w\').write(\'ok\')"')
    assert result.exit_code == 0
    assert (workspace / "made.txt").read_text() == "ok"


@real_sandbox
def test_sandbox_blocks_the_network_when_disabled(sandboxed):
    sandbox, workspace, _ = sandboxed
    sandbox.config.terminal_network = False
    result = _run(
        sandbox,
        workspace,
        'python3 -c "import socket;socket.create_connection((\'1.1.1.1\',53),2)"',
    )
    assert result.exit_code != 0

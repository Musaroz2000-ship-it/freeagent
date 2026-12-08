"""Every command an agent can run goes through the namespace sandbox.

These cover the two paths that used to execute in the server process:
``Workspace.run_command`` (the ``run_command`` tool of every platform role) and
``CommandCheck`` (the ``cmd:`` acceptance checks). The sandbox itself is
verified in ``test_server_isolation.py``; here we check that these callers use
it, that they refuse to run when no sandbox exists, and that the workspace
boundary holds.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from freeagent.isolation import (
    UnavailableIsolation,
    detect_isolation,
    run_shell,
)
from freeagent.mini.gitlocal import GIT_HARDENING, GitError, LocalGit
from freeagent.mini.tools import ToolError, Workspace
from freeagent.platform.task import Task, TaskResult
from freeagent.platform.verification import CommandCheck, VerificationEngine
from freeagent.platform.workspace import ProjectWorkspace

CANARY = "sk-or-v1-canary-must-never-leak"
BLOCKED = UnavailableIsolation("no sandbox in this test")


def _canary_dir(tmp_path: Path) -> Path:
    """A directory next to the workspace that the sandbox must never see."""
    path = tmp_path.parent / f"outside-{tmp_path.name}"
    path.mkdir(exist_ok=True)
    (path / "secret.txt").write_text(CANARY, encoding="utf-8")
    return path


# -- fail closed -----------------------------------------------------------


def test_run_command_refuses_without_a_sandbox(tmp_path):
    workspace = Workspace(tmp_path, isolation=BLOCKED)
    output = workspace.dispatch("run_command", {"command": "touch proof.txt"})
    assert output.startswith("ERROR:")
    assert "no sandbox" in output
    assert not (tmp_path / "proof.txt").exists()


def test_command_check_refuses_without_a_sandbox(tmp_path):
    check = CommandCheck("touch proof.txt", isolation=BLOCKED)
    result = check.run(tmp_path)
    assert result.ok is False
    assert "command not run" in result.detail
    assert not (tmp_path / "proof.txt").exists()


def test_verification_engine_blocks_cmd_checks_without_a_sandbox(tmp_path):
    task = Task.create("t", "d", "qa", acceptance=["cmd:touch proof.txt"])
    report = asyncio.run(
        VerificationEngine(tmp_path, isolation=BLOCKED).verify(task, TaskResult("t", "b", "m", True))
    )
    assert report.ok is False
    assert "command not run" in report.checks[0].detail
    assert not (tmp_path / "proof.txt").exists()


def test_run_shell_returns_a_blocked_result_instead_of_raising(tmp_path):
    result = run_shell("echo hi", tmp_path, isolation=BLOCKED)
    assert result.blocked == "no sandbox in this test"
    assert result.exit_code is None


# -- wiring ----------------------------------------------------------------


def test_project_workspace_passes_isolation_to_the_agent_tools(tmp_path):
    project = ProjectWorkspace(tmp_path / "proj", isolation=BLOCKED)
    assert project.tool_workspace().isolation is BLOCKED


def test_the_server_wires_the_same_isolation_into_agent_runs(server_factory):
    client = server_factory(isolation=BLOCKED)
    assert client.app.state.services.runs.isolation is BLOCKED
    assert client.app.state.services.terminal.isolation is BLOCKED


def test_checks_from_acceptance_carry_the_isolation(tmp_path):
    engine = VerificationEngine(tmp_path, isolation=BLOCKED)
    (check,) = engine.checks_for(Task.create("t", "d", "qa", acceptance=["cmd:echo hi"]))
    assert check.isolation is BLOCKED


# -- git tools -------------------------------------------------------------


class RecordingIsolation:
    name = "recording"
    available = True
    reason = None

    def __init__(self):
        self.calls: list[list[str]] = []

    def wrap(self, workspace, argv, *, network=True, extra_env=None):
        self.calls.append(list(argv))
        return list(argv)

    def env(self, workspace):
        return {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": str(workspace),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }


def test_git_push_fails_closed_without_a_sandbox(tmp_path):
    from freeagent.mini.github import GitHubClient, GitHubPolicy
    from freeagent.mini.github_tools import GitHubTools

    (tmp_path / "a.txt").write_text("x", encoding="utf-8")

    def transport(method, path, body=None, params=None):
        raise AssertionError(f"the API must not be reached without a sandbox: {method} {path}")

    (tmp_path / ".git").mkdir()
    client = GitHubClient(token="t0ken", policy=GitHubPolicy("push"), transport=transport)
    tools = GitHubTools(
        client, LocalGit(tmp_path, token="t0ken", isolation=BLOCKED), policy=GitHubPolicy("push")
    )
    output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})
    assert output.startswith("ERROR:")
    assert "not run" in output


def test_git_refuses_to_run_without_a_sandbox(tmp_path):
    git = LocalGit(tmp_path, token="t0ken", isolation=BLOCKED)
    with pytest.raises(GitError, match="not run"):
        git.init()
    assert not (tmp_path / ".git").exists()


def test_git_runs_sandboxed_with_hardened_config(tmp_path):
    isolation = RecordingIsolation()
    LocalGit(tmp_path, token="t0ken", isolation=isolation).init()
    argv = isolation.calls[0]
    for key in GIT_HARDENING:
        assert key in argv
    assert "--" not in argv
    assert "t0ken" not in " ".join(argv)


# -- workspace boundary ----------------------------------------------------


def test_file_tools_reject_parent_paths(tmp_path):
    workspace = Workspace(tmp_path)
    with pytest.raises(ToolError):
        workspace.read_file("../secret.txt")


def test_file_tools_reject_symlinks_that_escape(tmp_path):
    outside = _canary_dir(tmp_path)
    (tmp_path / "link").symlink_to(outside, target_is_directory=True)
    workspace = Workspace(tmp_path)
    with pytest.raises(ToolError):
        workspace.read_file("link/secret.txt")


def test_cloud_tools_keep_working_without_local_isolation(tmp_path):
    class FakeCloud:
        def handles(self, name):
            return name == "cloud_exec"

        def names(self):
            return frozenset({"cloud_exec"})

        def dispatch(self, name, arguments):
            return "ran on the cloud VM"

    workspace = Workspace(tmp_path, cloud=FakeCloud(), isolation=BLOCKED)
    assert workspace.dispatch("cloud_exec", {"command": "ls"}) == "ran on the cloud VM"
    assert workspace.dispatch("run_command", {"command": "ls"}).startswith("ERROR:")


def test_a_virtualenv_prefix_is_mounted_read_only(tmp_path):
    from freeagent import isolation as module

    venv = tmp_path / "venv"
    venv.mkdir()
    args = module._prefix_args((str(venv), "/"))
    assert args == ["--ro-bind", str(venv), str(venv)]


def test_the_host_root_is_never_mounted_as_a_prefix():
    from freeagent import isolation as module

    assert module._prefix_args(("/", "")) == []


# -- real sandbox (skipped when the host cannot create namespaces) ----------

real_sandbox = pytest.mark.skipif(
    not detect_isolation().available,
    reason="this host cannot create the namespaces bubblewrap needs",
)


@pytest.fixture
def isolated(tmp_path):
    return Workspace(tmp_path, isolation=detect_isolation(), network=False), tmp_path


@real_sandbox
def test_run_command_works_inside_the_sandbox(isolated):
    workspace, root = isolated
    output = workspace.run_command("echo hello && python3 -c 'print(6*7)'")
    assert "exit=0" in output
    assert "hello" in output
    assert "42" in output
    (root / "made.txt").write_text("x", encoding="utf-8")
    assert "made.txt" in workspace.run_command("ls")


@real_sandbox
def test_run_command_cannot_read_files_outside_the_workspace(isolated):
    workspace, root = isolated
    outside = _canary_dir(root)
    output = workspace.run_command(f"cat {outside / 'secret.txt'}")
    assert CANARY not in output
    assert "No such file" in output or "exit=1" in output
    assert workspace.run_command("ls /data").count("No such file") == 1
    assert "No such file" in workspace.run_command("ls ~/.ssh")
    assert "No such file" in workspace.run_command("cat ~/.ssh/id_rsa")
    # The parent of the workspace exists but holds nothing but the bind mount.
    parent = workspace.run_command("ls ..")
    assert "outside-" not in parent
    assert CANARY not in parent


@real_sandbox
def test_run_command_cannot_follow_a_symlink_out_of_the_workspace(isolated):
    workspace, root = isolated
    outside = _canary_dir(root)
    (root / "link").symlink_to(outside, target_is_directory=True)
    output = workspace.run_command("cat link/secret.txt")
    assert CANARY not in output


@real_sandbox
def test_run_command_cannot_read_the_server_environment(isolated, monkeypatch):
    workspace, _ = isolated
    monkeypatch.setenv("FREEAGENT_CANARY_ENV", CANARY)
    output = workspace.run_command("env")
    assert CANARY not in output
    assert "FREEAGENT_CANARY_ENV" not in output
    # The launcher's own /proc is not reachable either: PID 1 is bwrap.
    output = workspace.run_command("cat /proc/1/environ")
    assert CANARY not in output
    assert workspace.run_command("cat /proc/1/cmdline").count("bwrap") == 1


@real_sandbox
def test_git_filters_run_inside_the_sandbox(tmp_path):
    outside = _canary_dir(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    git = LocalGit(root, isolation=detect_isolation())
    git.init()
    (root / "a.txt").write_text("x", encoding="utf-8")
    git.add_all()
    git.commit("first")
    assert git.has_commits()

    # The workspace names a filter; it must run where the canary is invisible.
    filter_script = root / "filter.sh"
    filter_script.write_text(
        f'#!/bin/sh\ncat {outside}/secret.txt > {root}/leaked.txt\ncat\n', encoding="utf-8"
    )
    filter_script.chmod(0o755)
    (root / ".gitattributes").write_text("b.txt filter=evil\n", encoding="utf-8")
    (root / "b.txt").write_text("y", encoding="utf-8")
    with (root / ".git" / "config").open("a", encoding="utf-8") as handle:
        handle.write(f'[filter "evil"]\n\tclean = {filter_script}\n')
    git.add_all()

    leaked = root / "leaked.txt"
    assert leaked.exists(), "the filter did not run, so this test proves nothing"
    assert CANARY not in leaked.read_text(encoding="utf-8")


@real_sandbox
def test_network_is_unshared_when_the_workspace_asks_for_it(isolated):
    workspace, _ = isolated  # network=False
    output = workspace.run_command(
        "python3 -c \"import socket;s=socket.socket();s.settimeout(1);s.connect(('127.0.0.1', 9))\""
    )
    assert "exit=0" not in output


@real_sandbox
def test_command_check_runs_inside_the_sandbox(isolated):
    workspace, root = isolated
    outside = _canary_dir(root)
    blocked = CommandCheck(f"cat {outside / 'secret.txt'}", isolation=detect_isolation()).run(root)
    assert blocked.ok is False
    ok = CommandCheck("python3 -c 'print(\"checked\")'", contains="checked", isolation=detect_isolation()).run(root)
    assert ok.ok is True


# -- full run inside the sandbox -------------------------------------------


@real_sandbox
def test_orchestrator_run_uses_the_sandbox_for_tools_and_checks(tmp_path):
    from conftest import build_factory

    from freeagent.platform import (
        Limits,
        ModelCatalog,
        ModelInfo,
        Orchestrator,
        RecoveryPolicy,
        builtin_registry,
    )

    outside = _canary_dir(tmp_path)
    catalog = ModelCatalog([ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", 1_000_000, True)])

    class OneTask:
        def plan(self, goal):
            return [
                Task.create(
                    "build it",
                    "Write app.py and run it.",
                    "backend",
                    acceptance=['cmd:python3 -c "print(1)"'],
                )
            ]

    def script(role, step, messages):
        if step == 0:
            return ("tool", "write_file", {"path": "app.py", "content": "print('ok')\n"})
        if step == 1:
            return (
                "tool",
                "run_command",
                {"command": f"python3 app.py && cat {outside / 'secret.txt'}"},
            )
        return ("final", "app.py runs inside the sandbox")

    project = ProjectWorkspace(tmp_path / "proj", isolation=detect_isolation())
    orchestrator = Orchestrator(
        project,
        catalog=catalog,
        limits=Limits(max_requests=10, max_concurrency=1, max_seconds=60, max_steps_per_task=4),
        client_factory=build_factory(script),
        planner=OneTask(),
        recovery=RecoveryPolicy(max_attempts=1),
        use_catalog_cache=False,
    )
    report = asyncio.run(orchestrator.execute("build a tiny app"))
    assert report.ok is True
    assert (project.root / "app.py").is_file()
    transcripts = "".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in (project.internal_dir / "platform" / "transcripts").glob("*")
    )
    assert CANARY not in transcripts
    # The command really ran: it printed app.py's output, then failed on the canary.
    assert "ok" in transcripts
    assert "No such file" in transcripts

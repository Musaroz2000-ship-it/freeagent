import subprocess

import pytest

from freeagent.mini.github import GitHubClient, GitHubPolicy
from freeagent.mini.github_tools import GitHubTools
from freeagent.mini.gitlocal import LocalGit
from freeagent.mini.tools import Workspace

TOKEN = "ghp_tools_token_1234567890"
LOCAL_TOOLS = {"write_file", "read_file", "edit_file", "list_files", "run_command"}


def make_tools(tmp_path, mode="read", transport=None, push_auth=True):
    def default_transport(method, path, body=None, params=None):
        raise AssertionError(f"unexpected API call {method} {path}")

    client = GitHubClient(
        token=TOKEN, policy=GitHubPolicy(mode), transport=transport or default_transport
    )
    git = LocalGit(tmp_path, token=TOKEN, push_auth=push_auth)
    return GitHubTools(client, git, policy=GitHubPolicy(mode))


@pytest.fixture
def bare_remote(tmp_path):
    path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(path)], check=True, capture_output=True)
    return path


def test_workspace_without_github_keeps_five_tools(tmp_path):
    workspace = Workspace(tmp_path)
    names = {schema["function"]["name"] for schema in workspace.schemas()}
    assert names == LOCAL_TOOLS


def test_workspace_with_github_exposes_all_tools(tmp_path):
    tools = make_tools(tmp_path)
    workspace = Workspace(tmp_path, github=tools)
    names = {schema["function"]["name"] for schema in workspace.schemas()}
    assert names == LOCAL_TOOLS | tools.names()
    assert len(names) == 19


def test_repo_tree_treats_dot_path_as_root(tmp_path):
    def transport(method, path, body=None, params=None):
        if path == "/repos/me/a":
            return {"full_name": "me/a", "private": False, "default_branch": "main", "description": ""}
        return {"tree": [{"path": "a.py", "type": "blob", "size": 3}]}

    output = make_tools(tmp_path, transport=transport).dispatch(
        "github_repo_tree", {"repo": "me/a", "path": "."}
    )
    assert "a.py" in output


def test_repo_tree_filters_by_path(tmp_path):
    def transport(method, path, body=None, params=None):
        if path == "/repos/me/a":
            return {"full_name": "me/a", "private": False, "default_branch": "main", "description": ""}
        return {"tree": [
            {"path": "pkg/one.py", "type": "blob", "size": 3},
            {"path": "other/two.py", "type": "blob", "size": 3},
        ]}

    output = make_tools(tmp_path, transport=transport).dispatch(
        "github_repo_tree", {"repo": "me/a", "path": "pkg"}
    )
    assert "pkg/one.py" in output and "other/two.py" not in output


def test_unknown_tool_error_lists_github_tools(tmp_path):
    workspace = Workspace(tmp_path, github=make_tools(tmp_path))
    message = workspace.dispatch("nope", {})
    assert "github_whoami" in message


def test_workspace_routes_github_tool_calls(tmp_path):
    tools = make_tools(tmp_path, transport=lambda m, p, body=None, params=None: {"login": "me", "public_repos": 3})
    workspace = Workspace(tmp_path, github=tools)
    assert "authenticated as me" in workspace.dispatch("github_whoami", {})


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("github_create_repo", {"name": "demo", "confirm": True}),
        ("github_write_file", {"repo": "me/a", "path": "x.py", "content": "c", "message": "m"}),
        ("github_create_branch", {"repo": "me/a", "branch": "b"}),
        ("git_commit", {"message": "m"}),
        ("git_create_branch", {"name": "b"}),
        ("git_push", {"repo": "me/a", "confirm": True}),
    ],
)
def test_write_tools_are_refused_in_read_mode(tmp_path, tool, arguments):
    output = make_tools(tmp_path).dispatch(tool, arguments)
    assert output.startswith("ERROR:")
    assert "read" in output


def test_create_repo_needs_confirmation_in_write_mode(tmp_path):
    output = make_tools(tmp_path, mode="write").dispatch("github_create_repo", {"name": "demo"})
    assert "confirm=true" in output


def test_push_needs_push_mode_and_confirmation(tmp_path):
    write_mode = make_tools(tmp_path, mode="write")
    assert "disabled" in write_mode.dispatch("git_push", {"repo": "me/a", "confirm": True})

    push_mode = make_tools(tmp_path, mode="push")
    assert "confirm=true" in push_mode.dispatch("git_push", {"repo": "me/a"})


def test_overwrite_requires_confirmation_at_tool_layer(tmp_path):
    def transport(method, path, body=None, params=None):
        raise AssertionError("no request expected")

    tools = make_tools(tmp_path, mode="write", transport=transport)
    output = tools.dispatch(
        "github_write_file",
        {"repo": "me/a", "path": "x.py", "content": "c", "message": "m", "overwrite": True},
    )
    assert "confirm=true" in output


def test_bad_arguments_are_reported(tmp_path):
    assert make_tools(tmp_path).dispatch("github_list_repos", {"bogus": 1}).startswith("ERROR: bad arguments")


def test_git_status_before_init_is_friendly(tmp_path):
    assert "not a git repository" in make_tools(tmp_path).dispatch("git_status", {})


def test_save_project_requires_confirmation(tmp_path):
    output = make_tools(tmp_path, mode="push").dispatch(
        "github_save_project", {"repo": "me/demo", "message": "init"}
    )
    assert "confirm=true" in output


def test_save_project_commits_and_pushes_to_remote(tmp_path, bare_remote, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "main.py").write_text("print('hello')\n")

    created = {}

    def transport(method, path, body=None, params=None):
        assert (method, path) == ("POST", "/user/repos")
        created.update(body)
        return {"full_name": "me/demo", "private": True, "default_branch": "main"}

    tools = make_tools(workspace, mode="push", transport=transport, push_auth=False)
    monkeypatch.setattr(
        tools.git, "set_remote", lambda repo, name="origin": tools.git.set_remote_url(str(bare_remote))
    )

    output = tools.dispatch(
        "github_save_project", {"repo": "demo", "message": "initial commit", "confirm": True}
    )

    assert "pushed main" in output
    assert "https://github.com/me/demo" in output
    assert created["auto_init"] is False
    log = subprocess.run(
        ["git", "-C", str(bare_remote), "log", "--oneline"], capture_output=True, text=True, check=True
    ).stdout
    assert "initial commit" in log


def test_save_project_reports_missing_repository(tmp_path):
    def transport(method, path, body=None, params=None):
        from freeagent.mini.github import GitHubNotFound

        raise GitHubNotFound("missing")

    tools = make_tools(tmp_path, mode="push", transport=transport)
    output = tools.dispatch(
        "github_save_project", {"repo": "me/missing", "message": "m", "confirm": True}
    )
    assert "does not exist" in output


def test_token_never_appears_in_tool_output(tmp_path):
    def transport(method, path, body=None, params=None):
        from freeagent.mini.github import GitHubPermissionError

        raise GitHubPermissionError(f"denied for {TOKEN}")

    output = make_tools(tmp_path, transport=transport).dispatch("github_whoami", {})
    assert TOKEN not in output
    assert "***redacted***" in output

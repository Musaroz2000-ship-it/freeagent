import subprocess

import pytest

from freeagent.mini.github import GitHubClient, GitHubPolicy
from freeagent.mini.github_tools import GitHubTools
from freeagent.mini.gitlocal import LocalGit
from freeagent.mini.tools import Workspace

TOKEN = "ghp_tools_token_1234567890"
LOCAL_TOOLS = {"write_file", "read_file", "edit_file", "list_files", "run_command"}


def make_tools(tmp_path, mode="read", transport=None):
    def default_transport(method, path, body=None, params=None):
        raise AssertionError(f"unexpected API call {method} {path}")

    client = GitHubClient(
        token=TOKEN, policy=GitHubPolicy(mode), transport=transport or default_transport
    )
    git = LocalGit(tmp_path, token=TOKEN)
    return GitHubTools(client, git, policy=GitHubPolicy(mode))


def git_data_transport(state, *, existing_ref=None):
    """Fake GitHub Git Data API: records blobs, tree, commit and refs."""

    def transport(method, path, body=None, params=None):
        if (method, path) == ("POST", "/user/repos"):
            return {"full_name": "me/demo", "private": True, "default_branch": "main"}
        if (method, path) == ("GET", "/repos/me/demo"):
            return {"full_name": "me/demo", "default_branch": "main"}
        if path.endswith("/git/blobs"):
            state.setdefault("blobs", []).append(body)
            return {"sha": f"blob{len(state['blobs'])}"}
        if path.endswith("/git/trees"):
            state["tree"] = body["tree"]
            return {"sha": "tree1"}
        if path.endswith("/git/commits"):
            state["commit"] = body
            return {"sha": "commit123456"}
        if method == "GET" and "/git/ref/heads/" in path:
            if existing_ref is None:
                from freeagent.mini.github import GitHubNotFound

                raise GitHubNotFound("no such ref")
            return {"object": {"sha": existing_ref}}
        if method == "POST" and path.endswith("/git/refs"):
            state["new_ref"] = body
            return {"ref": body["ref"]}
        if method == "PATCH" and "/git/refs/heads/" in path:
            state["patched_ref"] = body
            return {"object": {"sha": body["sha"]}}
        raise AssertionError(f"unexpected API call {method} {path}")

    return transport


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


def test_save_project_uploads_the_tree_through_the_api(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "main.py").write_text("print('hello')\n")
    (workspace / "README.md").write_text("# demo\n")

    state: dict = {}
    tools = make_tools(workspace, mode="push", transport=git_data_transport(state))

    def forbidden(*args, **kwargs):
        raise AssertionError("saving a project must not spawn a process")

    monkeypatch.setattr(subprocess, "run", forbidden)

    output = tools.dispatch(
        "github_save_project", {"repo": "demo", "message": "initial commit", "confirm": True}
    )

    assert "via the GitHub API" in output
    assert "https://github.com/me/demo" in output
    assert state["commit"]["message"] == "initial commit"
    assert {entry["path"] for entry in state["tree"]} == {"main.py", "README.md"}
    assert state["new_ref"]["ref"] == "refs/heads/main"
    blobs = {b["content"]: b["encoding"] for b in state["blobs"]}
    assert all(encoding == "base64" for encoding in blobs.values())
    assert TOKEN not in str(state)


def test_git_push_uses_the_api_and_never_the_token_in_a_process(tmp_path, monkeypatch):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "app.py").write_text("print(1)\n")
    tools = make_tools(workspace, mode="push")
    tools.git.init()
    tools.git.add_all()
    tools.git.commit("first commit")

    state: dict = {}
    tools.client._transport = git_data_transport(state, existing_ref="parent123")

    def forbidden(*args, **kwargs):
        raise AssertionError("git_push must not spawn a process")

    monkeypatch.setattr(subprocess, "run", forbidden)
    output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})

    assert "via the GitHub API" in output
    assert state["commit"]["parents"] == ["parent123"]
    assert state["patched_ref"]["sha"] == "commit123456"
    assert TOKEN not in str(state)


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


def _push_ready(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    tools = make_tools(workspace, mode="push")
    tools.git.init()
    return workspace, tools


def test_push_stores_a_symlink_as_a_git_symlink(tmp_path):
    import base64

    workspace, tools = _push_ready(tmp_path)
    (workspace / "link").symlink_to("/etc/passwd")
    tools.git.add_all()
    tools.git.commit("link")
    state: dict = {}
    tools.client._transport = git_data_transport(state)

    output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})

    assert "via the GitHub API" in output
    entry = next(item for item in state["tree"] if item["path"] == "link")
    assert entry["mode"] == "120000"
    blob = base64.b64decode(state["blobs"][0]["content"])
    assert blob == b"/etc/passwd"
    assert b"root:" not in blob


def test_push_never_reads_a_file_replaced_by_a_symlink(tmp_path):
    import base64

    workspace, tools = _push_ready(tmp_path)
    notes = workspace / "notes.txt"
    notes.write_text("my notes\n")
    tools.git.add_all()
    tools.git.commit("notes")
    notes.unlink()
    notes.symlink_to("/etc/passwd")
    state: dict = {}
    tools.client._transport = git_data_transport(state)

    output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})

    assert "via the GitHub API" in output
    blob = base64.b64decode(state["blobs"][0]["content"])
    assert blob == b"/etc/passwd"
    assert b"root:" not in blob


def test_push_sends_nothing_when_a_path_escapes_through_a_symlinked_directory(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("S3CRET\n")
    workspace, tools = _push_ready(tmp_path)
    (workspace / "ok.txt").write_text("fine\n")
    tools.git.add_all()
    tools.git.commit("files")
    (workspace / "sub").symlink_to(outside)

    calls: list[tuple] = []

    def transport(method, path, body=None, params=None):
        calls.append((method, path))
        raise AssertionError(f"nothing may be uploaded when a path is unsafe: {method} {path}")

    tools.client._transport = transport
    tools.git.tree_entries = lambda: [("100644", "ok.txt"), ("100644", "sub/secret.txt")]

    output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})

    assert output.startswith("ERROR:")
    assert "refusing to read" in output
    assert calls == []


def test_push_sends_nothing_for_an_absolute_or_dotted_path(tmp_path):
    workspace, tools = _push_ready(tmp_path)
    (workspace / "ok.txt").write_text("fine\n")
    tools.git.add_all()
    tools.git.commit("files")
    calls: list[tuple] = []

    def transport(method, path, body=None, params=None):
        calls.append((method, path))
        raise AssertionError("nothing may be uploaded for an unsafe path")

    tools.client._transport = transport

    for bad in ("/etc/passwd", "../secret.txt", ".git/config"):
        tools.git.tree_entries = lambda bad=bad: [("100644", "ok.txt"), ("100644", bad)]
        output = tools.dispatch("git_push", {"repo": "me/demo", "confirm": True})
        assert output.startswith("ERROR:"), bad
        assert "refusing to read" in output, bad

    assert calls == []

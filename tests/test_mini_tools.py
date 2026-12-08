import pytest

from freeagent.mini.tools import ToolError, Workspace


@pytest.fixture
def ws(tmp_path):
    return Workspace(tmp_path)


def test_write_and_read_roundtrip(ws):
    assert "wrote" in ws.write_file("pkg/a.txt", "hello")
    assert ws.read_file("pkg/a.txt") == "hello"


def test_write_append_mode(ws):
    ws.write_file("log.txt", "a")
    ws.write_file("log.txt", "b", mode="a")
    assert ws.read_file("log.txt") == "ab"


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "a/../../escape.txt"])
def test_paths_cannot_escape_workspace(ws, path):
    with pytest.raises(ToolError):
        ws.write_file(path, "x")


def test_edit_file_replaces_single_occurrence(ws):
    ws.write_file("c.py", "x = 1\n")
    assert "edited" in ws.edit_file("c.py", "x = 1", "x = 2")
    assert ws.read_file("c.py") == "x = 2\n"


def test_edit_file_rejects_ambiguous_match(ws):
    ws.write_file("c.py", "a\na\n")
    with pytest.raises(ToolError):
        ws.edit_file("c.py", "a", "b")


def test_list_files_hides_internal_dirs(ws):
    ws.write_file("keep.txt", "1")
    ws.write_file(".freeagent/runs/x/transcript.json", "{}")
    listing = ws.list_files()
    assert "keep.txt" in listing
    assert ".freeagent" not in listing


def test_run_command_uses_workspace_and_hides_secrets(ws, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-supersecret-value")
    out = ws.run_command("python -c \"import os;print(os.environ.get('OPENROUTER_API_KEY','<unset>'))\"")
    assert "exit=0" in out
    assert "<unset>" in out
    assert "supersecret" not in out


def test_run_command_runs_in_workspace(ws):
    ws.write_file("data.txt", "x")
    out = ws.run_command("ls")
    assert "data.txt" in out


def test_run_command_timeout(ws):
    out = ws.run_command('python -c "import time; time.sleep(5)"', timeout=0.5)
    assert out.startswith("exit=timeout")


def test_run_command_denylist(ws):
    with pytest.raises(ToolError):
        ws.run_command("sudo rm -rf /tmp/x")


def test_dispatch_reports_unknown_tool(ws):
    assert ws.dispatch("nope", {}).startswith("ERROR: unknown tool")


def test_dispatch_converts_tool_errors(ws):
    assert ws.dispatch("read_file", {"path": "missing.txt"}).startswith("ERROR:")


def test_dispatch_rejects_bad_arguments(ws):
    message = ws.dispatch("write_file", {"path": "x"})
    assert message.startswith("ERROR:")
    assert "missing required argument(s): content" in message


def test_schemas_expose_all_five_tools(ws):
    names = {schema["function"]["name"] for schema in ws.schemas()}
    assert names == {"write_file", "read_file", "edit_file", "list_files", "run_command"}

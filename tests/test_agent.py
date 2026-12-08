from conftest import HostIsolation
from freeagent.agent import TERMINAL_SPEC, SandboxedTerminal, build_agent, sandboxed_terminal
from freeagent.isolation import UnavailableIsolation
from freeagent.models import resolve_llm
from openhands.sdk import Conversation, Tool
from openhands.sdk.tool.registry import resolve_tool
from openhands.tools.terminal import TerminalAction


def test_build_agent_registers_core_tools(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    agent = build_agent(resolve_llm())
    names = {getattr(tool, "name", None) for tool in agent.tools}
    assert {"freeagent_terminal", "file_editor", "task_tracker"} <= names


def test_the_agent_resolves_the_sandboxed_terminal(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    agent = build_agent(resolve_llm(), workspace=tmp_path)
    conversation = Conversation(agent=agent, workspace=str(tmp_path))
    resolved = resolve_tool(Tool(name=TERMINAL_SPEC), conversation.state)
    assert [type(tool.executor).__name__ for tool in resolved] == ["SandboxedTerminal"]


def test_the_terminal_tool_uses_the_sandbox_executor():
    tool = sandboxed_terminal(".")
    assert tool.name == "terminal"
    assert isinstance(tool.executor, SandboxedTerminal)
    assert tool.executor.is_pooled is False


def test_terminal_fails_closed_without_a_sandbox(tmp_path):
    tool = sandboxed_terminal(tmp_path, UnavailableIsolation("no sandbox on this host"))
    observation = tool.executor(TerminalAction(command="touch proof.txt"))
    assert observation.is_error is True
    assert "command not run" in observation.text
    assert not (tmp_path / "proof.txt").exists()


def test_terminal_runs_commands_through_the_isolation(tmp_path):
    tool = sandboxed_terminal(tmp_path, HostIsolation())
    observation = tool.executor(TerminalAction(command="echo hi && touch made.txt"))
    assert observation.exit_code == 0
    assert "hi" in observation.text
    assert (tmp_path / "made.txt").exists()


def test_terminal_rejects_interactive_input(tmp_path):
    tool = sandboxed_terminal(tmp_path, HostIsolation())
    observation = tool.executor(TerminalAction(command="y", is_input=True))
    assert observation.is_error is True
    assert "not supported" in observation.text

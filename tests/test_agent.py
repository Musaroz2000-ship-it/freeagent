from freeagent.agent import build_agent
from freeagent.models import resolve_llm


def test_build_agent_registers_core_tools(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    agent = build_agent(resolve_llm())
    names = {getattr(tool, "name", None) for tool in agent.tools}
    assert {"terminal", "file_editor", "task_tracker"} <= names

"""Build and run the freeagent conversation."""

from __future__ import annotations

import os

from openhands.sdk import Agent, Conversation, Tool
from openhands.tools.file_editor import FileEditorTool
from openhands.tools.task_tracker import TaskTrackerTool
from openhands.tools.terminal import TerminalTool

from .models import resolve_llm
from .prompt import build_system_prompt

SECRET_ENV_VARS = ("GITHUB_TOKEN",)


def build_agent(llm, extra_tools: list[Tool] | None = None) -> Agent:
    tools = [
        Tool(name=TerminalTool.name),
        Tool(name=FileEditorTool.name),
        Tool(name=TaskTrackerTool.name),
    ]
    if extra_tools:
        tools.extend(extra_tools)
    return Agent(llm=llm, tools=tools, system_prompt=build_system_prompt())


def _collect_secrets() -> dict[str, str] | None:
    secrets = {name: os.environ[name] for name in SECRET_ENV_VARS if os.getenv(name)}
    return secrets or None


def run_task(
    task: str,
    workspace: str = ".",
    model: str | None = None,
    budget: float | None = None,
    allow_unknown_model: bool = False,
    temperature: float = 0.2,
) -> Conversation:
    """Run one task to completion and return the conversation."""
    workspace_path = os.path.abspath(workspace)
    os.makedirs(workspace_path, exist_ok=True)

    llm = resolve_llm(model=model, temperature=temperature, allow_unknown=allow_unknown_model)
    agent = build_agent(llm)

    conversation = Conversation(
        agent=agent,
        workspace=workspace_path,
        max_budget_per_run=budget,
        secrets=_collect_secrets(),
    )
    conversation.send_message(task)
    conversation.run()
    return conversation

"""Build and run the freeagent conversation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from openhands.sdk import Agent, Conversation, Tool
from openhands.sdk.tool import ToolAnnotations, ToolExecutor, register_tool
from openhands.tools.file_editor import FileEditorTool
from openhands.tools.task_tracker import TaskTrackerTool
from openhands.tools.terminal import TerminalAction, TerminalObservation, TerminalTool
from openhands.tools.terminal.descriptions import UNIX_TOOL_DESCRIPTION
from openhands.tools.terminal.metadata import CmdOutputMetadata

from .isolation import IsolationBackend, default_isolation, run_shell
from .models import resolve_llm
from .prompt import build_system_prompt

SECRET_ENV_VARS = ("GITHUB_TOKEN",)
TERMINAL_SPEC = "freeagent_terminal"
TERMINAL_TIMEOUT = 300.0
TERMINAL_MAX_OUTPUT = 20_000


class SandboxedTerminal(ToolExecutor[TerminalAction, TerminalObservation]):
    """Terminal executor that runs every command inside the shared sandbox.

    The SDK's own executor spawns a shell in this process. This one goes through
    :func:`freeagent.isolation.run_shell`, so a missing sandbox makes every
    command fail closed instead of running on the host. There is no persistent
    session: each call is a fresh namespace with only the workspace mounted.
    """

    is_pooled = False

    def __init__(
        self,
        workspace: str | Path,
        isolation: IsolationBackend | None = None,
        timeout: float = TERMINAL_TIMEOUT,
    ):
        self.workspace = Path(workspace)
        self.isolation = isolation
        self.timeout = timeout

    def __call__(
        self, action: TerminalAction, conversation: Any = None
    ) -> TerminalObservation:
        if action.reset:
            return self._observe(
                "Every command runs in a fresh sandbox; there is no session to reset.", action
            )
        if action.is_input:
            return self._observe(
                "Interactive input is not supported: each command starts a new sandbox.",
                action,
                is_error=True,
            )
        timeout = action.timeout or self.timeout
        result = run_shell(
            action.command,
            self.workspace,
            isolation=self.isolation,
            timeout=timeout,
            network=True,
            max_output=TERMINAL_MAX_OUTPUT,
        )
        if result.blocked:
            return self._observe(f"ERROR: command not run: {result.blocked}", action, is_error=True)
        if result.timed_out:
            return self._observe(
                f"ERROR: command timed out after {timeout}s", action, is_error=True, timed_out=True
            )
        text = f"exit={result.exit_code}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        return self._observe(
            text, action, exit_code=result.exit_code, is_error=result.exit_code != 0
        )

    def _observe(
        self,
        text: str,
        action: TerminalAction,
        *,
        is_error: bool = False,
        exit_code: int | None = None,
        timed_out: bool = False,
    ) -> TerminalObservation:
        return TerminalObservation.from_text(
            text,
            is_error=is_error,
            command=action.command,
            exit_code=exit_code,
            timeout=timed_out,
            metadata=CmdOutputMetadata(
                exit_code=-1 if exit_code is None else exit_code,
                working_dir=str(self.workspace),
            ),
        )


def sandboxed_terminal(
    workspace: str | Path, isolation: IsolationBackend | None = None
) -> TerminalTool:
    """The SDK terminal tool, backed by the namespace sandbox."""
    return TerminalTool(
        action_type=TerminalAction,
        observation_type=TerminalObservation,
        description=UNIX_TOOL_DESCRIPTION,
        annotations=ToolAnnotations(
            title="terminal",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=True,
        ),
        executor=SandboxedTerminal(workspace, isolation),
    )


def _terminal_spec(workspace: str | Path, isolation: IsolationBackend | None) -> Tool:
    register_tool(TERMINAL_SPEC, sandboxed_terminal(workspace, isolation))
    return Tool(name=TERMINAL_SPEC)


def build_agent(
    llm,
    extra_tools: list[Tool] | None = None,
    workspace: str | Path = ".",
    isolation: IsolationBackend | None = None,
) -> Agent:
    tools = [
        _terminal_spec(workspace, isolation if isolation is not None else default_isolation()),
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
    agent = build_agent(llm, workspace=workspace_path)

    conversation = Conversation(
        agent=agent,
        workspace=workspace_path,
        max_budget_per_run=budget,
        secrets=_collect_secrets(),
    )
    conversation.send_message(task)
    conversation.run()
    return conversation

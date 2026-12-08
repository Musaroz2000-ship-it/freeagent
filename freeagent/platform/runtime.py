"""Async runtime that executes one agent on one task."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from ..ai.client import ProviderError, is_switchable_error
from ..ai.health import attach_health
from ..ai.journal import attach_journal
from ..mini.safety import redact
from ..mini.tools import Workspace
from .resources import ResourceManager, attach_attempt_meter
from .roles import AgentSpec
from .task import ResourceExhausted, RunCancelled, Task, TaskResult

ClientFactory = Callable[[str], Any]

MAX_NUDGES = 2

SYSTEM_TEMPLATE = """\
{role_prompt}

## Your tools
You act only through these tools: {tools}

## Shared project context
{context}

## Constraints
- The workspace is shared with other agents; do not delete their files.
- Stay within {max_steps} tool steps. Prefer finishing over exploring.
- Your final message MUST contain no tool calls; it is what ends your task.
- Report honestly: if something failed, say so and include the output.
"""


class AgentRuntime:
    """Runs the request -> tool -> result loop for a single specialist."""

    def __init__(
        self,
        client_factory: ClientFactory,
        workspace: Workspace,
        resources: ResourceManager,
        *,
        max_repeats: int = 2,
        clock: Callable[[], float] = time.monotonic,
        transcript_dir: Path | str | None = None,
        cancel_event: Any = None,
        journal: Any = None,
        run_id: str | None = None,
        failover: Callable[[str, tuple[str, ...], str, set[str]], str | None] | None = None,
        max_failovers: int = 5,
        health: Any = None,
    ) -> None:
        self.client_factory = client_factory
        self.workspace = workspace
        self.resources = resources
        self.max_repeats = max_repeats
        self._clock = clock
        self.transcript_dir = Path(transcript_dir) if transcript_dir else None
        self.cancel_event = cancel_event
        self.journal = journal
        self.run_id = run_id
        self.failover = failover
        self.max_failovers = max_failovers
        self.health = health
        self._schemas = workspace.schemas()

    def _schemas_for(self, spec: AgentSpec) -> list[dict[str, Any]]:
        allowed = set(spec.tools)
        if not spec.can_write:
            allowed -= {
                "write_file",
                "edit_file",
                "github_write_file",
                "git_commit",
                "git_push",
                "github_save_project",
                "cloud_write_file",
                "cloud_sync",
                "cloud_pull",
            }
        return [s for s in self._schemas if s["function"]["name"] in allowed]

    def _build_messages(self, spec: AgentSpec, task: Task, context: str, feedback: str) -> list[dict[str, Any]]:
        system = SYSTEM_TEMPLATE.format(
            role_prompt=spec.system_prompt.strip(),
            tools=", ".join(spec.tools),
            context=context.strip() or "(no prior work yet)",
            max_steps=spec.max_steps,
        )
        names = {schema["function"]["name"] for schema in self._schemas_for(spec)}
        if any(name.startswith("cloud_") for name in names):
            cloud = getattr(self.workspace, "cloud", None)
            provider = getattr(getattr(getattr(cloud, "computer", None), "backend", None), "label", "cloud")
            system += (
                "\n## Cloud computer\n"
                f"A free {provider} Ubuntu VM is available through the cloud_* tools. "
                "Use cloud_sync after writing files, cloud_exec to install/run/test, and "
                "cloud_start_server to get a public HTTPS preview URL. Call cloud_status first.\n"
            )
        if any(name.startswith(("github_", "git_")) for name in names):
            system += (
                "\n## GitHub\n"
                "Read a repository before editing it (github_repo_tree, github_read_file). "
                "Only create a repository when the task asks for it, and pass confirm=true. "
                "Commit with git_commit and push with git_push; never force-push or rewrite "
                "history. Report the repository URL and commit SHA in your final answer.\n"
            )
        user = f"## Task: {task.title}\n\n{task.description}"
        if task.acceptance:
            user += "\n\nAcceptance criteria:\n" + "\n".join(f"- {item}" for item in task.acceptance)
        if feedback:
            user += f"\n\n## Reviewer feedback to address\n{feedback}"
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def _client_for(self, model: str, spec: AgentSpec, task: Task) -> tuple[Any, bool]:
        client = self.client_factory(model)
        metered = attach_attempt_meter(client, self.resources.record_attempt)
        if self.journal is not None:
            attach_journal(
                client,
                self.journal,
                run_id=self.run_id,
                task_id=task.id,
                agent=spec.name,
                role=task.role,
                model=model,
            )
        if self.health is not None:
            attach_health(client, self.health)
        return client, metered

    def _alternative(
        self,
        exc: Exception,
        spec: AgentSpec,
        model: str,
        tried: set[str],
        failovers: int,
    ) -> str | None:
        if self.failover is None or not is_switchable_error(exc):
            return None
        if failovers >= self.max_failovers:
            return None
        try:
            return self.failover(spec.name, tuple(spec.model_hints), model, tried)
        except Exception:
            return None

    async def run(
        self,
        spec: AgentSpec,
        task: Task,
        *,
        model: str,
        context: str = "",
        feedback: str = "",
    ) -> TaskResult:
        started = self._clock()
        client, metered = self._client_for(model, spec, task)
        tried: set[str] = {model}
        failovers = 0
        messages = self._build_messages(spec, task, context, feedback)
        schemas = self._schemas_for(spec)
        allowed = {s["function"]["name"] for s in schemas}

        transcript = self._open_transcript(task, spec)
        steps = 0
        cost = 0.0
        files: list[str] = []
        signatures: Counter[str] = Counter()
        nudges = 0
        max_steps = min(spec.max_steps, self.resources.limits.max_steps_per_task)

        try:
            for step in range(1, max_steps + 1):
                if self.cancel_event is not None and self.cancel_event.is_set():
                    raise RunCancelled("run cancelled by user")
                self.resources.check()
                while True:
                    try:
                        chat = await asyncio.to_thread(client.chat, messages, schemas)
                        break
                    except ProviderError as exc:
                        alternative = self._alternative(exc, spec, model, tried, failovers)
                        if alternative is None:
                            raise
                        tried.add(model)
                        failovers += 1
                        self._write(
                            transcript,
                            {
                                "step": step,
                                "failover": {
                                    "from": model,
                                    "to": alternative,
                                    "error": redact(str(exc))[:300],
                                },
                            },
                        )
                        model = alternative
                        client, metered = self._client_for(model, spec, task)
                self.resources.record_request(cost_usd=chat.cost_usd)
                if not metered:
                    # Scripted test doubles cannot report retries; keep the
                    # historical one-unit-per-chat accounting for them.
                    self.resources.record_attempt()
                steps += 1
                cost += chat.cost_usd

                message = chat.message
                text = message.get("content") or ""
                tool_calls = message.get("tool_calls") or []

                assistant: dict[str, Any] = {"role": "assistant", "content": text}
                if tool_calls:
                    assistant["tool_calls"] = tool_calls
                messages.append(assistant)
                self._write(transcript, {"step": step, "assistant": assistant})

                if not tool_calls:
                    return TaskResult(
                        task_id=task.id,
                        agent=spec.name,
                        model=model,
                        ok=True,
                        summary=text.strip()[:1500],
                        files=sorted(set(files)),
                        steps=steps,
                        cost_usd=cost,
                        duration_s=self._clock() - started,
                    )

                for call in tool_calls:
                    name, arguments, parse_error = self._read_call(call)
                    output = parse_error or await self._execute(name, arguments, allowed)
                    if output.startswith("ERROR:"):
                        pass
                    elif name in {"write_file", "edit_file", "github_write_file", "cloud_write_file"}:
                        files.append(str(arguments.get("path", "")))

                    signature = f"{name}:{json.dumps(arguments, sort_keys=True)}"
                    signatures[signature] += 1
                    if signatures[signature] > self.max_repeats:
                        # Small free models get stuck re-issuing the same call.
                        # Tell them the result will not change before giving up.
                        if nudges < MAX_NUDGES:
                            nudges += 1
                            nudge = (
                                f"ERROR: you already called {name} with these exact "
                                f"arguments {signatures[signature] - 1} time(s); the output "
                                "will not change. Do something different now: write or edit "
                                "the file you owe, run the check, or answer with a final "
                                "message that has no tool calls."
                            )
                            messages.append(
                                {"role": "tool", "tool_call_id": call.get("id", ""), "content": nudge}
                            )
                            self._write(
                                transcript,
                                {"step": step, "nudge": name, "message": nudge, "arguments": arguments},
                            )
                            continue
                        return TaskResult(
                            task_id=task.id,
                            agent=spec.name,
                            model=model,
                            ok=False,
                            summary=f"stopped: identical call {name} repeated",
                            files=sorted(set(files)),
                            steps=steps,
                            cost_usd=cost,
                            duration_s=self._clock() - started,
                            error="repeated_tool_call",
                        )
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": output})
                    self._write(transcript, {"step": step, "tool": name, "arguments": arguments, "output": output[:2000]})

            return TaskResult(
                task_id=task.id,
                agent=spec.name,
                model=model,
                ok=False,
                summary=f"stopped after {max_steps} steps without a final answer",
                files=sorted(set(files)),
                steps=steps,
                cost_usd=cost,
                duration_s=self._clock() - started,
                error="max_steps",
            )
        except (RunCancelled, ResourceExhausted):
            # Budget and cancellation must reach the executor: it halts the run
            # instead of burning another model on a task that cannot finish.
            raise
        except Exception as exc:
            return TaskResult(
                task_id=task.id,
                agent=spec.name,
                model=model,
                ok=False,
                summary=f"runtime error: {type(exc).__name__}",
                files=sorted(set(files)),
                steps=steps,
                cost_usd=cost,
                duration_s=self._clock() - started,
                error=redact(f"{type(exc).__name__}: {exc}")[:500],
            )

    def _open_transcript(self, task: Task, spec: AgentSpec):
        if self.transcript_dir is None:
            return None
        try:
            self.transcript_dir.mkdir(parents=True, exist_ok=True)
            handle = (self.transcript_dir / f"{task.id}-{spec.name}.jsonl").open("a", encoding="utf-8")
            return handle
        except OSError:
            return None

    @staticmethod
    def _write(handle, payload: dict[str, Any]) -> None:
        if handle is None:
            return
        try:
            handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
            handle.flush()
        except (OSError, TypeError, ValueError):
            pass

    async def _execute(self, name: str, arguments: dict[str, Any], allowed: set[str]) -> str:
        if name not in allowed:
            return f"ERROR: tool {name!r} is not available to this agent"
        return await asyncio.to_thread(self.workspace.dispatch, name, arguments)

    @staticmethod
    def _read_call(call: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
        function = call.get("function") or {}
        name = function.get("name") or ""
        raw = function.get("arguments") or "{}"
        try:
            arguments = json.loads(raw)
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be an object")
        except (json.JSONDecodeError, ValueError) as exc:
            return name, {}, f"ERROR: invalid JSON arguments ({exc})"
        return name, arguments, None

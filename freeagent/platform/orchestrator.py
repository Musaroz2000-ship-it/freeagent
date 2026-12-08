"""Central orchestrator: wires every component and runs one goal end to end."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Callable

from ..ai.client import ProviderError, is_switchable_error
from ..ai.health import attach_health
from ..ai.providers import available_providers
from .executor import TaskExecutionEngine
from .memory import ProjectMemory
from .messaging import MessageBus
from .planner import Planner, TemplatePlanner
from .recovery import RecoveryPolicy
from .registry import AgentRegistry
from .resources import Limits, ResourceManager, attach_attempt_meter
from .roles import builtin_registry
from .router import ROUTABLE_PROVIDERS, ModelCatalog, ModelRouter
from .runtime import AgentRuntime
from .state import StateStore
from .task import RunReport, Task, TaskResult, TaskStatus
from .verification import VerificationEngine
from .workspace import ProjectWorkspace


def default_client_factory(model: str) -> Any:
    """Build the adapter that owns ``model`` (OpenAI, OpenRouter, Gemini, ...).

    ``FREEAGENT_MAX_TOKENS`` raises the output budget for agents that write
    whole files in one tool call; ``FREEAGENT_REQUEST_TIMEOUT`` shortens the
    per-attempt wait so a slow free model fails over sooner.
    """
    import os

    from ..ai.providers import build_client

    kwargs: dict[str, Any] = {}
    tokens = os.getenv("FREEAGENT_MAX_TOKENS", "").strip()
    if tokens.isdigit() and int(tokens) > 0:
        kwargs["max_tokens"] = int(tokens)
    timeout = os.getenv("FREEAGENT_REQUEST_TIMEOUT", "").strip()
    try:
        if timeout:
            kwargs["timeout"] = float(timeout)
    except ValueError:
        pass
    return build_client(model, **kwargs)


class Orchestrator:
    """Owns the run: planning, scheduling, verification and persistence."""

    def __init__(
        self,
        project: ProjectWorkspace,
        *,
        registry: AgentRegistry | None = None,
        client_factory: Callable[[str], Any] | None = None,
        catalog: ModelCatalog | None = None,
        router: ModelRouter | None = None,
        limits: Limits | None = None,
        planner: Planner | None = None,
        recovery: RecoveryPolicy | None = None,
        critic: Callable[[Task, TaskResult], Any] | None = None,
        memory: ProjectMemory | None = None,
        state: StateStore | None = None,
        use_catalog_cache: bool = True,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: Any = None,
        quota: Any = None,
        journal: Any = None,
        run_id: str | None = None,
        health: Any = None,
    ) -> None:
        self.on_event = on_event
        self.cancel_event = cancel_event
        self.project = project
        self.registry = registry or builtin_registry()
        self.limits = limits or Limits()
        self.client_factory = client_factory or default_client_factory
        self.resources = ResourceManager(self.limits, quota=quota)
        self.memory = memory or ProjectMemory(project.memory_path)
        self.state = state or StateStore(project.state_path)
        self.bus = MessageBus(self.memory)

        cache_dir = project.cache_dir if use_catalog_cache else None
        self.catalog = catalog if catalog is not None else ModelCatalog.load_platform(cache_dir)
        self.health = health
        from ..models import primary_model

        self.router = router or ModelRouter(
            self.catalog,
            providers=ROUTABLE_PROVIDERS,
            availability=available_providers,
            health=health,
            primary=primary_model(),
        )
        self.workspace = project.tool_workspace()
        self.runtime = AgentRuntime(
            self.client_factory,
            self.workspace,
            self.resources,
            transcript_dir=project.internal_dir / "platform" / "transcripts",
            cancel_event=cancel_event,
            journal=journal,
            run_id=run_id,
            failover=self.failover_model,
            health=health,
        )
        self.verifier = VerificationEngine(
            project.root, critic=critic, isolation=getattr(project, "isolation", None)
        )
        self.engine = TaskExecutionEngine(
            registry=self.registry,
            runtime=self.runtime,
            resources=self.resources,
            router=self.router,
            memory=self.memory,
            bus=self.bus,
            verifier=self.verifier,
            recovery=recovery or RecoveryPolicy(),
            on_event=on_event,
        )
        self.planner = planner or TemplatePlanner(registry=self.registry)

    # -- planning ---------------------------------------------------------

    def _emit(self, kind: str, **payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"kind": kind, **payload})
        except Exception:  # a broken listener must never break a run
            pass

    def plan(self, goal: str) -> list[Task]:
        tasks = self.planner.plan(goal)
        self.memory.record("plan", goal=goal, tasks=[t.to_dict() for t in tasks])
        self._emit(
            "plan",
            goal=goal,
            tasks=[
                {"id": t.id, "title": t.title, "role": t.role, "depends_on": t.depends_on}
                for t in tasks
            ],
        )
        return tasks

    # -- run --------------------------------------------------------------

    def failover_model(
        self, role: str, hints: tuple[str, ...], failed_model: str, tried: set[str]
    ) -> str | None:
        return self.router.next_alternative(
            role, failed_model=failed_model, tried=tried, hints=hints
        )

    async def execute(
        self, goal: str, *, resume: bool = False, tasks: list[Task] | None = None
    ) -> RunReport:
        started = time.monotonic()
        tasks = tasks if tasks is not None else self.plan(goal)
        satisfied: set[str] = set()
        previous: dict[str, Any] = {}

        if resume:
            saved = self.state.load()
            if saved and saved.get("goal") == goal:
                previous = {r["task_id"]: r for r in saved.get("results", [])}
                by_title = {t["title"]: t for t in saved.get("tasks", [])}
                mapping = {
                    task.id: by_title[task.title]["id"] for task in tasks if task.title in by_title
                }
                for task in tasks:
                    task.id = mapping.get(task.id, task.id)
                    task.depends_on = [mapping.get(dep, dep) for dep in task.depends_on]
                for task in tasks:
                    old = by_title.get(task.title)
                    if old and old.get("status") == TaskStatus.DONE.value and task.id in previous:
                        task.status = TaskStatus.DONE
                        satisfied.add(task.id)

        runnable = [t for t in tasks if t.status != TaskStatus.DONE]
        self.memory.record("run_started", goal=goal, resume=resume, tasks=[t.id for t in runnable])
        self.state.save(
            {
                "goal": goal,
                "status": "running",
                "tasks": [t.to_dict() for t in tasks],
                "results": list(previous.values()),
                "limits": self.limits.to_dict(),
            }
        )

        outcome = await self.engine.run(runnable, satisfied=satisfied)
        merged = {r["task_id"]: r for r in previous.values()}
        for result in outcome.results.values():
            merged[result.task_id] = result.to_dict()
        results = list(merged.values())
        ok = bool(outcome.ok) and all(r.get("ok") for r in results)

        report = RunReport(
            goal=goal,
            ok=ok,
            tasks=[t.to_dict() for t in tasks],
            results=results,
            requests=self.resources.requests,
            cost_usd=self.resources.cost_usd,
            duration_s=time.monotonic() - started,
            state_path=str(self.state.path),
            memory_path=str(self.memory.path),
            halted=outcome.halted_reason,
        )

        self.state.save(
            {
                "goal": goal,
                "status": "done" if ok else "failed",
                "tasks": [t.to_dict() for t in tasks],
                "results": results,
                "requests": self.resources.requests,
                "cost_usd": self.resources.cost_usd,
                "halted": outcome.halted_reason,
            }
        )
        self._emit(
            "run_finished",
            ok=ok,
            requests=self.resources.requests,
            cost_usd=self.resources.cost_usd,
            duration_s=round(report.duration_s, 3),
            halted=outcome.halted_reason,
        )
        self.memory.record(
            "run_finished",
            goal=goal,
            ok=ok,
            requests=self.resources.requests,
            cost_usd=self.resources.cost_usd,
            halted=outcome.halted_reason,
        )
        return report


def make_llm_critic(
    client_factory: Callable[[str], Any],
    model: str,
    resources: ResourceManager,
    *,
    failover: Callable[[str, tuple[str, ...], str, set[str]], str | None] | None = None,
    health: Any = None,
) -> Callable[[Task, TaskResult], Any]:
    """Independent second opinion from a separate model call."""

    async def critic(task: Task, result: TaskResult) -> tuple[bool, str]:
        prompt = (
            "You are an independent reviewer. Decide whether the reported work satisfies the task.\n"
            f"Task: {task.title}\n{task.description[:800]}\n\n"
            f"Agent summary:\n{result.summary[:1200]}\n\n"
            f"Files reported: {', '.join(result.files) or '(none)'}\n\n"
            "Reply with a single line starting with APPROVE or REJECT, then one sentence of reasoning."
        )
        current = model
        tried = {model}
        client = client_factory(current)
        metered = attach_attempt_meter(client, resources.record_attempt)
        if health is not None:
            attach_health(client, health)
        response = None
        for _ in range(3):
            try:
                response = await asyncio.to_thread(
                    client.chat, [{"role": "user", "content": prompt}], None
                )
                break
            except ProviderError as exc:
                alternative = None
                if failover is not None and is_switchable_error(exc):
                    alternative = failover("qa", (), current, tried)
                if alternative is None:
                    raise
                tried.add(current)
                current = alternative
                client = client_factory(current)
                metered = attach_attempt_meter(client, resources.record_attempt)
                if health is not None:
                    attach_health(client, health)
        if response is None:
            raise RuntimeError("critic could not reach any free provider")
        resources.record_request(cost_usd=response.cost_usd)
        if not metered:
            resources.record_attempt()
        text = (response.message.get("content") or "").strip()
        approved = text.upper().startswith("APPROVE")
        return approved, text[:300]

    return critic

"""Task execution engine: dependency-aware, parallel, verified, recoverable."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .memory import ProjectMemory
from .messaging import MessageBus
from .recovery import RecoveryPolicy
from .registry import AgentRegistry
from .resources import ResourceManager
from .roles import AgentSpec
from .router import ModelRouter
from .runtime import AgentRuntime
from .task import (
    MessageKind,
    PlanError,
    ResourceExhausted,
    RunCancelled,
    Task,
    TaskResult,
    TaskStatus,
)
from .verification import VerificationEngine

ORCHESTRATOR = "orchestrator"


@dataclass
class ExecutionOutcome:
    results: dict[str, TaskResult] = field(default_factory=dict)
    ok: bool = True
    halted_reason: str | None = None

    def ordered(self, tasks: list[Task]) -> list[TaskResult]:
        return [self.results[t.id] for t in tasks if t.id in self.results]


class TaskExecutionEngine:
    def __init__(
        self,
        *,
        registry: AgentRegistry,
        runtime: AgentRuntime,
        resources: ResourceManager,
        router: ModelRouter,
        memory: ProjectMemory | None = None,
        bus: MessageBus | None = None,
        verifier: VerificationEngine | None = None,
        recovery: RecoveryPolicy | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.registry = registry
        self.runtime = runtime
        self.resources = resources
        self.router = router
        self.memory = memory
        self.bus = bus
        self.verifier = verifier
        self.recovery = recovery or RecoveryPolicy()
        self._clock = clock
        self.on_event = on_event

    # -- graph ------------------------------------------------------------

    @staticmethod
    def levels(tasks: list[Task], satisfied: set[str] | None = None) -> list[list[Task]]:
        """Topologically sort tasks into parallelisable levels; reject cycles."""
        satisfied = set(satisfied or ())
        by_id = {t.id: t for t in tasks}
        for task in tasks:
            missing = [dep for dep in task.depends_on if dep not in by_id and dep not in satisfied]
            if missing:
                raise PlanError(f"task {task.id} depends on unknown task(s): {missing}")

        remaining = {t.id: set(t.depends_on) - satisfied for t in tasks}
        done: set[str] = set()
        ordered: list[list[Task]] = []
        while remaining:
            ready = [tid for tid, deps in remaining.items() if deps <= done]
            if not ready:
                raise PlanError(f"dependency cycle among tasks: {sorted(remaining)}")
            ready.sort(key=lambda tid: (-by_id[tid].priority, tid))
            ordered.append([by_id[tid] for tid in ready])
            for tid in ready:
                remaining.pop(tid)
                done.add(tid)
        return ordered

    # -- execution --------------------------------------------------------

    async def run(self, tasks: list[Task], *, satisfied: set[str] | None = None) -> ExecutionOutcome:
        outcome = ExecutionOutcome()
        blocked: set[str] = set()

        try:
            levels = self.levels(tasks, satisfied)
        except PlanError:
            raise

        for level in levels:
            runnable = [t for t in level if t.id not in blocked]
            for task in level:
                if task.id in blocked:
                    task.status = TaskStatus.BLOCKED

            if not runnable:
                continue

            results = await asyncio.gather(*(self._execute_task(t) for t in runnable), return_exceptions=True)
            for task, result in zip(runnable, results):
                if isinstance(result, RunCancelled):
                    task.status = TaskStatus.BLOCKED
                    outcome.halted_reason = "cancelled by user"
                    blocked.update(self._dependents(task.id, tasks))
                    continue
                if isinstance(result, ResourceExhausted):
                    task.status = TaskStatus.BLOCKED
                    outcome.halted_reason = str(result)
                    blocked.update(self._dependents(task.id, tasks))
                    continue
                if isinstance(result, BaseException):
                    task.status = TaskStatus.FAILED
                    outcome.results[task.id] = TaskResult(
                        task_id=task.id,
                        agent=task.role,
                        model="-",
                        ok=False,
                        error=f"{type(result).__name__}: {result}"[:300],
                    )
                    blocked.update(self._dependents(task.id, tasks))
                    continue
                outcome.results[task.id] = result
                if not result.ok:
                    blocked.update(self._dependents(task.id, tasks))

            if outcome.halted_reason:
                break

        for task in tasks:
            if task.id in blocked and task.status == TaskStatus.PENDING:
                task.status = TaskStatus.BLOCKED

        outcome.ok = (
            all(r.ok for r in outcome.results.values())
            and not blocked
            and outcome.halted_reason is None
        )
        return outcome

    @staticmethod
    def _dependents(task_id: str, tasks: list[Task]) -> set[str]:
        out: set[str] = set()
        frontier = {task_id}
        while frontier:
            current = frontier.pop()
            for task in tasks:
                if current in task.depends_on and task.id not in out:
                    out.add(task.id)
                    frontier.add(task.id)
        return out

    async def _execute_task(self, task: Task) -> TaskResult:
        spec = self.registry.resolve(task.role, fallback="lead")
        tried_models: list[str] = []
        escalations = 0
        attempt = 0
        total_attempts = 0
        feedback = ""
        last: TaskResult | None = None

        while True:
            attempt += 1
            total_attempts += 1
            model = self.router.choose(spec.name, hints=spec.model_hints, exclude=tried_models)
            decision = self.router.last_decision or {}
            task.status = TaskStatus.RUNNING
            self._publish(ORCHESTRATOR, spec.name, MessageKind.TASK, f"{task.title} (model={model}, attempt={attempt})", task.id)
            self._notify(
                "task_started",
                task_id=task.id,
                title=task.title,
                role=task.role,
                agent=spec.name,
                model=model,
                attempt=attempt,
                task_kind=decision.get("kind"),
                reason=decision.get("summary"),
            )

            async with self.resources.slot():
                result = await self.runtime.run(
                    spec,
                    task,
                    model=model,
                    context=self._context(),
                    feedback=feedback,
                )
            result.attempts = total_attempts
            result.agent = spec.name
            last = result

            if result.ok and self.verifier is not None:
                report = await self.verifier.verify(task, result)
                result.verification = report.to_dict()
                if report.unverified and result.summary:
                    result.summary = f"{result.summary} | unverified: no acceptance criteria"
                if not report.ok:
                    result.ok = False
                    result.error = f"verification failed: {report.summary()}"
                    feedback = (
                        f"Verification failed: {report.summary()}. "
                        "Fix the cause, then re-run the check."
                    )
                    self._record("verification_failed", task=task, agent=spec.name, report=report.to_dict())

            if (
                not result.ok
                and result.error in {"max_steps", "repeated_tool_call"}
                and self.verifier is not None
            ):
                report = await self.verifier.verify(task, result)
                if report.ok:
                    result.ok = True
                    result.error = None
                    result.summary = (
                        result.summary or "stopped at the step limit"
                    ) + " | acceptance checks passed"
                    result.verification = report.to_dict()

            if result.ok:
                self.router.record_success(model)
                task.status = TaskStatus.DONE
                self._record_result(task, result)
                self._publish(spec.name, ORCHESTRATOR, MessageKind.RESULT, result.summary[:400], task.id)
                self._notify(
                    "task_finished",
                    task_id=task.id,
                    agent=spec.name,
                    model=model,
                    ok=True,
                    steps=result.steps,
                    cost_usd=result.cost_usd,
                    summary=result.summary[:800],
                    verification=result.verification,
                )
                return result

            self.router.record_failure(model)
            self._record("failure", task=task, agent=spec.name, error=result.error, model=model)
            action = self.recovery.decide(
                attempt=attempt,
                error=result.error or "unknown failure",
                role=spec.name,
                tried_models=tried_models,
                escalations=escalations,
            )
            self._publish(spec.name, ORCHESTRATOR, MessageKind.ALERT, action.reason, task.id)
            self._notify(
                "alert",
                task_id=task.id,
                agent=spec.name,
                action=action.kind,
                reason=action.reason[:400],
            )

            if action.kind == "fallback_model":
                tried_models.append(model)
                continue
            if action.kind == "retry":
                continue
            if action.kind == "escalate":
                escalations += 1
                attempt = 0
                tried_models.clear()
                feedback = f"Previous attempt by {spec.name} failed: {result.error}. Take over and fix it."
                spec = self.registry.resolve(action.role or "lead", fallback="lead")
                continue

            task.status = TaskStatus.FAILED
            self._record_result(task, result)
            self._publish(spec.name, ORCHESTRATOR, MessageKind.RESULT, f"FAILED: {result.error}", task.id)
            self._notify(
                "task_finished",
                task_id=task.id,
                agent=spec.name,
                model=model,
                ok=False,
                steps=result.steps,
                cost_usd=result.cost_usd,
                summary=result.summary[:800],
                error=result.error,
                verification=result.verification,
            )
            return last or result

    # -- helpers ----------------------------------------------------------

    def _context(self) -> str:
        return self.memory.context() if self.memory is not None else ""

    def _record(self, kind: str, **payload: Any) -> None:
        if self.memory is not None:
            self.memory.record(kind, **payload)

    def _record_result(self, task: Task, result: TaskResult) -> None:
        if self.memory is not None:
            self.memory.record(
                "result",
                task_id=task.id,
                title=task.title,
                agent=result.agent,
                model=result.model,
                ok=result.ok,
                summary=result.summary,
                files=result.files,
                steps=result.steps,
                cost_usd=result.cost_usd,
                error=result.error,
            )

    def _notify(self, kind: str, **payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"kind": kind, **payload})
        except Exception:
            pass

    def _publish(self, sender: str, recipient: str, kind: MessageKind, body: str, task_id: str | None) -> None:
        if self.bus is not None:
            self.bus.send(sender, recipient, kind, body, task_id)

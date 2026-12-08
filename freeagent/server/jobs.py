"""Run manager: background execution, live events, stop/resume, crash recovery."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from ..platform import (
    Limits,
    ModelCatalog,
    ModelRouter,
    ROUTABLE_PROVIDERS,
    Orchestrator,
    ProjectWorkspace,
    RecoveryPolicy,
    TemplatePlanner,
    builtin_registry,
    default_client_factory,
    make_llm_critic,
)
from ..ai.journal import AIJournal
from ..ai.health import ProviderHealth
from ..ai.providers import available_providers
from ..platform.quota import DailyQuota
from ..platform.task import RunCancelled
from .config import ServerConfig
from .db import Database
from .projects import ProjectManager

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_STOPPED = "stopped"
STATUS_INTERRUPTED = "interrupted"


HALTED_HINTS = {
    "request": "the request budget for this run is spent; raise the limit or resume the run later",
    "time": "the time limit for this run is spent; raise the limit or resume the run later",
    "cost": "the cost limit for this run is spent; raise the limit or resume the run later",
    "cancel": "the run was stopped by the user",
}


def failure_reason(report: dict[str, Any] | None) -> str:
    """Explain a failed run even when the orchestrator did not raise."""
    if not report:
        return "the run ended without a report"
    halted = str(report.get("halted") or "")
    if halted:
        for key, hint in HALTED_HINTS.items():
            if key in halted.lower():
                return f"{hint} ({halted})"[:900]
        return f"the run stopped early: {halted}"[:900]
    failed = [task for task in report.get("tasks", []) if task.get("status") in ("failed", "blocked")]
    detail = ""
    for result in report.get("results", []):
        if not result.get("ok") and result.get("error"):
            detail = str(result["error"])
            break
    if detail:
        return f"{len(failed) or 1} task(s) failed: {detail}"[:900]
    checks: list[str] = []
    for result in report.get("results", []):
        verification = result.get("verification") or {}
        for check in verification.get("checks", []) or []:
            if not check.get("ok"):
                checks.append(f"{check.get('name')}: {check.get('detail')}")
    if checks:
        return "verification failed: " + "; ".join(checks[:4])[:800]
    return "the run finished without a verified result"


def _summarise(report: dict[str, Any] | None, error: str | None) -> str:
    if error:
        return f"Run failed: {error}"
    if not report:
        return "Run finished without a report."
    lines = []
    for result in report.get("results", []):
        mark = "ok" if result.get("ok") else "FAILED"
        lines.append(f"- [{mark}] {result.get('agent')}: {str(result.get('summary', ''))[:160]}")
    head = "Project delivered." if report.get("ok") else "Run finished with failures."
    files = report.get("tasks") and len(report["tasks"]) or 0
    return f"{head} {files} tasks, {report.get('requests', 0)} model requests, ${report.get('cost_usd', 0):.4f}.\n" + "\n".join(lines)


@dataclass
class RunJob:
    run_id: str
    project_id: str
    goal: str
    mode: str
    cancel_event: threading.Event
    thread: threading.Thread | None = None
    seq: int = 0
    subscribers: set[asyncio.Queue] = field(default_factory=set)

    def emit(self, event: dict[str, Any]) -> None:
        raise NotImplementedError


class RunManager:
    def __init__(
        self,
        db: Database,
        config: ServerConfig,
        projects: ProjectManager,
        *,
        client_factory: Callable[[str], Any] | None = None,
        cloud: Any = None,
        quota: DailyQuota | None = None,
        journal: AIJournal | None = None,
        health: ProviderHealth | None = None,
        isolation: Any = None,
    ) -> None:
        self.db = db
        self.config = config
        self.projects = projects
        self.client_factory = client_factory
        self.cloud = cloud
        self.quota = quota or DailyQuota(config.data_dir / "quota.json")
        self.journal = journal or AIJournal(config.data_dir / "ai" / "journal.db")
        self.health = health or ProviderHealth(config.data_dir / "ai" / "health.json")
        self.isolation = isolation
        self._apply_ai_settings()
        self._jobs: dict[str, RunJob] = {}
        self._global = asyncio.Semaphore(max(1, config.max_global_runs))
        self._project_sems: dict[str, asyncio.Semaphore] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.recover()

    def _apply_ai_settings(self) -> None:
        """Apply saved limits, circuit and quota settings after a restart."""
        limits = self.db.get_setting("provider_limits")
        circuit = self.db.get_setting("circuit")
        try:
            if isinstance(limits, dict) and limits:
                self.health.configure(limits={str(k): int(v) for k, v in limits.items()})
                if "openrouter" in limits:
                    self.quota.limit = int(limits["openrouter"])
            if isinstance(circuit, dict) and circuit:
                self.health.configure(
                    failure_threshold=circuit.get("failure_threshold"),
                    cooldown_s=circuit.get("cooldown_s"),
                    max_cooldown_s=circuit.get("max_cooldown_s"),
                )
        except (TypeError, ValueError):
            pass

    # -- recovery -------------------------------------------------------

    def recover(self) -> int:
        """Runs that were mid-flight when the server died become interrupted."""
        rows = self.db.fetchall("SELECT id FROM runs WHERE status IN ('queued','running')")
        for row in rows:
            self.db.execute(
                "UPDATE runs SET status = ?, finished_at = ?, error = ? WHERE id = ?",
                (STATUS_INTERRUPTED, self.db.now(), "server restarted during the run", row["id"]),
            )
        return len(rows)

    # -- queries --------------------------------------------------------

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.db.fetchone("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row and row.get("report"):
            try:
                row["report"] = json.loads(row["report"])
            except json.JSONDecodeError:
                row["report"] = None
        return row

    def list_runs(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return self.db.fetchall(
            "SELECT id, project_id, goal, mode, status, created_at, finished_at, requests, cost_usd, error "
            "FROM runs WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
            (project_id, limit),
        )

    def latest_run(self, project_id: str) -> dict[str, Any] | None:
        rows = self.list_runs(project_id, 1)
        return rows[0] if rows else None

    def is_running(self, project_id: str) -> bool:
        return any(job.project_id == project_id for job in self._jobs.values())

    def active(self, project_id: str | None = None) -> list[RunJob]:
        jobs = list(self._jobs.values())
        if project_id is not None:
            jobs = [job for job in jobs if job.project_id == project_id]
        return jobs

    def events(self, run_id: str, after: int = 0, limit: int = 1000) -> list[dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT seq, kind, payload, created_at FROM events WHERE run_id = ? AND seq > ? "
            "ORDER BY seq LIMIT ?",
            (run_id, after, limit),
        )
        out = []
        for row in rows:
            try:
                payload = json.loads(row["payload"])
            except json.JSONDecodeError:
                payload = {}
            out.append({"seq": row["seq"], "at": row["created_at"], **payload})
        return out

    # -- subscription ---------------------------------------------------

    def subscribe(self, run_id: str) -> asyncio.Queue | None:
        job = self._jobs.get(run_id)
        if job is None:
            return None
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        job.subscribers.add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue) -> None:
        job = self._jobs.get(run_id)
        if job is not None:
            job.subscribers.discard(queue)

    # -- lifecycle ------------------------------------------------------

    async def start(
        self,
        project_id: str,
        goal: str,
        *,
        mode: str = "build",
        resume: bool = False,
    ) -> str:
        self.quota.check()
        run_id = f"r-{uuid.uuid4().hex[:12]}"
        now = self.db.now()
        self.db.execute(
            "INSERT INTO runs(id, project_id, goal, mode, status, created_at) VALUES(?,?,?,?,?,?)",
            (run_id, project_id, goal, mode, STATUS_QUEUED, now),
        )
        self.db.execute(
            "INSERT INTO messages(project_id, role, body, created_at) VALUES(?,?,?,?)",
            (project_id, "user", goal, now),
        )
        self.projects.touch(project_id, status="running")

        await self._global.acquire()
        semaphore = self._project_sems.setdefault(
            project_id, asyncio.Semaphore(max(1, self.config.max_runs_per_project))
        )
        await semaphore.acquire()

        job = RunJob(
            run_id=run_id,
            project_id=project_id,
            goal=goal,
            mode=mode,
            cancel_event=threading.Event(),
        )
        job.emit = lambda event: self._emit_threadsafe(job, event)  # type: ignore[method-assign]
        self._jobs[run_id] = job
        self._loop = asyncio.get_running_loop()

        job.thread = threading.Thread(
            target=self._work,
            args=(job, resume),
            name=f"run-{run_id}",
            daemon=True,
        )
        job.thread.start()
        asyncio.create_task(self._await_job(job, semaphore))
        return run_id

    async def _await_job(self, job: RunJob, semaphore: asyncio.Semaphore) -> None:
        try:
            if job.thread is not None:
                await asyncio.to_thread(job.thread.join)
        finally:
            semaphore.release()
            self._global.release()
            self._jobs.pop(job.run_id, None)
            job.subscribers.clear()

    def shutdown(self, timeout: float = 10.0) -> None:
        """Cancel active runs and wait for their worker threads."""
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel_event.set()
        deadline = time.monotonic() + timeout
        for job in jobs:
            if job.thread is not None:
                job.thread.join(max(0.0, deadline - time.monotonic()))
        try:
            self.journal.close()
        except Exception:
            pass

    def stop_all_for_project(self, project_id: str) -> int:
        stopped = 0
        for job in list(self._jobs.values()):
            if job.project_id == project_id:
                job.cancel_event.set()
                stopped += 1
        return stopped

    def stop(self, run_id: str) -> bool:
        job = self._jobs.get(run_id)
        if job is None:
            return False
        job.cancel_event.set()
        self.db.execute("UPDATE runs SET status = ? WHERE id = ? AND status IN ('queued','running')", ("stopping", run_id))
        self._push(job, {"kind": "stopping", "message": "stop requested"})
        return True

    # -- worker ---------------------------------------------------------

    def _work(self, job: RunJob, resume: bool) -> None:
        halted: dict[str, Any] = {}

        def emit(event: dict[str, Any]) -> None:
            if event.get("kind") == "run_finished":
                halted["reason"] = event.get("halted")
            job.emit(event)

        error: str | None = None
        report: dict[str, Any] | None = None
        status = STATUS_FAILED
        try:
            self.db.execute(
                "UPDATE runs SET status = ?, started_at = ? WHERE id = ? AND status = ?",
                (STATUS_RUNNING, self.db.now(), job.run_id, STATUS_QUEUED),
            )
            job.emit({"kind": "run_status", "status": STATUS_RUNNING})
            orchestrator = self._build_orchestrator(job, emit)
            result = asyncio.run(orchestrator.execute(job.goal, resume=resume))
            report = result.to_dict()
            status = STATUS_DONE if result.ok else STATUS_FAILED
            if not result.ok and halted.get("reason") == "cancelled by user":
                status = STATUS_STOPPED
            elif not result.ok:
                error = failure_reason(report)
        except RunCancelled:
            status = STATUS_STOPPED
        except BaseException as exc:  # noqa: BLE001 - worker must always finalise
            status = STATUS_FAILED
            error = f"{type(exc).__name__}: {exc}"
        finally:
            self._finalize(job, status, report, error)

    def _build_orchestrator(self, job: RunJob, emit: Callable[[dict[str, Any]], None]) -> Orchestrator:
        workspace = self.projects.workspace_dir(job.project_id)
        cfg = self.config
        project_row = self.db.fetchone("SELECT config FROM projects WHERE id = ?", (job.project_id,))
        overrides: dict[str, Any] = {}
        if project_row and project_row.get("config"):
            try:
                overrides = json.loads(project_row["config"]) or {}
            except json.JSONDecodeError:
                overrides = {}

        from ..mini.github_tools import GitHubTools

        try:
            github_tools = GitHubTools.from_env(
                workspace,
                mode=self.db.get_setting("github_mode", cfg.github_mode),
                isolation=self.isolation,
            )
        except Exception:
            github_tools = None
        cloud_tools = None
        if self.cloud is not None and overrides.get("cloud", True):
            try:
                cloud_tools = self.cloud.tools_for(job.project_id, workspace, on_event=emit)
            except Exception:
                cloud_tools = None
        browser_tools = None
        if self.cloud is not None and overrides.get("browser", True):
            try:
                browser_tools = self.cloud.browser_tools_for(job.project_id, workspace, on_event=emit)
            except Exception:
                browser_tools = None
        project = ProjectWorkspace(
            workspace,
            github=github_tools,
            cloud=cloud_tools,
            browser=browser_tools,
            isolation=self.isolation,
        )

        limits = Limits(
            max_requests=int(overrides.get("max_requests", cfg.max_requests_per_run)),
            max_seconds=float(overrides.get("max_seconds", cfg.max_seconds_per_run)),
            max_concurrency=int(overrides.get("max_concurrency", 2)),
            max_steps_per_task=int(overrides.get("max_steps", cfg.max_steps_per_task)),
        )
        registry = builtin_registry()
        catalog = ModelCatalog.load_platform(project.cache_dir)
        pin = self._project_pin(job.project_id) or self.db.get_setting("model_pin") or None
        from ..models import primary_model

        router = ModelRouter(
            catalog,
            pin=pin,
            providers=ROUTABLE_PROVIDERS,
            availability=available_providers,
            health=self.health,
            weights=self.db.get_setting("ai_weights") or None,
            primary=primary_model(),
        )
        factory = self.client_factory or default_client_factory
        planner = TemplatePlanner(
            registry=registry,
            include_research=bool(overrides.get("research", True)),
            include_security=bool(overrides.get("security", True)),
        )
        orchestrator = Orchestrator(
            project,
            registry=registry,
            catalog=catalog,
            router=router,
            limits=limits,
            client_factory=factory,
            planner=planner,
            recovery=RecoveryPolicy(max_attempts=int(overrides.get("max_attempts", 2))),
            on_event=emit,
            cancel_event=job.cancel_event,
            quota=self.quota,
            journal=self.journal,
            run_id=job.run_id,
            health=self.health,
        )
        if self.db.get_setting("critic", False):
            orchestrator.verifier.critic = make_llm_critic(
                factory,
                router.choose("qa"),
                orchestrator.resources,
                failover=orchestrator.failover_model,
                health=self.health,
            )
        return orchestrator

    def _project_pin(self, project_id: str) -> str | None:
        row = self.db.fetchone("SELECT config FROM projects WHERE id = ?", (project_id,))
        if not row or not row.get("config"):
            return None
        try:
            config = json.loads(row["config"])
        except (TypeError, json.JSONDecodeError):
            return None
        value = config.get("model_pin") if isinstance(config, dict) else None
        return str(value) if value else None

    # -- events ---------------------------------------------------------

    def _emit_threadsafe(self, job: RunJob, event: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._push, job, event)

    def _push(self, job: RunJob, event: dict[str, Any]) -> None:
        job.seq += 1
        payload = {"seq": job.seq, "at": time.time(), **event}
        try:
            self.db.execute(
                "INSERT INTO events(run_id, seq, kind, payload, created_at) VALUES(?,?,?,?,?)",
                (job.run_id, job.seq, str(event.get("kind", "event")), json.dumps(event, default=str), time.time()),
            )
        except Exception:
            pass
        for queue in list(job.subscribers):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def _finalize(
        self,
        job: RunJob,
        status: str,
        report: dict[str, Any] | None,
        error: str | None,
    ) -> None:
        now = self.db.now()
        self.db.execute(
            "UPDATE runs SET status = ?, finished_at = ?, requests = ?, cost_usd = ?, error = ?, report = ? WHERE id = ?",
            (
                status,
                now,
                int(report.get("requests", 0)) if report else 0,
                float(report.get("cost_usd", 0.0)) if report else 0.0,
                error,
                json.dumps(report, default=str) if report else None,
                job.run_id,
            ),
        )
        self.db.execute(
            "INSERT INTO messages(project_id, role, body, created_at) VALUES(?,?,?,?)",
            (job.project_id, "assistant", _summarise(report, error), now),
        )
        self.projects.touch(job.project_id, status=status)
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(
                self._push,
                job,
                {"kind": "run_status", "status": status, "error": error},
            )

    # -- helpers --------------------------------------------------------

    @staticmethod
    def preview_plan(goal: str, *, research: bool = True, security: bool = True) -> list[dict[str, Any]]:
        """Deterministic plan preview: no model call, no network."""
        planner = TemplatePlanner(registry=builtin_registry(), include_research=research, include_security=security)
        return [
            {"title": t.title, "role": t.role, "acceptance": t.acceptance, "depends_on": t.depends_on}
            for t in planner.plan(goal)
        ]

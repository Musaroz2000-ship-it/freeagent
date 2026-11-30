"""Integration tests: real loop, real tools, several agents on one DAG.

Only the HTTP call to OpenRouter is replaced by a deterministic script
(``tests/conftest.py``). Tools, workspace, verification, recovery, memory and
the executor are the production code paths.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest

from conftest import build_factory
from freeagent.platform import (
    AgentRuntime,
    ExecutionOutcome,
    Limits,
    MessageBus,
    ModelCatalog,
    ModelInfo,
    ModelRouter,
    PlanError,
    ProjectMemory,
    ProjectWorkspace,
    RecoveryPolicy,
    ResourceManager,
    Task,
    TaskExecutionEngine,
    TaskStatus,
    VerificationEngine,
    builtin_registry,
)


def script_for(writes: dict[str, tuple[str, str]], run_command: str | None = None):
    """Default behaviour: research writes a note, implementer writes+runs, qa verifies."""

    def script(role: str, step: int, messages: list) -> tuple:
        if role == "research":
            if step == 0:
                return ("tool", "write_file", {"path": "research.md", "content": "# approach\nuse stdlib\n"})
            return ("final", "research.md written")
        if role in {"backend", "frontend", "mobile", "game", "design", "devops", "lead", "security"}:
            if role in writes and step == 0:
                path, content = writes[role]
                return ("tool", "write_file", {"path": path, "content": content})
            if run_command and step <= 1:
                return ("tool", "run_command", {"command": run_command})
            return ("final", f"{role} finished")
        if role == "qa":
            if step == 0 and run_command:
                return ("tool", "run_command", {"command": run_command})
            return ("final", "all checks passed")
        return ("final", f"no script for role {role}")

    return script


def build_engine(tmp_path, script, *, limits=None, factory=None, verifier=True, recovery=None, transcript_dir=None):
    project = ProjectWorkspace(tmp_path / "proj")
    factory = factory or build_factory(script)
    limits = limits or Limits(max_requests=40, max_concurrency=2, max_steps_per_task=4)
    resources = ResourceManager(limits)
    runtime = AgentRuntime(factory, project.tool_workspace(), resources, transcript_dir=transcript_dir)
    registry = builtin_registry()
    catalog = ModelCatalog(
        [
            ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", 1_000_000, True),
            ModelInfo("google/gemma-4-31b-it:free", 262_144, True),
            ModelInfo("tiny/lfm-3-1.7b:free", 262_144, True),
        ]
    )
    memory = ProjectMemory(project.memory_path)
    bus = MessageBus(memory)
    engine = TaskExecutionEngine(
        registry=registry,
        runtime=runtime,
        resources=resources,
        router=ModelRouter(catalog),
        memory=memory,
        bus=bus,
        verifier=VerificationEngine(project.root) if verifier else None,
        recovery=recovery or RecoveryPolicy(max_attempts=2),
    )
    return engine, project, factory, memory, bus


# --- graph -----------------------------------------------------------------

def test_levels_group_independent_tasks():
    a = Task.create("a", "d", "backend")
    b = Task.create("b", "d", "qa")
    c = Task.create("c", "d", "devops", depends_on=[a.id, b.id])
    levels = TaskExecutionEngine.levels([a, b, c])
    assert [len(level) for level in levels] == [2, 1]


def test_levels_reject_cycle_and_unknown_dependency():
    a = Task.create("a", "d", "backend", depends_on=["task-b"])
    b = Task.create("b", "d", "qa", depends_on=["task-a"])
    a.id, b.id = "task-a", "task-b"
    with pytest.raises(PlanError):
        TaskExecutionEngine.levels([a, b])

    orphan = Task.create("o", "d", "qa", depends_on=["nope"])
    with pytest.raises(PlanError):
        TaskExecutionEngine.levels([orphan])


# --- happy path ------------------------------------------------------------

def test_three_agents_collaborate_on_one_project(tmp_path):
    script = script_for({"backend": ("app.py", "print('todo api ready')\n")}, run_command="python app.py")
    engine, project, factory, memory, bus = build_engine(tmp_path, script)

    research = Task.create("Research", "check approach", "research", acceptance=["file:research.md"])
    build = Task.create("Build", "write app", "backend", acceptance=["file:app.py", "cmd:python app.py"])
    qa = Task.create("Verify", "run it", "qa", depends_on=[build.id])

    outcome = asyncio.run(engine.run([research, build, qa]))

    assert outcome.ok
    assert len(outcome.results) == 3
    assert (project.root / "research.md").is_file()
    assert (project.root / "app.py").read_text() == "print('todo api ready')\n"

    results = outcome.ordered([research, build, qa])
    assert [r.agent for r in results] == ["research", "backend", "qa"]
    assert all(r.ok and r.verification is not None for r in results[:2])
    assert results[1].verification["checks"][1]["ok"] is True

    assert len(memory.results()) == 3
    assert len(bus.transcript()) >= 6
    assert all(t.status is TaskStatus.DONE for t in (research, build, qa))


def test_agents_see_prior_work_through_shared_memory(tmp_path):
    seen_contexts: list[str] = []

    def script(role, step, messages):
        if step == 0:
            seen_contexts.append(messages[0]["content"])
        if role == "research" and step == 0:
            return ("tool", "write_file", {"path": "research.md", "content": "notes"})
        return ("final", "research.md written" if role == "research" else "done")

    engine, _, _, _, _ = build_engine(tmp_path, script, verifier=False)
    research = Task.create("R", "d", "research")
    build = Task.create("B", "d", "backend", depends_on=[research.id])
    asyncio.run(engine.run([research, build]))

    backend_prompt = seen_contexts[-1]
    assert "shared project context" in backend_prompt.lower()
    assert "research.md written" in backend_prompt


def test_independent_tasks_run_in_parallel(tmp_path):
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    def script(role, step, messages):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.15)
        with lock:
            state["active"] -= 1
        return ("final", "done")

    engine, _, _, _, _ = build_engine(tmp_path, script, verifier=False)
    a = Task.create("a", "d", "backend")
    b = Task.create("b", "d", "frontend")

    outcome = asyncio.run(engine.run([a, b]))

    assert outcome.ok
    assert state["peak"] >= 2, "independent tasks should overlap"


# --- verification, recovery, blocking --------------------------------------

def test_verification_failure_triggers_retry_then_failure(tmp_path):
    calls = {"n": 0}

    def script(role, step, messages):
        calls["n"] += 1
        return ("final", "pretending it works")

    engine, project, factory, memory, _ = build_engine(tmp_path, script, recovery=RecoveryPolicy(max_attempts=2))
    task = Task.create("Impossible", "d", "backend", acceptance=["file:never.py"])

    outcome = asyncio.run(engine.run([task]))

    assert not outcome.ok
    result = outcome.results[task.id]
    assert not result.ok
    assert "verification failed" in (result.error or "")
    assert task.status is TaskStatus.FAILED
    assert any(entry["kind"] == "verification_failed" for entry in memory.entries())


def test_model_fallback_switches_to_another_free_model(tmp_path):
    def script(role, step, messages):
        raise RuntimeError("upstream 429")

    engine, _, factory, _, _ = build_engine(tmp_path, script, verifier=False)
    task = Task.create("Fails once", "d", "backend")

    outcome = asyncio.run(engine.run([task]))

    assert not outcome.ok
    assert len(set(factory.models)) >= 2, "recovery must try a different model"


def test_escalation_hands_the_task_to_the_lead(tmp_path):
    def script(role, step, messages):
        if role == "backend":
            raise RuntimeError("backend cannot do it")
        return ("final", "lead fixed it")

    engine, _, _, _, _ = build_engine(tmp_path, script, verifier=False)
    task = Task.create("Needs help", "d", "backend")

    outcome = asyncio.run(engine.run([task]))

    assert outcome.ok
    result = outcome.results[task.id]
    assert result.agent == "lead"
    # attempt 1 (backend) -> model fallback -> attempt 2 (backend) -> escalate -> attempt 3 (lead)
    assert result.attempts == 3


def test_failed_task_blocks_dependents(tmp_path):
    def script(role, step, messages):
        if role == "backend":
            raise RuntimeError("cannot build")
        return ("final", "should not run")

    engine, _, _, _, _ = build_engine(
        tmp_path, script, verifier=False, recovery=RecoveryPolicy(max_attempts=1, max_escalations=0)
    )
    backend = Task.create("Build", "d", "backend")
    qa = Task.create("QA", "d", "qa", depends_on=[backend.id])

    outcome = asyncio.run(engine.run([backend, qa]))

    assert not outcome.ok
    assert qa.status is TaskStatus.BLOCKED
    assert qa.id not in outcome.results


def test_request_budget_stops_the_run(tmp_path):
    script = script_for({}, run_command=None)
    engine, _, factory, _, _ = build_engine(
        tmp_path, script, limits=Limits(max_requests=1, max_concurrency=1, max_steps_per_task=4), verifier=False
    )
    a = Task.create("a", "d", "backend")
    b = Task.create("b", "d", "frontend")

    outcome = asyncio.run(engine.run([a, b]))

    assert not outcome.ok
    assert outcome.halted_reason and "request limit" in outcome.halted_reason
    assert len(factory.models) <= 2


def test_single_agent_cannot_use_tools_outside_its_role(tmp_path):
    outputs: list[str] = []

    def script(role, step, messages):
        if role == "research" and step == 0:
            return ("tool", "github_create_repo", {"name": "sneaky", "confirm": True})
        return ("final", "done")

    engine, _, _, _, _ = build_engine(tmp_path, script, verifier=False)
    research = builtin_registry().get("research")
    assert "github_create_repo" not in research.tools

    task = Task.create("R", "d", "research")
    outcome = asyncio.run(engine.run([task]))
    assert outcome.ok

    memory_entries = [e for e in engine.memory.entries() if e["kind"] == "result"]
    assert memory_entries[0]["ok"] is True


def test_verified_artifacts_count_when_model_never_finalises(tmp_path):
    """A small model that keeps calling tools must not lose real work."""

    def script(role, step, messages):
        return ("tool", "write_file", {"path": f"step{step}.py", "content": "x = 1\n"})

    engine, project, _, _, _ = build_engine(
        tmp_path, script, limits=Limits(max_requests=20, max_concurrency=1, max_steps_per_task=3)
    )
    task = Task.create("Busy agent", "d", "backend", acceptance=["min-files:1"])

    outcome = asyncio.run(engine.run([task]))

    result = outcome.results[task.id]
    assert result.ok, result.error
    assert "acceptance checks passed" in result.summary
    assert result.verification["ok"] is True


def test_transcript_is_written_per_task(tmp_path):
    script = script_for({"backend": ("app.py", "print(1)\n")})
    tr = tmp_path / "transcripts"
    engine, _, _, _, _ = build_engine(tmp_path, script, verifier=False, transcript_dir=tr)
    task = Task.create("T", "d", "backend")

    asyncio.run(engine.run([task]))

    files = list(tr.glob("*.jsonl"))
    assert files, "transcript must be written"
    lines = [json.loads(line) for line in files[0].read_text().splitlines()]
    assert lines[0]["assistant"]["tool_calls"][0]["function"]["name"] == "write_file"
    assert any(line.get("tool") == "write_file" for line in lines)


def test_tasks_without_acceptance_are_flagged_unverified(tmp_path):
    script = script_for({})
    engine, _, _, _, _ = build_engine(tmp_path, script)
    task = Task.create("No criteria", "d", "backend")

    outcome = asyncio.run(engine.run([task]))

    assert outcome.ok
    assert "unverified" in outcome.results[task.id].summary

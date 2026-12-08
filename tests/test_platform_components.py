"""Unit tests for the platform building blocks."""

import asyncio
import json

import pytest

from freeagent.platform import (
    AgentNotFound,
    AgentRegistry,
    AgentSpec,
    CheckResult,
    CommandCheck,
    FileCountCheck,
    FileExistsCheck,
    Limits,
    Message,
    MessageBus,
    MessageKind,
    ModelCatalog,
    ModelInfo,
    ModelRouter,
    ProjectMemory,
    ProjectWorkspace,
    RecoveryPolicy,
    ResourceExhausted,
    ResourceManager,
    StateStore,
    Task,
    TaskStatus,
    VerificationEngine,
    builtin_registry,
    checks_from_acceptance,
)
from freeagent.platform.task import TaskResult


# --- tasks -----------------------------------------------------------------

def test_task_roundtrip():
    task = Task.create("Do it", "desc", "backend", acceptance=["file:a.py"], depends_on=["x"])
    data = task.to_dict()
    restored = Task.from_dict(data)
    assert restored.id == task.id
    assert restored.role == "backend"
    assert restored.acceptance == ["file:a.py"]
    assert restored.status is TaskStatus.PENDING


# --- registry --------------------------------------------------------------

def test_builtin_registry_has_ten_specialists():
    registry = builtin_registry()
    assert len(registry) == 10
    assert {"lead", "backend", "frontend", "mobile", "game", "design", "research", "qa", "security", "devops"} <= set(
        registry.names()
    )


def test_registry_rejects_duplicates_and_unknown_tools():
    registry = AgentRegistry()
    registry.register(AgentSpec(name="x", title="X", system_prompt="p"))
    with pytest.raises(ValueError):
        registry.register(AgentSpec(name="x", title="X", system_prompt="p"))
    with pytest.raises(ValueError):
        registry.register(AgentSpec(name="y", title="Y", system_prompt="p", tools=("rm_rf",)))


def test_registry_resolve_falls_back_and_reports_missing():
    registry = builtin_registry()
    assert registry.resolve("nope", fallback="lead").name == "lead"
    with pytest.raises(AgentNotFound):
        registry.resolve("nope")


def test_new_agent_can_be_added_without_core_changes():
    registry = builtin_registry()
    registry.register(
        AgentSpec(name="data", title="Data Engineer", system_prompt="You build pipelines.", tags=("data",))
    )
    assert "data" in registry.names()
    assert registry.by_tag("data")[0].name == "data"


# --- workspace -------------------------------------------------------------

def test_workspace_guards_escapes_and_lists_files(tmp_path):
    project = ProjectWorkspace(tmp_path / "proj")
    project.write("a/b.txt", "hello")
    assert project.read("a/b.txt") == "hello"
    assert "a/b.txt" in project.files()
    with pytest.raises(Exception):
        project.write("../escape.txt", "x")


def test_workspace_agent_dirs_are_isolated(tmp_path):
    project = ProjectWorkspace(tmp_path / "proj")
    assert project.agent_dir("backend") != project.agent_dir("qa")
    assert "backend" in str(project.agent_dir("backend"))


# --- memory and state ------------------------------------------------------

def test_memory_records_results_and_builds_context(tmp_path):
    memory = ProjectMemory(tmp_path / "memory.jsonl")
    memory.record("result", agent="backend", title="Build API", ok=True, summary="done", files=["a.py"])
    memory.record("decision", agent="lead", text="use sqlite")
    context = memory.context()
    assert "backend" in context and "Build API" in context
    assert "use sqlite" in context
    assert len(memory.results()) == 1
    assert len(memory.decisions()) == 1


def test_state_store_roundtrip(tmp_path):
    store = StateStore(tmp_path / "state.json")
    assert store.load() is None
    store.save({"goal": "g", "tasks": []})
    assert store.load()["goal"] == "g"
    store.clear()
    assert store.load() is None


def test_message_bus_persists_and_drains(tmp_path):
    memory = ProjectMemory(tmp_path / "m.jsonl")
    bus = MessageBus(memory)
    bus.send("lead", "backend", MessageKind.TASK, "build it", task_id="t1")
    assert len(bus.inbox("backend")) == 1
    assert bus.drain("backend")[0].body == "build it"
    assert bus.inbox("backend") == []
    assert memory.entries("message")[0]["message_kind"] == "task"


# --- resources -------------------------------------------------------------

def test_resource_manager_enforces_request_limit():
    manager = ResourceManager(Limits(max_requests=1))
    manager.record_request()
    with pytest.raises(ResourceExhausted):
        manager.check()


def test_resource_manager_enforces_time_and_cost_limits():
    ticks = iter([0.0, 100.0, 100.0, 100.0])
    manager = ResourceManager(Limits(max_seconds=10), clock=lambda: next(ticks))
    with pytest.raises(ResourceExhausted):
        manager.check()

    costly = ResourceManager(Limits(max_cost_usd=0.0))
    costly.record_request(cost_usd=0.01)
    with pytest.raises(ResourceExhausted):
        costly.check()


def test_resource_manager_limits_concurrency():
    async def scenario():
        manager = ResourceManager(Limits(max_concurrency=2, max_requests=10))
        active = 0
        peak = 0

        async def worker():
            nonlocal active, peak
            async with manager.slot():
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.01)
                active -= 1

        await asyncio.gather(*(worker() for _ in range(6)))
        return peak

    assert asyncio.run(scenario()) == 2


# --- router ----------------------------------------------------------------

def _catalog():
    return ModelCatalog(
        [
            ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", 1_000_000, True),
            ModelInfo("google/gemma-4-31b-it:free", 262_144, True),
            ModelInfo("tiny/ctx:free", 8_000, True),
            ModelInfo("paid/model", 1_000_000, True),
            ModelInfo("no-tools:free", 100_000, False),
        ]
    )


def test_catalog_filters_paid_and_toolless_models():
    ids = {m.id for m in _catalog().free()}
    assert "paid/model" not in ids
    assert "no-tools:free" not in ids
    assert "google/gemma-4-31b-it:free" in ids


def test_router_prefers_hint_then_context():
    router = ModelRouter(_catalog())
    assert router.choose("backend", hints=("gemma",)) == "google/gemma-4-31b-it:free"
    assert router.choose("backend", hints=("no-such-hint",)) == "nvidia/nemotron-3-ultra-550b-a55b:free"


def test_router_deprioritises_failed_models():
    router = ModelRouter(_catalog())
    router.record_failure("nvidia/nemotron-3-ultra-550b-a55b:free")
    assert router.choose("backend") == "google/gemma-4-31b-it:free"


def test_router_pin_and_free_guard():
    router = ModelRouter(_catalog(), pin="google/gemma-4-31b-it:free")
    assert router.choose("qa") == "google/gemma-4-31b-it:free"
    with pytest.raises(Exception):
        ModelRouter(_catalog(), pin="openai/gpt-4o").choose("qa")


def test_router_excludes_tried_models():
    router = ModelRouter(_catalog())
    chosen = router.choose("backend", exclude={"nvidia/nemotron-3-ultra-550b-a55b:free"})
    assert chosen != "nvidia/nemotron-3-ultra-550b-a55b:free"


def test_catalog_cache_roundtrip(tmp_path):
    cache = tmp_path / "models.json"
    fetcher = lambda: [{"id": "x/y:free", "context": 1000, "tools": True}]
    first = ModelCatalog.load(cache, fetcher=fetcher)
    assert [m.id for m in first.models()] == ["x/y:free"]
    assert json.loads(cache.read_text())["models"][0]["id"] == "x/y:free"

    second = ModelCatalog.load(cache, fetcher=lambda: pytest.fail("cache should be used"))
    assert [m.id for m in second.models()] == ["x/y:free"]


# --- verification ----------------------------------------------------------

def test_file_and_command_checks(tmp_path):
    (tmp_path / "app.py").write_text("print('hello')\n")
    assert FileExistsCheck("app.py").run(tmp_path).ok
    assert not FileExistsCheck("missing.py").run(tmp_path).ok
    assert FileExistsCheck("app.py", "hello").run(tmp_path).ok
    assert not FileExistsCheck("app.py", "bye").run(tmp_path).ok

    ok = CommandCheck("python app.py", contains="hello").run(tmp_path)
    assert ok.ok
    bad = CommandCheck("python missing.py").run(tmp_path)
    assert not bad.ok


def test_file_count_check(tmp_path):
    (tmp_path / "a.py").write_text("x")
    (tmp_path / "b.py").write_text("x")
    assert FileCountCheck(2, ".py").run(tmp_path).ok
    assert not FileCountCheck(3, ".py").run(tmp_path).ok


def test_acceptance_dsl_parsing():
    checks = checks_from_acceptance(["file:a.py", "file:b.py:needle", "cmd:python a.py", "min-files:2:.py", "junk"])
    assert len(checks) == 4
    assert isinstance(checks[0], FileExistsCheck)
    assert checks[1].contains == "needle"
    assert isinstance(checks[2], CommandCheck)
    assert isinstance(checks[3], FileCountCheck)


def test_verification_engine_runs_all_checks(tmp_path):
    (tmp_path / "a.py").write_text("print('ok')\n")
    engine = VerificationEngine(tmp_path)
    task = Task.create("t", "d", "backend", acceptance=["file:a.py", "cmd:python a.py"])
    report = asyncio.run(engine.verify(task, TaskResult("t", "backend", "m", True)))
    assert report.ok and len(report.checks) == 2


def test_verification_engine_rejects_on_failed_check(tmp_path):
    engine = VerificationEngine(tmp_path)
    task = Task.create("t", "d", "backend", acceptance=["file:missing.py"])
    report = asyncio.run(engine.verify(task, TaskResult("t", "backend", "m", True)))
    assert not report.ok


def test_critic_can_reject_and_does_not_crash_on_error(tmp_path):
    async def rejecting(task, result):
        return False, "output does not match the task"

    task = Task.create("t", "d", "backend")
    report = asyncio.run(VerificationEngine(tmp_path, critic=rejecting).verify(task, TaskResult("t", "b", "m", True)))
    assert not report.ok and report.checks[-1].name == "critic"

    async def broken(task, result):
        raise RuntimeError("critic down")

    report = asyncio.run(VerificationEngine(tmp_path, critic=broken).verify(task, TaskResult("t", "b", "m", True)))
    assert report.ok
    assert "critic unavailable" in report.notes


# --- recovery --------------------------------------------------------------

def test_recovery_ladder():
    policy = RecoveryPolicy(max_attempts=2, escalate_to="lead", max_escalations=1)
    first = policy.decide(attempt=1, error="boom", role="backend", tried_models=[])
    assert first.kind == "fallback_model"

    second = policy.decide(attempt=2, error="boom", role="backend", tried_models=["m1"])
    assert second.kind == "escalate" and second.role == "lead"

    third = policy.decide(attempt=2, error="boom", role="lead", tried_models=["m1"], escalations=1)
    assert third.kind == "abort"


def test_recovery_retries_when_model_already_switched():
    policy = RecoveryPolicy(max_attempts=3)
    action = policy.decide(attempt=2, error="boom", role="backend", tried_models=["m1"])
    assert action.kind == "retry"


def test_verification_marks_missing_criteria_as_unverified(tmp_path):
    engine = VerificationEngine(tmp_path)
    task = Task.create("t", "d", "qa")
    report = asyncio.run(engine.verify(task, TaskResult("t", "qa", "m", True)))
    assert report.ok and report.unverified
    assert "unverified" in report.summary()
    assert report.to_dict()["unverified"] is True


def test_file_exists_check_cannot_read_outside_the_workspace(tmp_path):
    (tmp_path / "app.py").write_text("hello\n", encoding="utf-8")
    (tmp_path / "passwd").symlink_to("/etc/passwd")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "environ").symlink_to("/proc/self/environ")
    (tmp_path / "inside").symlink_to(tmp_path / "app.py")

    assert FileExistsCheck("app.py").run(tmp_path).ok
    assert FileExistsCheck("app.py", "hello").run(tmp_path).ok

    for bad in ("/etc/passwd", "../../etc/passwd", "/proc/self/environ", ".git/config"):
        result = FileExistsCheck(bad, "root:").run(tmp_path)
        assert not result.ok, bad
        assert result.detail == "file is outside the workspace", bad

    for link in ("passwd", "sub/environ", "inside"):
        assert not FileExistsCheck(link, "hello").run(tmp_path).ok, link
        assert not FileExistsCheck(link).run(tmp_path).ok, link

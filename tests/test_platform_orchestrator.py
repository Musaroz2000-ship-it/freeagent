"""End-to-end orchestrator tests: planning, multi-agent run, persistence, resume."""

from __future__ import annotations

import asyncio
import json

import pytest

from conftest import build_factory
from freeagent.platform import (
    Limits,
    ModelCatalog,
    ModelInfo,
    Orchestrator,
    ProjectWorkspace,
    RecoveryPolicy,
    TemplatePlanner,
    builtin_registry,
)

GOAL = "build a todo REST API with deploy notes"

CATALOG = ModelCatalog(
    [
        ModelInfo("nvidia/nemotron-3-ultra-550b-a55b:free", 1_000_000, True),
        ModelInfo("google/gemma-4-31b-it:free", 262_144, True),
    ]
)


def full_script(role, step, messages):
    if role == "research":
        if step == 0:
            return ("tool", "write_file", {"path": "research.md", "content": "# approach\nstdlib\n"})
        return ("final", "research.md written")
    if role == "backend":
        if step == 0:
            return ("tool", "write_file", {"path": "app.py", "content": "def add(a, b):\n    return a + b\n\nprint(add(2, 3))\n"})
        if step == 1:
            return ("tool", "run_command", {"command": "python app.py"})
        return ("final", "app.py created; python app.py prints 5")
    if role == "qa":
        if step == 0:
            return ("tool", "run_command", {"command": "python app.py"})
        return ("final", "verified: output is 5")
    if role == "devops":
        if step == 0:
            return ("tool", "write_file", {"path": "deploy.md", "content": "Deploy on GitHub Pages.\n"})
        return ("final", "deploy notes added")
    return ("final", "done")


def failing_qa_script(role, step, messages):
    if role == "qa":
        raise RuntimeError("qa harness exploded")
    return full_script(role, step, messages)


def build(tmp_path, script, *, limits=None, planner=None, name="proj", recovery=None):
    project = ProjectWorkspace(tmp_path / name)
    return Orchestrator(
        project,
        catalog=CATALOG,
        limits=limits or Limits(max_requests=20, max_concurrency=2, max_seconds=60, max_steps_per_task=4),
        client_factory=build_factory(script),
        planner=planner or TemplatePlanner(registry=builtin_registry()),
        recovery=recovery or RecoveryPolicy(max_attempts=2),
        use_catalog_cache=False,
    )


# --- planning --------------------------------------------------------------

def test_template_plan_builds_dependency_graph():
    planner = TemplatePlanner(registry=builtin_registry())
    tasks = planner.plan(GOAL)
    roles = [t.role for t in tasks]
    assert roles[0] == "research"
    assert "backend" in roles and "qa" in roles and "devops" in roles
    implement = next(t for t in tasks if t.role == "backend")
    qa = next(t for t in tasks if t.role == "qa")
    assert implement.id in qa.depends_on
    assert next(t for t in tasks if t.role == "research").id in implement.depends_on


def test_llm_planner_falls_back_when_model_returns_junk(tmp_path):
    from freeagent.platform import LlmPlanner

    factory = build_factory(lambda role, step, messages: ("final", "not json at all"))
    planner = LlmPlanner(
        factory, model="nvidia/nemotron-3-ultra-550b-a55b:free", registry=builtin_registry()
    )
    tasks = planner.plan("build a landing page")
    assert tasks and all(t.role for t in tasks)


# --- full run --------------------------------------------------------------

def test_full_multi_agent_run_produces_verified_project(tmp_path):
    orchestrator = build(tmp_path, full_script)

    report = asyncio.run(orchestrator.execute(GOAL))

    assert report.ok, [r for r in report.results if not r["ok"]]
    assert len(report.tasks) >= 4
    agents = {r["agent"] for r in report.results}
    assert {"research", "backend", "qa", "devops"} <= agents

    root = orchestrator.project.root
    assert (root / "research.md").is_file()
    assert (root / "app.py").is_file()
    assert (root / "deploy.md").is_file()

    backend = next(r for r in report.results if r["agent"] == "backend")
    assert backend["verification"]["ok"] is True

    assert report.requests > 0
    assert report.cost_usd == 0.0
    assert report.state_path and (root / ".freeagent" / "platform" / "state.json").is_file()
    assert (root / ".freeagent" / "platform" / "memory.jsonl").is_file()


def test_run_records_plan_results_and_messages(tmp_path):
    orchestrator = build(tmp_path, full_script)
    asyncio.run(orchestrator.execute(GOAL))

    kinds = [entry["kind"] for entry in orchestrator.memory.entries()]
    assert kinds.count("result") >= 4
    assert "plan" in kinds and "run_started" in kinds and "run_finished" in kinds
    assert any(m["kind"] == "task" for m in orchestrator.bus.transcript())

    state = json.loads((orchestrator.project.root / ".freeagent" / "platform" / "state.json").read_text())
    assert state["status"] == "done"
    assert len(state["results"]) >= 4


def test_report_is_json_serialisable(tmp_path):
    report = asyncio.run(build(tmp_path, full_script).execute(GOAL))
    payload = json.dumps(report.to_dict(), ensure_ascii=False)
    assert GOAL in payload and "requests" in payload


# --- limits and failures ---------------------------------------------------

def test_orchestrator_honours_request_budget(tmp_path):
    orchestrator = build(
        tmp_path, full_script, limits=Limits(max_requests=2, max_concurrency=1, max_seconds=60, max_steps_per_task=4)
    )
    report = asyncio.run(orchestrator.execute(GOAL))

    assert not report.ok
    assert report.requests <= 2


def test_failed_task_blocks_the_rest_of_the_dag(tmp_path):
    orchestrator = build(
        tmp_path,
        failing_qa_script,
        limits=None,
        recovery=RecoveryPolicy(max_attempts=2, max_escalations=0),
    )
    report = asyncio.run(orchestrator.execute(GOAL))

    qa = next(t for t in report.tasks if t["role"] == "qa")
    assert qa["status"] in {"failed", "blocked"}
    assert not report.ok


# --- persistence and resume ------------------------------------------------

def test_resume_skips_completed_tasks(tmp_path):
    first = build(tmp_path, failing_qa_script, recovery=RecoveryPolicy(max_attempts=2, max_escalations=0))
    report1 = asyncio.run(first.execute(GOAL))
    assert not report1.ok
    done1 = {r["agent"] for r in report1.results if r["ok"]}
    assert {"research", "backend"} <= done1

    second = build(tmp_path, full_script)
    report2 = asyncio.run(second.execute(GOAL, resume=True))

    assert report2.ok
    agents_run_again = [entry["role"] for entry in second.runtime.client_factory.log]
    assert "research" not in agents_run_again, "completed research must not rerun"
    assert "backend" not in agents_run_again, "completed backend must not rerun"
    assert "qa" in agents_run_again

    carried = {r["agent"] for r in report2.results if r["ok"]}
    assert {"research", "backend", "qa"} <= carried


def test_state_survives_a_new_orchestrator_instance(tmp_path):
    asyncio.run(build(tmp_path, full_script).execute(GOAL))

    fresh = build(tmp_path, full_script)
    saved = fresh.state.load()
    assert saved is not None
    assert saved["goal"] == GOAL
    assert len(saved["results"]) >= 4


def test_goal_mentioning_tests_adds_pytest_acceptance():
    planner = TemplatePlanner(registry=builtin_registry())
    tasks = planner.plan("build a python module with a pytest test suite")
    qa = next(t for t in tasks if t.role == "qa")
    assert qa.acceptance == ["cmd:python -m pytest -q"]

"""Small free models repeat themselves; the loop must nudge before giving up."""

from __future__ import annotations

import asyncio

import pytest

from conftest import build_factory
from freeagent.platform import (
    AgentRuntime,
    Limits,
    ProjectWorkspace,
    ResourceManager,
    Task,
    builtin_registry,
)


def build_runtime(tmp_path, script, *, max_steps=6):
    project = ProjectWorkspace(tmp_path / "proj")
    limits = Limits(max_requests=20, max_steps_per_task=max_steps)
    resources = ResourceManager(limits)
    runtime = AgentRuntime(
        build_factory(script),
        project.tool_workspace(),
        resources,
        transcript_dir=project.internal_dir / "platform" / "transcripts",
    )
    spec = builtin_registry().resolve("backend")
    task = Task.create("Build the page", "write index.html", "backend", acceptance=["file:index.html"])
    return runtime, spec, task, project, resources


def test_a_repeated_call_is_nudged_and_the_task_recovers(tmp_path):
    """The model repeats read_file twice, then writes the file and finishes."""

    def script(role, step, messages):
        if step <= 2:
            return ("tool", "read_file", {"path": "index.html"})
        if step == 3:
            return ("tool", "write_file", {"path": "index.html", "content": "<h1>ok</h1>"})
        return ("final", "index.html written")

    runtime, spec, task, project, _ = build_runtime(tmp_path, script)
    result = asyncio.run(runtime.run(spec, task, model="nvidia/nemotron-3-ultra-550b-a55b:free"))

    assert result.ok is True, result.error
    assert (project.root / "index.html").read_text() == "<h1>ok</h1>"
    transcript = (project.internal_dir / "platform" / "transcripts").glob("*.jsonl")
    text = "".join(path.read_text() for path in transcript)
    assert '"nudge"' in text
    assert "will not change" in text


def test_a_stuck_model_still_fails_after_the_nudges(tmp_path):
    calls = {"n": 0}

    def script(role, step, messages):
        calls["n"] += 1
        return ("tool", "read_file", {"path": "index.html"})

    runtime, spec, task, _, _ = build_runtime(tmp_path, script, max_steps=12)
    result = asyncio.run(runtime.run(spec, task, model="nvidia/nemotron-3-ultra-550b-a55b:free"))

    assert result.ok is False
    assert result.error == "repeated_tool_call"
    # Two identical calls are allowed, then two nudges, then it stops.
    assert calls["n"] <= 6


def test_a_repeat_of_a_write_is_not_fatal_on_its_own(tmp_path):
    """Identical write_file calls are idempotent; the nudge must not lose the file."""

    def script(role, step, messages):
        if step <= 3:
            return ("tool", "write_file", {"path": "index.html", "content": "<h1>ok</h1>"})
        return ("final", "done")

    runtime, spec, task, project, _ = build_runtime(tmp_path, script)
    result = asyncio.run(runtime.run(spec, task, model="nvidia/nemotron-3-ultra-550b-a55b:free"))

    assert result.ok is True
    assert (project.root / "index.html").exists()


def test_a_spent_budget_reaches_the_executor_instead_of_failing_the_task(tmp_path):
    """Running out of requests must halt the run, not look like a model failure."""
    from freeagent.platform import ResourceExhausted

    def script(role, step, messages):
        return ("tool", "list_files", {})

    runtime, spec, task, _, resources = build_runtime(tmp_path, script, max_steps=10)
    resources.limits.max_requests = 1
    with pytest.raises(ResourceExhausted):
        asyncio.run(runtime.run(spec, task, model="nvidia/nemotron-3-ultra-550b-a55b:free"))

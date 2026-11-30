"""Goal decomposition: deterministic template planner and an optional LLM planner."""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Protocol

from .registry import AgentRegistry
from .task import PlanError, Task

DOMAIN_ROLES = (
    (("mobile", "expo", "react native", "ios", "android"), "mobile"),
    (("game", "pygame", "canvas game", "arcade"), "game"),
    (("api", "backend", "server", "database", "cli", "telegram", "bot", "chatbot"), "backend"),
    (
        (
            "website", "landing", "frontend", "page", "dashboard", "ui",
            "store", "shop", "ecommerce", "e-commerce", "cart", "catalog",
        ),
        "frontend",
    ),
)

UI_WORDS = ("website", "landing", "page", "ui", "dashboard", "frontend", "design")
OPS_WORDS = ("deploy", "docker", "ci", "pipeline", "github actions", "release")
SECURITY_WORDS = (
    "auth", "authentication", "authorization", "security", "token", "secret",
    "login", "password", "session", "payment",
)
QA_TEST_WORDS = ("test", "tests", "pytest", "unittest")


class Planner(Protocol):
    def plan(self, goal: str) -> list[Task]: ...


def _matches(text: str, words: tuple[str, ...] | list[str]) -> bool:
    """Whole-word match; substring matching would make 'build' hit 'ui'."""
    return any(re.search(rf"\b{re.escape(word)}\b", text) for word in words)


def _pick_role(goal: str) -> str:
    lowered = goal.lower()
    for words, role in DOMAIN_ROLES:
        if _matches(lowered, words):
            return role
    return "backend"


class TemplatePlanner:
    """Deterministic plan: research -> implement -> qa -> review -> ops."""

    def __init__(
        self,
        *,
        include_research: bool = True,
        include_security: bool = True,
        include_design: bool = True,
        include_ops: bool = True,
        registry: AgentRegistry | None = None,
    ) -> None:
        self.include_research = include_research
        self.include_security = include_security
        self.include_design = include_design
        self.include_ops = include_ops
        self.registry = registry

    def plan(self, goal: str) -> list[Task]:
        goal = goal.strip()
        if not goal:
            raise PlanError("goal is empty")
        lowered = goal.lower()
        implementer = _pick_role(goal)
        tasks: list[Task] = []
        research_id: str | None = None

        if self.include_research:
            research = Task.create(
                "Research the approach",
                f"Goal: {goal}\n\nWrite research.md with the chosen approach, the main "
                "risks and the concrete file layout you recommend for the implementation.",
                "research",
                acceptance=["file:research.md"],
                priority=2,
            )
            tasks.append(research)
            research_id = research.id

        if self.include_design and _matches(lowered, UI_WORDS):
            design = Task.create(
                "Define the interface",
                f"Goal: {goal}\n\nWrite design.md with layout, component hierarchy, "
                "spacing and colour decisions that the implementer must follow.",
                "design",
                depends_on=[research_id] if research_id else [],
                acceptance=["file:design.md"],
                priority=1,
            )
            tasks.append(design)

        implement = Task.create(
            "Implement the product",
            f"Goal: {goal}\n\nBuild the working product in the project root. Keep it "
            "runnable with no paid services and no build step unless required.",
            implementer,
            depends_on=[research_id] if research_id else [],
            acceptance=["min-files:1"],
            priority=3,
        )
        tasks.append(implement)

        qa_acceptance = ["cmd:python -m pytest -q"] if _matches(lowered, QA_TEST_WORDS) else []
        qa = Task.create(
            "Verify the implementation",
            f"Goal: {goal}\n\nThe implementation is in the project root. Run it, write "
            "tests if useful, and report the exact commands and outputs. Do not edit "
            "product code to make a test pass.",
            "qa",
            depends_on=[implement.id],
            acceptance=qa_acceptance,
            priority=4,
        )
        tasks.append(qa)

        if self.include_security and _matches(lowered, SECURITY_WORDS):
            tasks.append(
                Task.create(
                    "Security review",
                    f"Goal: {goal}\n\nReview the code in the project root and write "
                    "security-review.md with findings, severity and fixes.",
                    "security",
                    depends_on=[implement.id],
                    acceptance=["file:security-review.md"],
                    priority=4,
                )
            )

        if self.include_ops and _matches(lowered, OPS_WORDS):
            tasks.append(
                Task.create(
                    "Add free-tier delivery",
                    f"Goal: {goal}\n\nAdd a runnable script, CI config or deployment "
                    "notes that work on free tiers only.",
                    "devops",
                    depends_on=[qa.id],
                    acceptance=[],
                    priority=5,
                )
            )

        return tasks


PLAN_PROMPT = """You are the Lead Developer planning a software project.
Return ONLY a JSON array. Each item: {{"title": "...", "description": "...",
"role": "...", "depends_on_index": null}}.
"role" must be one of: {roles}. "depends_on_index" is the 0-based index of a
previous item or null. Keep it to at most {max_tasks} tasks.
Goal: {goal}
"""


class LlmPlanner:
    """Optional planner that asks the Lead Developer for a JSON plan."""

    def __init__(
        self,
        client_factory: Callable[[str], Any],
        *,
        model: str,
        registry: AgentRegistry,
        fallback: Planner | None = None,
        max_tasks: int = 5,
    ) -> None:
        self.client_factory = client_factory
        self.model = model
        self.registry = registry
        self.fallback = fallback or TemplatePlanner(registry=registry)
        self.max_tasks = max_tasks

    def plan(self, goal: str) -> list[Task]:
        prompt = PLAN_PROMPT.format(
            roles=", ".join(self.registry.names()), max_tasks=self.max_tasks, goal=goal
        )
        try:
            client = self.client_factory(self.model)
            response = client.chat([{"role": "user", "content": prompt}], None)
            text = response.message.get("content") or ""
            return self._parse(text, goal)
        except Exception:
            return self.fallback.plan(goal)

    def _parse(self, text: str, goal: str) -> list[Task]:
        match = re.search(r"\[.*\]", text, re.S)
        if not match:
            raise PlanError("planner returned no JSON array")
        items = json.loads(match.group(0))
        if not isinstance(items, list) or not items:
            raise PlanError("planner returned an empty plan")
        tasks: list[Task] = []
        for item in items[: self.max_tasks]:
            role = str(item.get("role", "")).strip()
            if not self.registry.has(role):
                role = "lead"
            depends: list[str] = []
            index = item.get("depends_on_index")
            if isinstance(index, int) and 0 <= index < len(tasks):
                depends = [tasks[index].id]
            tasks.append(
                Task.create(
                    str(item.get("title") or "Task"),
                    str(item.get("description") or goal),
                    role,
                    depends_on=depends,
                )
            )
        if not tasks:
            raise PlanError("planner produced no usable tasks")
        return tasks

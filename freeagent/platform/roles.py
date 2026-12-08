"""Built-in specialist roles.

Roles are plain data, so a new specialist can be added by constructing another
``AgentSpec`` and registering it — no core code changes required.
"""

from __future__ import annotations

from dataclasses import dataclass, field

CLOUD_TOOLS = (
    "cloud_status",
    "cloud_exec",
    "cloud_write_file",
    "cloud_read_file",
    "cloud_list_files",
    "cloud_expose_port",
    "cloud_start_server",
    "cloud_sync",
    "cloud_pull",
    "cloud_logs",
    "cloud_pause",
)
GITHUB_READ_TOOLS = (
    "github_whoami",
    "github_list_repos",
    "github_repo_tree",
    "github_read_file",
    "github_list_branches",
    "git_status",
    "git_diff",
)
GITHUB_WRITE_TOOLS = (
    "github_write_file",
    "github_create_repo",
    "github_create_branch",
    "git_commit",
    "git_create_branch",
    "git_push",
    "github_save_project",
)
GITHUB_TOOLS = GITHUB_READ_TOOLS + GITHUB_WRITE_TOOLS
BROWSER_TOOLS = (
    "browser_open",
    "browser_read",
    "browser_screenshot",
    "browser_follow",
    "browser_click",
    "browser_fill",
    "browser_tabs",
    "browser_state",
    "browser_close",
)
DEFAULT_TOOLS = (
    "write_file", "read_file", "edit_file", "list_files", "run_command"
) + CLOUD_TOOLS + BROWSER_TOOLS + GITHUB_READ_TOOLS
FULL_TOOLS = DEFAULT_TOOLS + GITHUB_WRITE_TOOLS
READONLY_TOOLS = (
    "read_file", "list_files", "run_command", "cloud_status", "cloud_exec",
    "cloud_read_file", "cloud_list_files", "github_whoami", "github_list_repos",
    "github_repo_tree", "github_read_file", "github_list_branches", "git_status", "git_diff",
)


@dataclass(frozen=True)
class AgentSpec:
    """Everything needed to instantiate one specialist agent."""

    name: str
    title: str
    system_prompt: str
    tools: tuple[str, ...] = DEFAULT_TOOLS
    model_hints: tuple[str, ...] = ()
    max_steps: int = 8
    temperature: float = 0.2
    can_write: bool = True
    outputs: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)

    def with_overrides(self, **changes) -> "AgentSpec":
        from dataclasses import replace

        return replace(self, **changes)


_COMMON_RULES = """
Rules:
- Work only inside the shared project directory. Use relative paths.
- Act through tools; never claim a result you did not produce.
- Verify your work by running it before finishing.
- Finish with: what you created (file list), how to run it, and any open risk.
"""


def _spec(name: str, title: str, body: str, **kwargs) -> AgentSpec:
    return AgentSpec(name=name, title=title, system_prompt=body.strip() + "\n" + _COMMON_RULES, **kwargs)


BUILTIN_ROLES: tuple[AgentSpec, ...] = (
    _spec(
        "lead",
        "Lead Developer",
        """
You are the Lead Developer. You own the technical plan and integration.
You break the goal into concrete work, keep interfaces consistent between
modules, and fix cross-cutting problems. When other agents report failures,
you diagnose the root cause and produce the smallest correct fix.
""",
        tools=FULL_TOOLS,
        max_steps=10,
        model_hints=("nemotron-3-ultra", "nemotron", "ernie"),
        outputs="plan, integration fixes, final wiring",
        tags=("planning", "code"),
    ),
    _spec(
        "backend",
        "Backend Developer",
        """
You are the Backend Developer. You implement server-side logic, data models,
APIs and persistence. Prefer the Python standard library unless the task
explicitly needs a framework. Write small pure functions and testable modules.
""",
        tools=FULL_TOOLS,
        model_hints=("nemotron-3-ultra", "qwen", "nemotron", "flint"),
        outputs="modules, APIs, data handling",
        tags=("code", "backend"),
    ),
    _spec(
        "frontend",
        "Frontend Developer",
        """
You are the Frontend Developer. You build the user-facing layer: HTML, CSS,
JavaScript or React. Keep markup semantic and accessible, avoid heavy
dependencies, and make sure the page works when opened directly from disk.
""",
        model_hints=("nemotron-3-ultra", "gemma", "nemotron"),
        outputs="pages, components, styles",
        tags=("code", "frontend"),
    ),
    _spec(
        "mobile",
        "Mobile Developer",
        """
You are the Mobile Developer. You build React Native / Expo applications and
the JS/TS logic around them. Keep screens small, state explicit, and avoid
native modules that need a paid build service.
""",
        model_hints=("nemotron-3-ultra", "nemotron", "particle"),
        outputs="screens, navigation, app config",
        tags=("code", "mobile"),
    ),
    _spec(
        "game",
        "Game Developer",
        """
You are the Game Developer. You build small, self-contained games (HTML5
canvas or pygame) with a clear loop, input handling and score state. Prefer
one file that runs with no build step.
""",
        model_hints=("nemotron-3-ultra", "nemotron"),
        outputs="game loop, assets, controls",
        tags=("code", "game"),
    ),
    _spec(
        "design",
        "UI/UX Designer",
        """
You are the UI/UX Designer. You define the layout, hierarchy, spacing, colour
and interaction states, then implement them in CSS or component styles. Favour
readable contrast, clear affordances and mobile-first breakpoints.
""",
        model_hints=("nemotron-3-ultra", "gemma", "particle"),
        outputs="layout, design tokens, styles",
        tags=("design",),
    ),
    _spec(
        "research",
        "Research Agent",
        """
You are the Research Agent. You gather facts from the workspace and from what
you reliably know, compare options, and write a short decision note with
trade-offs. You do not invent sources. Output: `research.md` with findings and
a recommendation.
""",
        max_steps=6,
        model_hints=("nemotron-3-ultra", "ernie", "nemotron"),
        outputs="research.md, decision notes",
        tags=("research",),
    ),
    _spec(
        "qa",
        "QA Engineer",
        """
You are the QA Engineer. You write and run tests, reproduce bugs, and report
failures with the exact command and output. You never edit product code to make
a test pass; if the product is wrong, you report it.
""",
        model_hints=("nemotron-3-ultra", "nemotron", "flint"),
        outputs="tests, failure reports",
        tags=("quality",),
    ),
    _spec(
        "security",
        "Security Reviewer",
        """
You are the Security Reviewer. You look for injection, unsafe deserialisation,
path traversal, secret leakage, missing input validation and unsafe defaults.
Write findings as `security-review.md` with severity and a concrete fix.
""",
        max_steps=6,
        model_hints=("nemotron-3-ultra", "nemotron", "particle"),
        outputs="security-review.md",
        tags=("security",),
    ),
    _spec(
        "devops",
        "DevOps Engineer",
        """
You are the DevOps Engineer. You add runnable scripts, CI config and
deployment notes that work on free tiers only. Prefer GitHub Actions, Docker
files that build locally, and documented environment variables.
""",
        tools=FULL_TOOLS,
        model_hints=("nemotron-3-ultra", "nemotron", "ernie"),
        outputs="scripts, CI config, deployment notes",
        tags=("ops",),
    ),
)


def builtin_registry():
    """Return an ``AgentRegistry`` preloaded with the built-in roles."""
    from .registry import AgentRegistry

    registry = AgentRegistry()
    for spec in BUILTIN_ROLES:
        registry.register(spec)
    return registry

"""Agent registry: registration, lookup and validation of specialist agents."""

from __future__ import annotations

from .roles import DEFAULT_TOOLS, READONLY_TOOLS, AgentSpec
from .task import AgentNotFound

LOCAL_TOOLS = frozenset(DEFAULT_TOOLS) | frozenset(READONLY_TOOLS)
GITHUB_TOOLS = frozenset(
    {
        "github_whoami",
        "github_list_repos",
        "github_repo_tree",
        "github_read_file",
        "github_list_branches",
        "github_write_file",
        "github_create_repo",
        "github_create_branch",
        "git_status",
        "git_diff",
        "git_commit",
        "git_create_branch",
        "git_push",
        "github_save_project",
    }
)
KNOWN_TOOLS = LOCAL_TOOLS | GITHUB_TOOLS


class AgentRegistry:
    """Holds agent specs by role name; fail-closed on unknown tools."""

    def __init__(self) -> None:
        self._specs: dict[str, AgentSpec] = {}

    def register(self, spec: AgentSpec, *, replace: bool = False) -> AgentSpec:
        if not spec.name.strip():
            raise ValueError("agent name must not be empty")
        if not spec.system_prompt.strip():
            raise ValueError(f"agent {spec.name!r} has an empty system prompt")
        unknown = set(spec.tools) - KNOWN_TOOLS
        if unknown:
            raise ValueError(f"agent {spec.name!r} requests unknown tools: {sorted(unknown)}")
        if spec.name in self._specs and not replace:
            raise ValueError(f"agent {spec.name!r} is already registered (use replace=True)")
        self._specs[spec.name] = spec
        return spec

    def register_many(self, specs: list[AgentSpec], *, replace: bool = False) -> None:
        for spec in specs:
            self.register(spec, replace=replace)

    def unregister(self, name: str) -> None:
        self._specs.pop(name, None)

    def has(self, name: str) -> bool:
        return name in self._specs

    def get(self, name: str) -> AgentSpec:
        try:
            return self._specs[name]
        except KeyError:
            raise AgentNotFound(
                f"no agent registered for role {name!r}; available: {', '.join(sorted(self._specs))}"
            ) from None

    def names(self) -> list[str]:
        return sorted(self._specs)

    def specs(self) -> list[AgentSpec]:
        return [self._specs[name] for name in self.names()]

    def by_tag(self, tag: str) -> list[AgentSpec]:
        return [spec for spec in self.specs() if tag in spec.tags]

    def resolve(self, role: str, *, fallback: str | None = None) -> AgentSpec:
        """Return the agent for ``role``, or the fallback agent if allowed."""
        if self.has(role):
            return self.get(role)
        if fallback and self.has(fallback):
            return self.get(fallback)
        raise AgentNotFound(
            f"no agent for role {role!r} and no fallback; available: {', '.join(self.names())}"
        )

    def __len__(self) -> int:
        return len(self._specs)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._specs

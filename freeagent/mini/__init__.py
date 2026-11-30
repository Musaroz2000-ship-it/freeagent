"""Minimal, dependency-free agent engine (OpenRouter + own tool loop)."""

from .client import ChatResult, MissingAPIKey, OpenRouterClient, OpenRouterError
from .github import GitHubClient, GitHubError, GitHubNotAllowed, GitHubPolicy
from .github_tools import GitHubTools
from .gitlocal import GitError, LocalGit
from .loop import AgentLoop, RunResult, Step
from .safety import redact, scrubbed_env, setup_logging
from .tools import ToolError, Workspace

__all__ = [
    "AgentLoop",
    "ChatResult",
    "GitError",
    "GitHubClient",
    "GitHubError",
    "GitHubNotAllowed",
    "GitHubPolicy",
    "GitHubTools",
    "LocalGit",
    "MissingAPIKey",
    "OpenRouterClient",
    "OpenRouterError",
    "RunResult",
    "Step",
    "ToolError",
    "Workspace",
    "redact",
    "scrubbed_env",
    "setup_logging",
]

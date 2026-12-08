"""Multi-agent orchestration platform built on the FreeAgent mini engine."""

from .executor import ExecutionOutcome, TaskExecutionEngine
from .memory import ProjectMemory
from .messaging import MessageBus
from .orchestrator import Orchestrator, default_client_factory, make_llm_critic
from .planner import LlmPlanner, Planner, TemplatePlanner
from .quota import DailyQuota
from .recovery import RecoveryAction, RecoveryPolicy
from .registry import AgentRegistry
from .resources import Limits, ResourceManager
from .roles import BUILTIN_ROLES, AgentSpec, builtin_registry
from .router import ROUTABLE_PROVIDERS, ModelCatalog, ModelInfo, ModelRouter
from .runtime import AgentRuntime
from .state import StateStore
from .task import (
    AgentNotFound,
    Message,
    MessageKind,
    PlanError,
    PlatformError,
    ResourceExhausted,
    RunReport,
    Task,
    TaskFailed,
    TaskResult,
    TaskStatus,
)
from .verification import (
    Check,
    checks_from_acceptance,
    CheckResult,
    CommandCheck,
    FileCountCheck,
    FileExistsCheck,
    VerificationEngine,
    VerificationReport,
)
from .workspace import ProjectWorkspace

__all__ = [
    "AgentNotFound",
    "AgentRegistry",
    "AgentRuntime",
    "AgentSpec",
    "BUILTIN_ROLES",
    "Check",
    "CheckResult",
    "CommandCheck",
    "DailyQuota",
    "ExecutionOutcome",
    "FileCountCheck",
    "FileExistsCheck",
    "Limits",
    "LlmPlanner",
    "Message",
    "MessageBus",
    "MessageKind",
    "ModelCatalog",
    "ModelInfo",
    "ModelRouter",
    "ROUTABLE_PROVIDERS",
    "Orchestrator",
    "PlanError",
    "Planner",
    "PlatformError",
    "ProjectMemory",
    "ProjectWorkspace",
    "RecoveryAction",
    "RecoveryPolicy",
    "ResourceExhausted",
    "ResourceManager",
    "RunReport",
    "StateStore",
    "Task",
    "TaskExecutionEngine",
    "TaskFailed",
    "TaskResult",
    "TaskStatus",
    "TemplatePlanner",
    "VerificationEngine",
    "VerificationReport",
    "builtin_registry",
    "checks_from_acceptance",
    "default_client_factory",
    "make_llm_critic",
]

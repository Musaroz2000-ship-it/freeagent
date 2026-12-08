"""Free-only AI plumbing.

Stage 1: the request journal. Stage 2: a common chat-client interface with one
adapter per free provider, so the platform can talk to OpenRouter, Gemini,
Groq, Cerebras, Mistral and local Ollama through the same contract.
"""

from .client import (
    SWITCHABLE_ERROR_KINDS,
    CerebrasClient,
    ChatClient,
    ChatResult,
    GeminiClient,
    GroqClient,
    MistralClient,
    OllamaClient,
    OpenAICompatClient,
    ProviderError,
    ProviderHTTPError,
    is_switchable_error,
)
from .catalog import (
    CACHE_TTL,
    CatalogEntry,
    ProviderState,
    UnifiedCatalog,
    fetch_ollama,
    fetch_openrouter,
    static_entries,
)
from .health import ProviderHealth, ProviderLimits, attach_health, limits_for
from .journal import AIJournal, attach_journal, provider_for
from .selection import TASK_KINDS, classify_task, rank_models
from .providers import (
    PROVIDERS,
    ProviderSpec,
    available_providers,
    build_client,
    clear_availability_cache,
    credentials,
    provider_id_for,
    provider_ready,
    remote_model_id,
    spec_for,
)

__all__ = [
    "AIJournal",
    "CACHE_TTL",
    "CatalogEntry",
    "CerebrasClient",
    "ChatClient",
    "ChatResult",
    "GeminiClient",
    "GroqClient",
    "MistralClient",
    "OllamaClient",
    "OpenAICompatClient",
    "PROVIDERS",
    "SWITCHABLE_ERROR_KINDS",
    "ProviderError",
    "ProviderHTTPError",
    "ProviderHealth",
    "ProviderLimits",
    "ProviderSpec",
    "TASK_KINDS",
    "ProviderState",
    "UnifiedCatalog",
    "attach_health",
    "attach_journal",
    "available_providers",
    "build_client",
    "classify_task",
    "clear_availability_cache",
    "credentials",
    "fetch_ollama",
    "fetch_openrouter",
    "provider_for",
    "provider_id_for",
    "provider_ready",
    "rank_models",
    "remote_model_id",
    "spec_for",
    "is_switchable_error",
    "limits_for",
    "static_entries",
]

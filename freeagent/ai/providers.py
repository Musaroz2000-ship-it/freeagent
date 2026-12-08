"""Provider registry: endpoints, key env vars and adapter selection.

One place that answers "which provider owns this model id, where does it live
and which environment variable holds its free key". Model ids still pass the
free allowlist guard in :mod:`freeagent.models` before anything is built.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any

from .. import models as _models
from ..models import FreeModelError, assert_free_model


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    base_url: str
    key_env: str
    model_prefix: str = ""
    local: bool = False
    paid: bool = False
    headers: tuple[tuple[str, str], ...] = ()


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        "openai",
        "OpenAI (ChatGPT API)",
        "https://api.openai.com/v1",
        "OPENAI_API_KEY",
        model_prefix="openai/",
        paid=True,
    ),
    ProviderSpec(
        "openrouter",
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        "OPENROUTER_API_KEY",
        model_prefix="openrouter/",
        headers=(("X-Title", "freeagent"),),
    ),
    ProviderSpec(
        "google",
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "GEMINI_API_KEY",
        model_prefix="gemini/",
    ),
    ProviderSpec(
        "groq",
        "Groq",
        "https://api.groq.com/openai/v1",
        "GROQ_API_KEY",
        model_prefix="groq/",
    ),
    ProviderSpec(
        "cerebras",
        "Cerebras",
        "https://api.cerebras.ai/v1",
        "CEREBRAS_API_KEY",
        model_prefix="cerebras/",
    ),
    ProviderSpec(
        "mistral",
        "Mistral",
        "https://api.mistral.ai/v1",
        "MISTRAL_API_KEY",
        model_prefix="mistral/",
    ),
    ProviderSpec(
        "ollama",
        "Ollama",
        "http://localhost:11434/v1",
        "OLLAMA_API_KEY",
        model_prefix="ollama/",
        local=True,
    ),
)

_BY_ID = {spec.id: spec for spec in PROVIDERS}

# Mirrors the LiteLLM-style prefixes used by FREE_MODELS.
_PREFIXES: tuple[tuple[str, str], ...] = (
    ("openai/", "openai"),
    ("openrouter/", "openrouter"),
    ("gemini/", "google"),
    ("groq/", "groq"),
    ("cerebras/", "cerebras"),
    ("mistral/", "mistral"),
    ("ollama/", "ollama"),
)


READY_TTL = 30.0
_ready_cache: tuple[float, frozenset[str]] | None = None


def provider_ready(provider: str, *, timeout: float = 0.6) -> bool:
    """True when the provider can be called right now: key present or daemon up.

    A paid provider additionally needs the explicit primary opt-in, so an
    ``OPENAI_API_KEY`` in the environment never starts spending on its own.
    """
    spec = _BY_ID.get(provider)
    if spec is None:
        return False
    if spec.local:
        return _models._ollama_up(timeout=timeout)
    if spec.paid and not _models.primary_enabled():
        return False
    return bool(os.getenv(spec.key_env, ""))


def provider_is_paid(provider: str) -> bool:
    spec = _BY_ID.get(provider)
    return bool(spec and spec.paid)


def available_providers(*, refresh: bool = False, timeout: float = 0.6) -> set[str]:
    """Providers that are configured right now, cached briefly to avoid probing."""
    global _ready_cache
    now = time.monotonic()
    if not refresh and _ready_cache is not None and now - _ready_cache[0] < READY_TTL:
        return set(_ready_cache[1])
    ready = frozenset(spec.id for spec in PROVIDERS if provider_ready(spec.id, timeout=timeout))
    _ready_cache = (now, ready)
    return set(ready)


def clear_availability_cache() -> None:
    global _ready_cache
    _ready_cache = None


def provider_id_for(model_id: str) -> str:
    """Provider that owns ``model_id``. Paid and unknown ids are refused."""
    assert_free_model(model_id)
    for prefix, provider in _PREFIXES:
        if model_id.startswith(prefix):
            return provider
    if model_id.endswith(":free"):
        return "openrouter"
    raise FreeModelError(f"Cannot infer a provider from model id {model_id!r}.")


def spec_for(model_id: str) -> ProviderSpec:
    return _BY_ID[provider_id_for(model_id)]


def remote_model_id(model_id: str) -> str:
    """The id the provider itself expects for ``model_id``.

    ``openrouter/free`` is a real OpenRouter model id, not a provider prefix, so
    it is never stripped.
    """
    spec = spec_for(model_id)
    prefix = spec.model_prefix
    if not prefix or not model_id.startswith(prefix):
        return model_id
    rest = model_id[len(prefix) :]
    if spec.id == "openrouter" and "/" not in rest:
        return model_id
    return rest or model_id


def credentials(model_id: str, *, api_key: str | None = None) -> tuple[str, str]:
    """Return ``(api_key, base_url)`` for a free model id.

    An empty key is returned when the environment has none: the client then
    reports a missing key on the first call, exactly like OpenRouterClient did.
    """
    spec = spec_for(model_id)
    if api_key is not None:
        key = api_key
    elif spec.local:
        key = os.getenv("OLLAMA_API_KEY", "ollama")
    else:
        key = os.getenv(spec.key_env, "")
    return key, _base_url(spec)


def _base_url(spec: ProviderSpec) -> str:
    if not spec.local:
        return spec.base_url
    host = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    return host if host.endswith("/v1") else f"{host}/v1"


def build_client(model_id: str, *, api_key: str | None = None, **kwargs: Any) -> Any:
    """Build the adapter that owns ``model_id``.

    Imports live inside the function so the provider registry stays free of
    client imports (and of the mini package).
    """
    from ..mini.client import OpenRouterClient
    from .client import (
        CerebrasClient,
        GeminiClient,
        GroqClient,
        MistralClient,
        OllamaClient,
        OpenAIClient,
    )

    clients = {
        "openai": OpenAIClient,
        "openrouter": OpenRouterClient,
        "google": GeminiClient,
        "groq": GroqClient,
        "cerebras": CerebrasClient,
        "mistral": MistralClient,
        "ollama": OllamaClient,
    }
    spec = spec_for(model_id)
    key, base_url = credentials(model_id, api_key=api_key)
    return clients[spec.id](model_id, api_key=key, base_url=base_url, **kwargs)

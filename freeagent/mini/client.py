"""Minimal OpenRouter chat client (stdlib only).

OpenRouter is now one adapter among several: this module keeps the historical
names and behaviour (``OpenRouterClient``, ``OpenRouterError``,
``OpenRouterHTTPError``, ``MissingAPIKey``, ``OPENROUTER_URL``) on top of the
shared implementation in :mod:`freeagent.ai.client`.
"""

from __future__ import annotations

import os

from ..ai.client import (
    FREE_QUOTA_MARKERS,
    MAX_RETRY_AFTER,
    RETRY_STATUSES,
    ChatClient,
    ChatResult,
    MissingKeyError,
    OpenAICompatClient,
    ProviderError,
    ProviderHTTPError,
    classify_error,
    friendly_http_error,
)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"


class OpenRouterError(ProviderError):
    """Any failure while talking to OpenRouter."""


class MissingAPIKey(OpenRouterError):
    """Raised when no OPENROUTER_API_KEY is available."""


class OpenRouterHTTPError(ProviderHTTPError, OpenRouterError):
    def __init__(
        self,
        status: int,
        body: str,
        headers: dict[str, str] | None = None,
        *,
        provider_label: str = "OpenRouter",
    ):
        super().__init__(status, body, headers, provider_label=provider_label)


class OpenRouterClient(OpenAICompatClient):
    """OpenRouter adapter, kept source-compatible with the original client."""

    provider = "openrouter"
    provider_label = "OpenRouter"
    key_env = "OPENROUTER_API_KEY"
    default_base_url = "https://openrouter.ai/api/v1"
    model_prefix = "openrouter/"
    extra_headers = (("X-Title", "freeagent"),)
    error_cls = OpenRouterError
    http_error_cls = OpenRouterHTTPError
    missing_key_cls = MissingAPIKey
    missing_key_hint = "Create a free key at https://openrouter.ai/keys and export it (no card required)."

    def __init__(self, model: str | None = None, api_key: str | None = None, **kwargs):
        super().__init__(model or os.getenv("FREEAGENT_MODEL") or DEFAULT_MODEL, api_key, **kwargs)

    @property
    def endpoint_url(self) -> str:
        return OPENROUTER_URL


__all__ = [
    "ChatClient",
    "ChatResult",
    "DEFAULT_MODEL",
    "FREE_QUOTA_MARKERS",
    "MAX_RETRY_AFTER",
    "MissingAPIKey",
    "MissingKeyError",
    "OPENROUTER_URL",
    "OpenRouterClient",
    "OpenRouterError",
    "OpenRouterHTTPError",
    "ProviderError",
    "ProviderHTTPError",
    "RETRY_STATUSES",
    "classify_error",
    "friendly_http_error",
]

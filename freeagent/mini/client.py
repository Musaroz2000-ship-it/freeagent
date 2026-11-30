"""Minimal OpenRouter chat-completions client (stdlib only).

The client refuses any model id that the project's free-model guard does not
accept, so a paid model can never be reached by accident.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from ..models import assert_free_model
from .safety import redact

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
RETRY_STATUSES = {408, 409, 425, 429, 500, 502, 503, 504, 529}
MAX_RETRY_AFTER = 30.0


class OpenRouterError(RuntimeError):
    """Any failure while talking to OpenRouter."""


class MissingAPIKey(OpenRouterError):
    """Raised when no OPENROUTER_API_KEY is available."""


FREE_QUOTA_MARKERS = ("free-models-per-day", "free model", "free-models")


def friendly_http_error(status: int, body: str) -> str:
    """Turn provider errors into an actionable, non-alarming message."""
    text = redact(body)
    lowered = text.lower()
    if status == 429 and any(marker in lowered for marker in FREE_QUOTA_MARKERS):
        return (
            f"HTTP 429: the free-model daily limit of this OpenRouter account is used up "
            f"(50 requests/day). No paid model was called and nothing was charged. "
            f"The limit resets at 00:00 UTC; afterwards resume this project and it will "
            f"continue with the same free models. Other free models share the same daily "
            f"quota, so switching models will not help today. Detail: {text[:300]}"
        )
    return f"HTTP {status}: {text[:600]}"


class OpenRouterHTTPError(OpenRouterError):
    def __init__(self, status: int, body: str, headers: dict[str, str] | None = None):
        super().__init__(friendly_http_error(status, body))
        self.status = status
        self.body = body
        self.headers = headers or {}


@dataclass
class ChatResult:
    message: dict[str, Any]
    cost_usd: float
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str | None


class OpenRouterClient:
    """Thin wrapper over POST /chat/completions with retries and cost accounting."""

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 180.0,
        max_retries: int = 2,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.model = model or os.getenv("FREEAGENT_MODEL") or DEFAULT_MODEL
        assert_free_model(self.model)
        self._api_key = os.getenv("OPENROUTER_API_KEY", "") if api_key is None else api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._transport = transport or self._http_transport
        self._sleep = sleep

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> ChatResult:
        if not self._api_key:
            raise MissingAPIKey(
                "OPENROUTER_API_KEY is not set. Create a free key at "
                "https://openrouter.ai/keys and export it (no card required)."
            )
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            payload["tools"] = tools
        return self._parse(self._post(payload))

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return self._transport(payload)
            except OpenRouterHTTPError as exc:
                last_error = exc
                if exc.status not in RETRY_STATUSES or attempt == self.max_retries:
                    raise
                self._sleep(self._retry_delay(exc, attempt))
            except OpenRouterError as exc:
                last_error = exc
                if attempt == self.max_retries:
                    raise
                self._sleep(min(2**attempt, MAX_RETRY_AFTER))
        raise OpenRouterError(str(last_error))

    @staticmethod
    def _retry_delay(exc: OpenRouterHTTPError, attempt: int) -> float:
        retry_after = exc.headers.get("Retry-After") or exc.headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(2**attempt, MAX_RETRY_AFTER)

    def _http_transport(self, payload: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            OPENROUTER_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "X-Title": "freeagent",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise OpenRouterHTTPError(exc.code, body, dict(exc.headers or {})) from None
        except urllib.error.URLError as exc:
            raise OpenRouterError(f"network error: {exc.reason}") from None
        except json.JSONDecodeError as exc:
            raise OpenRouterError(f"invalid JSON from OpenRouter: {exc}") from None

    @staticmethod
    def _parse(data: dict[str, Any]) -> ChatResult:
        choices = data.get("choices") or []
        if not choices:
            raise OpenRouterError(f"response has no choices: {redact(json.dumps(data))[:400]}")
        choice = choices[0]
        usage = data.get("usage") or {}
        return ChatResult(
            message=choice.get("message") or {},
            cost_usd=float(usage.get("cost") or 0.0),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=choice.get("finish_reason"),
        )

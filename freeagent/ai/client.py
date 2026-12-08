"""Provider-agnostic chat clients for free models.

Every adapter speaks the same OpenAI-compatible ``/chat/completions`` protocol
and shares one transport, one retry loop and one attempt-observer hook. A model
id is validated against the free allowlist *and* against the owning provider
before any request is built, so a paid model (or a model of another provider)
can never be sent by accident.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable

from ..models import FreeModelError, assert_free_model
from .providers import provider_id_for, remote_model_id

def redact_text(text: object) -> str:
    """Redact secrets without importing the mini package at module import time."""
    from ..mini.safety import redact

    return redact(text)


RETRY_STATUSES = {408, 409, 425, 429, 500, 502, 503, 504, 529}
MAX_RETRY_AFTER = 30.0
FREE_QUOTA_MARKERS = ("free-models-per-day", "free model", "free-models")


class ProviderError(RuntimeError):
    """Any failure while talking to a model provider."""


class MissingKeyError(ProviderError):
    """Raised when the selected provider has no API key configured."""


def classify_error(status: int | None, text: str = "") -> str:
    """Coarse error class, used by the journal and by future routing decisions."""
    lowered = (text or "").lower()
    if status == 429:
        return "quota_exhausted" if any(marker in lowered for marker in FREE_QUOTA_MARKERS) else "rate_limited"
    if status in (401, 403):
        return "auth_error"
    if status == 404:
        return "model_not_found"
    if status is None:
        return "network_error"
    if status >= 500:
        return "upstream_error"
    return "http_error"


# Failover triggers: the provider is unusable, not the request.
SWITCHABLE_ERROR_KINDS = frozenset(
    {"auth_error", "quota_exhausted", "rate_limited", "upstream_error", "network_error", "model_not_found"}
)


def is_switchable_error(exc: BaseException) -> bool:
    """Whether another provider could plausibly answer the same request."""
    if isinstance(exc, MissingKeyError):
        return True
    if isinstance(exc, ProviderHTTPError):
        return classify_error(exc.status, exc.body) in SWITCHABLE_ERROR_KINDS
    if isinstance(exc, ProviderError):
        return True
    return False


def friendly_http_error(status: int, body: str, *, provider_label: str = "OpenRouter") -> str:
    """Turn provider errors into an actionable, non-alarming message."""
    text = redact_text(body)
    lowered = text.lower()
    if status == 429 and any(marker in lowered for marker in FREE_QUOTA_MARKERS):
        quota = " (50 requests/day)" if provider_label == "OpenRouter" else ""
        return (
            f"HTTP 429: the free-model daily limit of this {provider_label} account is used up"
            f"{quota}. No paid model was called and nothing was charged. The limit resets at "
            f"00:00 UTC; afterwards resume this project and it will continue with the same free "
            f"models. Other free models share the same daily quota, so switching models will not "
            f"help today. Detail: {text[:300]}"
        )
    return f"HTTP {status}: {text[:600]}"


class ProviderHTTPError(ProviderError):
    def __init__(
        self,
        status: int,
        body: str,
        headers: dict[str, str] | None = None,
        *,
        provider_label: str = "provider",
    ):
        super().__init__(friendly_http_error(status, body, provider_label=provider_label))
        self.status = status
        self.body = body
        self.headers = headers or {}
        self.provider_label = provider_label


@dataclass
class ChatResult:
    message: dict[str, Any]
    cost_usd: float
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str | None
    # Model the provider reports for this answer; None when it does not say.
    model: str | None = None


class ChatClient(ABC):
    """Common contract every free provider adapter implements."""

    provider: str = "unknown"
    model: str = ""
    base_url: str = ""

    @abstractmethod
    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> ChatResult: ...

    @abstractmethod
    def add_observer(self, observer: Callable[[dict[str, Any]], None]) -> None: ...

    @property
    @abstractmethod
    def has_key(self) -> bool: ...


class OpenAICompatClient(ChatClient):
    """OpenAI-compatible transport with retries, observers and cost accounting."""

    provider = "openai"
    provider_label = "OpenAI-compatible"
    key_env = ""
    default_base_url = ""
    model_prefix = ""
    local = False
    extra_headers: tuple[tuple[str, str], ...] = ()
    error_cls: type[ProviderError] = ProviderError
    http_error_cls: type[ProviderHTTPError] = ProviderHTTPError
    missing_key_cls: type[ProviderError] = MissingKeyError
    missing_key_hint = ""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 180.0,
        max_retries: int = 2,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        transport: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        assert_free_model(model)
        self.model = model
        self.remote_model = self._remote_model(model)
        self.base_url = (base_url or self._default_base_url()).rstrip("/")
        self._api_key = self._resolve_key(api_key)
        self.timeout = timeout
        self.max_retries = max_retries
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._transport = transport or self._http_transport
        self._sleep = sleep
        self._clock = clock
        self._observers: list[Callable[[dict[str, Any]], None]] = []

    # -- identity ---------------------------------------------------------

    def _default_base_url(self) -> str:
        return self.default_base_url

    def _remote_model(self, model_id: str) -> str:
        owner = provider_id_for(model_id)
        if owner != self.provider:
            raise FreeModelError(
                f"{model_id!r} belongs to the {owner} provider, not {self.provider}. "
                "Use freeagent.ai.build_client() to pick the right adapter."
            )
        remote = remote_model_id(model_id)
        if not remote:
            raise FreeModelError(f"Cannot derive a provider model id from {model_id!r}.")
        return remote

    def _resolve_key(self, api_key: str | None) -> str:
        if api_key is not None:
            return api_key
        if self.local:
            return os.getenv("OLLAMA_API_KEY", "ollama")
        return os.getenv(self.key_env, "")

    @property
    def endpoint_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    @property
    def has_key(self) -> bool:
        return bool(self._api_key)

    # -- observers --------------------------------------------------------

    def add_observer(self, observer: Callable[[dict[str, Any]], None]) -> None:
        """Watch every HTTP attempt. Observers cannot change or break the call."""
        self._observers.append(observer)

    def _notify(self, event: dict[str, Any]) -> None:
        for observer in self._observers:
            try:
                observer(event)
            except Exception:
                continue

    # -- request ----------------------------------------------------------

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> ChatResult:
        assert_free_model(self.model)
        if not self._api_key:
            raise self.missing_key_cls(self._missing_key_message())
        payload: dict[str, Any] = {
            "model": self.remote_model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if tools:
            payload["tools"] = tools
        return self._parse(self._post(payload))

    def _missing_key_message(self) -> str:
        hint = self.missing_key_hint or (
            f"Create a free key for {self.provider_label} and export it (no card required)."
        )
        return f"{self.key_env} is not set. {hint}"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        headers.update(dict(self.extra_headers))
        return headers

    def _build_request(self, payload: dict[str, Any]) -> urllib.request.Request:
        return urllib.request.Request(
            self.endpoint_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )

    def _http_transport(self, payload: dict[str, Any]) -> dict[str, Any]:
        request = self._build_request(payload)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise self.http_error_cls(
                exc.code, body, dict(exc.headers or {}), provider_label=self.provider_label
            ) from None
        except urllib.error.URLError as exc:
            raise self.error_cls(f"network error: {exc.reason}") from None
        except json.JSONDecodeError as exc:
            raise self.error_cls(f"invalid JSON from {self.provider_label}: {exc}") from None

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            started = self._clock()
            try:
                data = self._transport(payload)
            except ProviderHTTPError as exc:
                self._notify(self._attempt_event(attempt + 1, started, status=exc.status, error=exc))
                last_error = exc
                if exc.status == 429 and classify_error(exc.status, exc.body) == "quota_exhausted":
                    # The daily free quota is gone; another attempt cannot succeed.
                    raise
                if exc.status not in RETRY_STATUSES or attempt == self.max_retries:
                    raise
                self._sleep(self._retry_delay(exc, attempt))
            except ProviderError as exc:
                self._notify(self._attempt_event(attempt + 1, started, error=exc))
                last_error = exc
                if attempt == self.max_retries:
                    raise
                self._sleep(min(2**attempt, MAX_RETRY_AFTER))
            else:
                self._notify(self._attempt_event(attempt + 1, started, data=data))
                return data
        raise self.error_cls(str(last_error))

    def _attempt_event(
        self,
        attempt: int,
        started: float,
        *,
        data: dict[str, Any] | None = None,
        status: int | None = None,
        error: Exception | None = None,
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "attempt": attempt,
            "provider": self.provider,
            "model": self.model,
            "ok": error is None,
            "http_status": 200 if data is not None else status,
            "response_model": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": round(max(0.0, self._clock() - started) * 1000.0, 3),
            "error_kind": None,
            "error_detail": None,
        }
        if data is not None:
            try:
                choices = data.get("choices") or []
                usage = data.get("usage") or {}
                event["response_model"] = data.get("model")
                event["prompt_tokens"] = int(usage.get("prompt_tokens") or 0)
                event["completion_tokens"] = int(usage.get("completion_tokens") or 0)
                event["cost_usd"] = float(usage.get("cost") or 0.0)
            except (AttributeError, TypeError, ValueError):
                event["ok"] = False
                event["error_kind"] = "parse_error"
                event["error_detail"] = "unreadable response body"
                return event
            if not choices:
                event["ok"] = False
                event["error_kind"] = "parse_error"
                event["error_detail"] = "response has no choices"
        else:
            event["error_kind"] = classify_error(status, str(error))
            event["error_detail"] = str(error)
        return event

    @staticmethod
    def _retry_delay(exc: ProviderHTTPError, attempt: int) -> float:
        retry_after = exc.headers.get("Retry-After") or exc.headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(2**attempt, MAX_RETRY_AFTER)

    def _parse(self, data: dict[str, Any]) -> ChatResult:
        choices = data.get("choices") or []
        if not choices:
            raise self.error_cls(f"response has no choices: {redact_text(json.dumps(data))[:400]}")
        choice = choices[0]
        usage = data.get("usage") or {}
        return ChatResult(
            message=choice.get("message") or {},
            cost_usd=float(usage.get("cost") or 0.0),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            finish_reason=choice.get("finish_reason"),
            model=data.get("model"),
        )


class GeminiClient(OpenAICompatClient):
    provider = "google"
    provider_label = "Google Gemini"
    key_env = "GEMINI_API_KEY"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
    model_prefix = "gemini/"


class GroqClient(OpenAICompatClient):
    provider = "groq"
    provider_label = "Groq"
    key_env = "GROQ_API_KEY"
    default_base_url = "https://api.groq.com/openai/v1"
    model_prefix = "groq/"


class CerebrasClient(OpenAICompatClient):
    provider = "cerebras"
    provider_label = "Cerebras"
    key_env = "CEREBRAS_API_KEY"
    default_base_url = "https://api.cerebras.ai/v1"
    model_prefix = "cerebras/"


class MistralClient(OpenAICompatClient):
    provider = "mistral"
    provider_label = "Mistral"
    key_env = "MISTRAL_API_KEY"
    default_base_url = "https://api.mistral.ai/v1"
    model_prefix = "mistral/"


class OpenAIClient(OpenAICompatClient):
    """Official OpenAI API (the user's ChatGPT account).

    A ChatGPT subscription does not include API access: this adapter is only
    built for ids in ``models.PRIMARY_MODELS`` and only after the explicit
    ``FREEAGENT_ALLOW_PAID_PRIMARY=1`` opt-in, because every call is billed.
    """

    provider = "openai"
    provider_label = "OpenAI"
    key_env = "OPENAI_API_KEY"
    default_base_url = "https://api.openai.com/v1"
    model_prefix = "openai/"
    missing_key_hint = (
        "Create a key at https://platform.openai.com/api-keys. This is the "
        "official billed API; a ChatGPT subscription does not include it."
    )


class OllamaClient(OpenAICompatClient):
    provider = "ollama"
    provider_label = "Ollama"
    key_env = "OLLAMA_API_KEY"
    default_base_url = "http://localhost:11434/v1"
    model_prefix = "ollama/"
    local = True

    def _default_base_url(self) -> str:
        host = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        return host if host.endswith("/v1") else f"{host}/v1"

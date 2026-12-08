"""Provider adapters: one contract, correct request, free-only, no secrets."""

from __future__ import annotations

import pytest

from freeagent.ai import (
    CerebrasClient,
    ChatClient,
    ChatResult,
    GeminiClient,
    GroqClient,
    MistralClient,
    OllamaClient,
    PROVIDERS,
    ProviderError,
    ProviderHTTPError,
    build_client,
    provider_id_for,
    spec_for,
)
from freeagent.mini.client import (
    OPENROUTER_URL,
    MissingAPIKey,
    OpenRouterClient,
    OpenRouterError,
    OpenRouterHTTPError,
)
from freeagent.models import FREE_MODELS, FreeModelError

KEY_ENVS = (
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY",
    "OLLAMA_API_KEY",
    "FREEAGENT_MODEL",
)


@pytest.fixture(autouse=True)
def clean_provider_env(monkeypatch):
    for name in KEY_ENVS:
        monkeypatch.delenv(name, raising=False)


def ok_response(text: str = "hi", *, cost: float = 0.0) -> dict:
    return {
        "model": "reported/model:free",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"cost": cost, "prompt_tokens": 7, "completion_tokens": 3},
    }


# provider, model id, model sent to the provider, key env, endpoint
CASES = [
    (
        "openrouter",
        "openrouter/openrouter/free",
        "openrouter/free",
        "OPENROUTER_API_KEY",
        "https://openrouter.ai/api/v1/chat/completions",
    ),
    (
        "openrouter",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "OPENROUTER_API_KEY",
        "https://openrouter.ai/api/v1/chat/completions",
    ),
    (
        "google",
        "gemini/gemini-2.5-flash",
        "gemini-2.5-flash",
        "GEMINI_API_KEY",
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    ),
    (
        "groq",
        "groq/llama-3.3-70b-versatile",
        "llama-3.3-70b-versatile",
        "GROQ_API_KEY",
        "https://api.groq.com/openai/v1/chat/completions",
    ),
    (
        "cerebras",
        "cerebras/llama-3.3-70b",
        "llama-3.3-70b",
        "CEREBRAS_API_KEY",
        "https://api.cerebras.ai/v1/chat/completions",
    ),
    (
        "mistral",
        "mistral/mistral-small-latest",
        "mistral-small-latest",
        "MISTRAL_API_KEY",
        "https://api.mistral.ai/v1/chat/completions",
    ),
    (
        "ollama",
        "ollama/llama3.2",
        "llama3.2",
        "OLLAMA_API_KEY",
        "http://localhost:11434/v1/chat/completions",
    ),
]


@pytest.mark.parametrize("provider,model,remote,key_env,endpoint", CASES)
def test_adapter_builds_the_right_request(provider, model, remote, key_env, endpoint, monkeypatch):
    monkeypatch.setenv(key_env, "test-key-value")
    client = build_client(model, transport=lambda payload: ok_response())

    assert isinstance(client, ChatClient)
    assert client.provider == provider
    assert client.endpoint_url == endpoint
    assert client.has_key is True

    request = client._build_request({"model": client.remote_model, "messages": []})
    assert request.full_url == endpoint
    assert request.get_header("Authorization") == "Bearer test-key-value"
    assert request.get_header("Content-type") == "application/json"
    assert client.remote_model == remote


@pytest.mark.parametrize("provider,model,remote,key_env,endpoint", CASES)
def test_adapter_sends_remote_model_and_tools(provider, model, remote, key_env, endpoint):
    captured: dict = {}

    def transport(payload):
        captured.update(payload)
        return ok_response()

    client = build_client(model, api_key="test-key-value", transport=transport)
    result = client.chat(
        [{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "f"}}],
    )
    assert isinstance(result, ChatResult)
    assert captured["model"] == remote
    assert captured["messages"][0]["content"] == "hi"
    assert captured["tools"][0]["function"]["name"] == "f"
    assert captured["temperature"] == 0.2
    assert captured["max_tokens"] == 2048
    assert result.prompt_tokens == 7 and result.completion_tokens == 3


def test_openrouter_keeps_its_own_headers_and_payload():
    client = OpenRouterClient(model="some/model:free", api_key="k" * 10)
    request = client._build_request({"model": client.remote_model})
    assert request.full_url == OPENROUTER_URL
    assert request.get_header("X-title") == "freeagent"
    assert client.remote_model == "some/model:free"


def test_build_client_picks_the_matching_adapter():
    expected = {
        "openrouter/openrouter/free": OpenRouterClient,
        "gemini/gemini-2.5-flash": GeminiClient,
        "groq/llama-3.3-70b-versatile": GroqClient,
        "cerebras/llama-3.3-70b": CerebrasClient,
        "mistral/mistral-small-latest": MistralClient,
        "ollama/llama3.2": OllamaClient,
    }
    for model, cls in expected.items():
        assert isinstance(build_client(model, api_key="test-key-value"), cls)


def test_every_free_model_has_a_provider_spec():
    for entry in FREE_MODELS:
        spec = spec_for(entry.id)
        assert spec.id == provider_id_for(entry.id)
        if not entry.local:
            assert spec.key_env == entry.env


def test_provider_ids_are_unique_and_have_no_duplicate_prefixes():
    ids = [spec.id for spec in PROVIDERS]
    assert len(ids) == len(set(ids))
    prefixes = [spec.model_prefix for spec in PROVIDERS if spec.model_prefix]
    assert len(prefixes) == len(set(prefixes))


# --- free-only guards ------------------------------------------------------

@pytest.mark.parametrize(
    "adapter,model",
    [
        (OpenRouterClient, "openai/gpt-4o"),
        (GroqClient, "openai/gpt-4o"),
        (GeminiClient, "gemini/gemini-2.5-pro"),
        (CerebrasClient, "meta-llama/llama-3.1-405b"),
        (MistralClient, "mistral/mistral-large-latest"),
        (OllamaClient, "openai/gpt-4o"),
    ],
)
def test_adapters_refuse_paid_models(adapter, model):
    with pytest.raises(FreeModelError):
        adapter(model, api_key="test-key-value")


def test_build_client_refuses_paid_and_unknown_ids():
    for model in ("gpt-4", "openai/gpt-4o", "anthropic/claude-3-opus"):
        with pytest.raises(FreeModelError):
            build_client(model, api_key="test-key-value")


def test_adapter_refuses_a_free_model_of_another_provider():
    with pytest.raises(FreeModelError) as excinfo:
        GroqClient("gemini/gemini-2.5-flash", api_key="test-key-value")
    assert "google" in str(excinfo.value)
    with pytest.raises(FreeModelError):
        GeminiClient("groq/llama-3.3-70b-versatile", api_key="test-key-value")


# --- errors and retries ----------------------------------------------------

def test_adapter_retries_then_succeeds_and_reports_each_attempt():
    calls: list[dict] = []
    events: list[dict] = []

    def transport(payload):
        calls.append(payload)
        if len(calls) == 1:
            raise ProviderHTTPError(429, "slow down", provider_label="Groq")
        return ok_response()

    client = GroqClient(
        "groq/llama-3.3-70b-versatile",
        api_key="test-key-value",
        transport=transport,
        sleep=lambda _s: None,
    )
    client.add_observer(events.append)
    assert client.chat([{"role": "user", "content": "hi"}]).message["content"] == "hi"
    assert len(calls) == 2
    assert [event["attempt"] for event in events] == [1, 2]
    assert [event["http_status"] for event in events] == [429, 200]
    assert {event["provider"] for event in events} == {"groq"}


def test_adapter_retries_are_bounded_and_surface_a_provider_error():
    calls: list[dict] = []

    def transport(payload):
        calls.append(payload)
        raise ProviderHTTPError(503, "upstream down", provider_label="Cerebras")

    client = CerebrasClient(
        "cerebras/llama-3.3-70b",
        api_key="test-key-value",
        transport=transport,
        sleep=lambda _s: None,
        max_retries=1,
    )
    with pytest.raises(ProviderHTTPError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert excinfo.value.status == 503
    assert len(calls) == 2


def test_openrouter_still_raises_its_own_error_types():
    def transport(payload):
        raise OpenRouterHTTPError(500, "upstream failed")

    client = OpenRouterClient(
        "some/model:free", api_key="k" * 10, transport=transport, sleep=lambda _s: None, max_retries=0
    )
    with pytest.raises(OpenRouterHTTPError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert isinstance(excinfo.value, OpenRouterError)


def test_adapter_errors_never_leak_the_key(monkeypatch):
    secret = "gsk-supersecretvalue123456"
    monkeypatch.setenv("GROQ_API_KEY", secret)

    def transport(payload):
        raise ProviderHTTPError(500, f"upstream failed for key {secret}", provider_label="Groq")

    client = GroqClient(
        "groq/llama-3.3-70b-versatile", transport=transport, sleep=lambda _s: None, max_retries=0
    )
    with pytest.raises(ProviderError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert secret not in str(excinfo.value)
    assert "***redacted***" in str(excinfo.value)


def test_quota_message_names_the_provider():
    groq = ProviderHTTPError(429, "free-models-per-day", provider_label="Groq")
    assert "Groq account" in str(groq)
    assert "(50 requests/day)" not in str(groq)

    openrouter = ProviderHTTPError(429, "free-models-per-day", provider_label="OpenRouter")
    assert "(50 requests/day)" in str(openrouter)


# --- credentials -----------------------------------------------------------

def test_missing_key_is_reported_with_the_right_env_var():
    client = GroqClient("groq/llama-3.3-70b-versatile", api_key="")
    assert client.has_key is False
    with pytest.raises(ProviderError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert "GROQ_API_KEY" in str(excinfo.value)


def test_openrouter_missing_key_keeps_its_historical_error():
    client = OpenRouterClient("some/model:free", api_key="")
    with pytest.raises(MissingAPIKey):
        client.chat([{"role": "user", "content": "hi"}])


def test_ollama_needs_no_key_and_honours_ollama_host(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11500/")
    client = OllamaClient("ollama/llama3.2", transport=lambda payload: ok_response())
    assert client.has_key is True
    assert client.endpoint_url == "http://127.0.0.1:11500/v1/chat/completions"

    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11500/v1")
    client = OllamaClient("ollama/llama3.2")
    assert client.endpoint_url == "http://127.0.0.1:11500/v1/chat/completions"


def test_build_client_reads_the_provider_env(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key-value")
    client = build_client("mistral/mistral-small-latest")
    assert client.has_key is True
    assert client._build_request({}).get_header("Authorization") == "Bearer test-key-value"

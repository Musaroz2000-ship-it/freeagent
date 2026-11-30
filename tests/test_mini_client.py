import pytest

from freeagent.mini.client import (
    ChatResult,
    MissingAPIKey,
    OpenRouterClient,
    OpenRouterError,
    OpenRouterHTTPError,
)
from freeagent.models import FreeModelError


def ok_response(cost: float = 0.0) -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
        "usage": {"cost": cost, "prompt_tokens": 3, "completion_tokens": 2},
    }


def test_paid_model_is_refused():
    with pytest.raises(FreeModelError):
        OpenRouterClient(model="openai/gpt-4o", api_key="k" * 10)


def test_free_suffix_model_is_accepted():
    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=lambda p: ok_response())
    assert client.model == "some/model:free"


def test_missing_key_raises_before_any_request(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    client = OpenRouterClient(model="some/model:free", api_key="")
    assert client.has_key is False
    with pytest.raises(MissingAPIKey):
        client.chat([{"role": "user", "content": "hi"}])


def test_retries_on_rate_limit_then_succeeds():
    attempts = []

    def transport(payload):
        attempts.append(payload)
        if len(attempts) < 3:
            raise OpenRouterHTTPError(429, "rate limited")
        return ok_response()

    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=transport, sleep=lambda s: None)
    result = client.chat([{"role": "user", "content": "hi"}])
    assert isinstance(result, ChatResult)
    assert len(attempts) == 3


def test_retries_are_bounded():
    def transport(payload):
        raise OpenRouterHTTPError(429, "rate limited")

    client = OpenRouterClient(
        model="some/model:free", api_key="k" * 10, transport=transport, sleep=lambda s: None, max_retries=1
    )
    with pytest.raises(OpenRouterHTTPError):
        client.chat([{"role": "user", "content": "hi"}])


def test_client_errors_never_leak_the_key(monkeypatch):
    secret = "sk-or-v1-verysecretkey123456"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)

    def transport(payload):
        raise OpenRouterHTTPError(500, f"upstream failed for key {secret}")

    client = OpenRouterClient(model="some/model:free", transport=transport, sleep=lambda s: None, max_retries=0)
    with pytest.raises(OpenRouterError) as excinfo:
        client.chat([{"role": "user", "content": "hi"}])
    assert secret not in str(excinfo.value)
    assert "***redacted***" in str(excinfo.value)


def test_payload_carries_model_and_tools():
    captured = {}

    def transport(payload):
        captured.update(payload)
        return ok_response()

    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=transport)
    client.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "f"}}])
    assert captured["model"] == "some/model:free"
    assert captured["tools"][0]["function"]["name"] == "f"


def test_cost_and_usage_are_parsed():
    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=lambda p: ok_response(0.0015))
    result = client.chat([{"role": "user", "content": "hi"}])
    assert result.cost_usd == 0.0015
    assert result.prompt_tokens == 3
    assert result.completion_tokens == 2


def test_empty_choices_is_an_error():
    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=lambda p: {"choices": []})
    with pytest.raises(OpenRouterError):
        client.chat([{"role": "user", "content": "hi"}])


def test_free_quota_errors_are_explained_without_alarming_users():
    from freeagent.mini.client import friendly_http_error

    message = friendly_http_error(429, '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}')
    assert "free-model daily limit" in message
    assert "nothing was charged" in message
    assert "00:00 UTC" in message
    assert "switching models will not help" in message

    other = friendly_http_error(503, "upstream down")
    assert other.startswith("HTTP 503")
    assert "free-model daily limit" not in other

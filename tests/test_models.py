import pytest

from freeagent.models import (
    FREE_MODELS,
    FreeModelError,
    MissingCredentialError,
    assert_free_model,
    auto_select_model,
    credentials_for,
    describe_models,
    is_free_model,
    provider_of,
)

PROVIDER_ENVS = [
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY",
]


def _clear_provider_env(monkeypatch):
    for env in PROVIDER_ENVS:
        monkeypatch.delenv(env, raising=False)


def test_all_curated_models_are_free():
    for model in FREE_MODELS:
        assert is_free_model(model.id), model.id


def test_free_suffix_and_router_allowed():
    assert is_free_model("openrouter/vendor/model:free")
    assert is_free_model("openrouter/free")
    assert is_free_model("ollama/llama3.2")


@pytest.mark.parametrize(
    "paid",
    [
        "gpt-4o",
        "openai/gpt-4o-mini",
        "anthropic/claude-3-5-sonnet",
        "gemini/gemini-2.5-pro",
        "openrouter/openai/gpt-4o",
    ],
)
def test_paid_ids_are_rejected(paid):
    assert not is_free_model(paid)
    with pytest.raises(FreeModelError):
        assert_free_model(paid)


def test_allow_unknown_warns_but_passes():
    with pytest.warns(UserWarning):
        assert_free_model("gpt-4o", allow_unknown=True)


def test_provider_inference():
    assert provider_of("gemini/gemini-2.5-flash") == "google"
    assert provider_of("groq/llama-3.3-70b-versatile") == "groq"
    assert provider_of("openrouter/anything:free") == "openrouter"
    with pytest.raises(FreeModelError):
        provider_of("mystery/model")


def test_credentials_require_key(monkeypatch):
    _clear_provider_env(monkeypatch)
    with pytest.raises(MissingCredentialError):
        credentials_for("openrouter/openrouter/free")


def test_credentials_return_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "secret-key")
    key, base = credentials_for("openrouter/openrouter/free")
    assert key == "secret-key"
    assert base is None


def test_ollama_needs_no_key(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://localhost:9999")
    key, base = credentials_for("ollama/llama3.2")
    assert base == "http://localhost:9999"
    assert key


def test_auto_select_prefers_available_provider(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    monkeypatch.setenv("GROQ_API_KEY", "k")
    assert auto_select_model() == "groq/llama-3.3-70b-versatile"


def test_auto_select_falls_back_to_ollama(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: True)
    assert auto_select_model() == "ollama/llama3.2"


def test_auto_select_errors_without_any_provider(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setattr("freeagent.models._ollama_up", lambda timeout=0.6: False)
    with pytest.raises(MissingCredentialError):
        auto_select_model()


def test_describe_models_shape():
    rows = describe_models()
    assert len(rows) == len(FREE_MODELS)
    assert {"id", "provider", "env", "configured", "label", "note"} <= set(rows[0])


def test_resolve_llm_builds_free_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    from freeagent.models import resolve_llm

    llm = resolve_llm()
    assert llm.model == "openrouter/openrouter/free"


def test_resolve_llm_rejects_paid_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    from freeagent.models import resolve_llm

    with pytest.raises(FreeModelError):
        resolve_llm("gpt-4o")

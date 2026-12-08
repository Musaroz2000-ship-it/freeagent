"""The user's own ChatGPT model: official API, explicit opt-in, free fallback."""

from __future__ import annotations

import json

import pytest

from freeagent.ai.providers import build_client, clear_availability_cache, provider_ready
from freeagent.models import (
    PRIMARY_MODELS,
    PRIMARY_MODEL_ENV,
    PRIMARY_OPT_IN_ENV,
    FreeModelError,
    assert_free_model,
    describe_models,
    describe_primary_models,
    is_allowed_model,
    primary_enabled,
    primary_model,
)
from freeagent.platform.router import ModelCatalog, ModelInfo, ModelRouter

OPT_IN = "openai/gpt-4o-mini"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv(PRIMARY_OPT_IN_ENV, raising=False)
    monkeypatch.delenv(PRIMARY_MODEL_ENV, raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    clear_availability_cache()


def enable(monkeypatch, model: str | None = None) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv(PRIMARY_OPT_IN_ENV, "1")
    if model:
        monkeypatch.setenv(PRIMARY_MODEL_ENV, model)
    clear_availability_cache()


def router(primary: str | None = None, *, ready=("openai", "openrouter"), pin=None, health=None):
    catalog = ModelCatalog([ModelInfo("openrouter/free", 200000, True, "openrouter")])
    return ModelRouter(
        catalog,
        pin=pin,
        primary=primary,
        providers=("openai", "openrouter"),
        availability=lambda: set(ready),
        health=health,
    )


# -- the guard stays closed by default ------------------------------------


def test_a_paid_primary_is_refused_without_the_opt_in() -> None:
    assert primary_enabled() is False
    assert primary_model() is None
    assert is_allowed_model(OPT_IN) is False
    with pytest.raises(FreeModelError) as caught:
        assert_free_model(OPT_IN)
    assert PRIMARY_OPT_IN_ENV in str(caught.value)


def test_the_opt_in_without_a_key_selects_nothing(monkeypatch) -> None:
    monkeypatch.setenv(PRIMARY_OPT_IN_ENV, "1")
    assert primary_model() is None
    assert provider_ready("openai") is False


def test_a_key_without_the_opt_in_is_ignored(monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert provider_ready("openai") is False
    assert primary_model() is None
    assert is_allowed_model(OPT_IN) is False


def test_only_allowlisted_openai_ids_are_accepted(monkeypatch) -> None:
    enable(monkeypatch, "openai/gpt-5-turbo")
    assert primary_model() is None
    assert is_allowed_model("openai/gpt-5-turbo") is False
    with pytest.raises(FreeModelError):
        assert_free_model("openai/gpt-5-turbo")


def test_every_other_paid_id_stays_refused(monkeypatch) -> None:
    enable(monkeypatch)
    for model in ("gpt-4o", "anthropic/claude-3-opus", "openai/o1"):
        assert is_allowed_model(model) is False
        with pytest.raises(FreeModelError):
            assert_free_model(model)


# -- the enabled path -----------------------------------------------------


def test_opt_in_with_a_key_enables_the_cheapest_model(monkeypatch) -> None:
    enable(monkeypatch)
    assert primary_enabled() is True
    assert primary_model() == OPT_IN
    assert is_allowed_model(OPT_IN) is True
    assert provider_ready("openai") is True
    assert_free_model(OPT_IN)


def test_the_model_can_be_chosen_explicitly(monkeypatch) -> None:
    enable(monkeypatch, "openai/gpt-4o")
    assert primary_model() == "openai/gpt-4o"


def test_the_client_targets_the_official_endpoint(monkeypatch) -> None:
    enable(monkeypatch)
    client = build_client(OPT_IN)
    assert client.endpoint_url == "https://api.openai.com/v1/chat/completions"
    assert client._headers()["Authorization"] == "Bearer sk-test"


def test_describe_models_marks_the_primary_as_paid(monkeypatch) -> None:
    enable(monkeypatch)
    free_rows = {row["id"]: row for row in describe_models()}
    assert OPT_IN not in free_rows, "the paid model must not appear in the free list"
    assert free_rows["openrouter/openrouter/free"]["paid"] is False

    primary_rows = {row["id"]: row for row in describe_primary_models()}
    assert primary_rows[OPT_IN]["paid"] is True
    assert primary_rows[OPT_IN]["primary"] is True
    assert primary_rows[OPT_IN]["enabled"] is True
    assert primary_rows[OPT_IN]["selected"] is True


# -- routing --------------------------------------------------------------


def test_the_primary_is_chosen_first(monkeypatch) -> None:
    enable(monkeypatch)
    picked = router(primary=OPT_IN)
    assert picked.choose("dev") == OPT_IN
    assert picked.last_decision["policy"] == "primary-then-free"


def test_failure_falls_back_to_a_free_model(monkeypatch) -> None:
    enable(monkeypatch)
    picked = router(primary=OPT_IN)
    assert picked.choose("dev") == OPT_IN
    alternative = picked.next_alternative(
        "dev", failed_model=OPT_IN, tried={OPT_IN}
    )
    assert alternative == "openrouter/free"


def test_a_pinned_model_wins_over_the_primary(monkeypatch) -> None:
    enable(monkeypatch)
    picked = router(primary=OPT_IN, pin="openrouter/free")
    assert picked.choose("dev") == "openrouter/free"


def test_an_unconfigured_primary_is_skipped(monkeypatch) -> None:
    enable(monkeypatch)
    picked = router(primary=OPT_IN, ready=("openrouter",))
    assert picked.choose("dev") == "openrouter/free"


def test_a_circuit_open_primary_is_skipped(monkeypatch) -> None:
    enable(monkeypatch)

    class Health:
        def allows(self, provider: str) -> bool:
            return provider != "openai"

        def reason(self, provider: str) -> str:
            return "cooling down"

        def metrics(self, provider: str) -> dict:
            return {}

    assert router(primary=OPT_IN, health=Health()).choose("dev") == "openrouter/free"


def test_the_primary_never_enters_the_free_catalog(monkeypatch) -> None:
    enable(monkeypatch)
    catalog = ModelCatalog([ModelInfo(OPT_IN, 128000, True, "openai")])
    assert catalog.free() == []


# -- the API tells the truth ----------------------------------------------


def test_the_primary_endpoint_reports_the_missing_piece(server_factory) -> None:
    client = server_factory()
    payload = client.get("/api/models/primary").json()
    assert payload["official"] is True
    assert payload["enabled"] is False
    assert payload["model"] is None
    assert payload["key_present"] is False
    assert payload["opt_in_env"] == PRIMARY_OPT_IN_ENV
    assert payload["billed"] is True
    assert "does not include API access" in payload["note"]
    assert [item["id"] for item in payload["options"]] == [m.id for m in PRIMARY_MODELS]


def test_the_primary_endpoint_reflects_the_opt_in(server_factory, monkeypatch) -> None:
    enable(monkeypatch)
    client = server_factory()
    payload = client.get("/api/models/primary").json()
    assert payload["enabled"] is True
    assert payload["model"] == OPT_IN
    assert payload["ready"] is True


def test_the_providers_endpoint_marks_paid_providers(server_factory, monkeypatch) -> None:
    enable(monkeypatch)
    client = server_factory()
    payload = client.get("/api/models/providers").json()
    assert payload["policy"] == "primary-then-free"
    assert payload["primary"] == OPT_IN
    assert "openai" in payload["providers"]
    assert payload["providers"]["openai"]["paid"] is True
    assert payload["providers"]["openrouter"]["paid"] is False


def test_select_explains_the_primary(server_factory, monkeypatch) -> None:
    enable(monkeypatch)
    client = server_factory()
    payload = client.get("/api/models/select", params={"role": "dev"}).json()
    assert payload["chosen"] == OPT_IN
    assert payload["primary"] is True
    assert json.dumps(payload)  # serialisable for the UI

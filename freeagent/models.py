"""Free-model registry and the zero-cost guard.

Everything the runtime can talk to is declared here. A model id is only
accepted if it is on this allowlist, ends with ``:free`` (OpenRouter's free
convention), is the OpenRouter free auto-router, or is a local Ollama model.
Anything else raises :class:`FreeModelError`, so a typo or a copy-pasted paid
model id can never silently start spending money.

The one exception is deliberate and off by default: an official OpenAI key can
be used as the *primary* model (the user's ChatGPT account) when
``FREEAGENT_ALLOW_PAID_PRIMARY=1`` is set explicitly. Only ids listed in
:data:`PRIMARY_MODELS` pass, they are reported as billed, and every other paid
id stays refused.
"""

from __future__ import annotations

import json
import os
import urllib.request
import warnings
from dataclasses import dataclass

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"


class FreeModelError(RuntimeError):
    """Raised when a configuration would require a paid model."""


class MissingCredentialError(FreeModelError):
    """Raised when the selected free provider has no API key configured."""


@dataclass(frozen=True)
class FreeModel:
    id: str
    provider: str
    env: str
    label: str
    base_url: str | None = None
    note: str = ""
    local: bool = False

    @property
    def configured(self) -> bool:
        return self.local or bool(os.getenv(self.env))


# Priority order: the first configured entry wins during auto-selection.
FREE_MODELS: tuple[FreeModel, ...] = (
    FreeModel(
        "openrouter/openrouter/free",
        "openrouter",
        "OPENROUTER_API_KEY",
        "OpenRouter auto-free router",
        note="Automatically picks a free model. 200k context, tool calling. No card.",
    ),
    FreeModel(
        "gemini/gemini-2.5-flash",
        "google",
        "GEMINI_API_KEY",
        "Google Gemini 2.5 Flash",
        note="AI Studio free tier. Strong tool calling. No card; do not enable billing.",
    ),
    FreeModel(
        "groq/llama-3.3-70b-versatile",
        "groq",
        "GROQ_API_KEY",
        "Groq Llama 3.3 70B",
        note="Very fast free tier. No card.",
    ),
    FreeModel(
        "cerebras/llama-3.3-70b",
        "cerebras",
        "CEREBRAS_API_KEY",
        "Cerebras Llama 3.3 70B",
        note="Fast free tier. No card.",
    ),
    FreeModel(
        "mistral/mistral-small-latest",
        "mistral",
        "MISTRAL_API_KEY",
        "Mistral Small",
        note="La Plateforme free Experiment tier. No card.",
    ),
    FreeModel(
        "ollama/llama3.2",
        "ollama",
        "",
        "Ollama (local)",
        note="Runs on your machine, no account, no network cost.",
        local=True,
    ),
)

PRIMARY_OPT_IN_ENV = "FREEAGENT_ALLOW_PAID_PRIMARY"
PRIMARY_MODEL_ENV = "FREEAGENT_PRIMARY_MODEL"
_TRUTHY = {"1", "true", "yes", "on"}

# Official OpenAI API models. A ChatGPT subscription does not include API
# access: these ids are billed per token by OpenAI and only run when the user
# sets the opt-in variable above.
PRIMARY_MODELS: tuple[FreeModel, ...] = (
    FreeModel(
        "openai/gpt-4o-mini",
        "openai",
        "OPENAI_API_KEY",
        "OpenAI GPT-4o mini",
        base_url="https://api.openai.com/v1",
        note="Official API, billed per token. Cheapest capable ChatGPT model.",
    ),
    FreeModel(
        "openai/gpt-4.1-mini",
        "openai",
        "OPENAI_API_KEY",
        "OpenAI GPT-4.1 mini",
        base_url="https://api.openai.com/v1",
        note="Official API, billed per token. Strong coding model.",
    ),
    FreeModel(
        "openai/gpt-4o",
        "openai",
        "OPENAI_API_KEY",
        "OpenAI GPT-4o",
        base_url="https://api.openai.com/v1",
        note="Official API, billed per token. Most expensive option here.",
    ),
)

_ENV_BY_PROVIDER = {
    "openrouter": "OPENROUTER_API_KEY",
    "google": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "ollama": "",
    "openai": "OPENAI_API_KEY",
}

_DEFAULT_BASE = {
    "ollama": "http://localhost:11434",
}

_PREFIX_BY_PROVIDER = (
    ("openrouter/", "openrouter"),
    ("gemini/", "google"),
    ("groq/", "groq"),
    ("cerebras/", "cerebras"),
    ("mistral/", "mistral"),
    ("ollama/", "ollama"),
    ("openai/", "openai"),
)


def is_free_model(model_id: str) -> bool:
    """Return True only for ids that cannot incur a paid charge."""
    if any(m.id == model_id for m in FREE_MODELS):
        return True
    if model_id.endswith(":free"):
        return True
    if model_id == "openrouter/free" or model_id.startswith("openrouter/free"):
        return True
    if model_id.startswith("ollama/"):
        return True
    return False


def primary_enabled() -> bool:
    """True only when the user explicitly opted into a billed primary model."""
    return os.getenv(PRIMARY_OPT_IN_ENV, "").strip().lower() in _TRUTHY


def is_primary_model(model_id: str) -> bool:
    return any(m.id == model_id for m in PRIMARY_MODELS)


def primary_model() -> str | None:
    """The configured billed primary model, or ``None`` when not opted in.

    ``FREEAGENT_PRIMARY_MODEL`` picks one of :data:`PRIMARY_MODELS`; without it
    the first allowlisted id with a key wins (cheapest first).
    """
    if not primary_enabled():
        return None
    wanted = os.getenv(PRIMARY_MODEL_ENV, "").strip()
    if wanted:
        return wanted if is_primary_model(wanted) else None
    for model in PRIMARY_MODELS:
        if os.getenv(model.env):
            return model.id
    return None


def is_allowed_model(model_id: str) -> bool:
    """Free ids always; paid primary ids only with the explicit opt-in."""
    if is_free_model(model_id):
        return True
    return primary_enabled() and is_primary_model(model_id)


def assert_free_model(model_id: str, allow_unknown: bool = False) -> None:
    """Fail closed unless ``model_id`` is free or an opted-in primary model."""
    if is_allowed_model(model_id):
        return
    message = (
        f"{model_id!r} is not on the free allowlist, so it may cost money. "
        "Use `freeagent models` to see allowed ids, or pass --allow-unknown-model "
        "if you are certain the provider will not bill you."
    )
    if is_primary_model(model_id):
        message += (
            f" This is an official OpenAI id; set {PRIMARY_OPT_IN_ENV}=1 to allow "
            "the billed primary model."
        )
    if allow_unknown:
        warnings.warn(message + " Proceeding anyway.", stacklevel=2)
        return
    raise FreeModelError(message)


def provider_of(model_id: str) -> str:
    for prefix, provider in _PREFIX_BY_PROVIDER:
        if model_id.startswith(prefix):
            return provider
    raise FreeModelError(f"Cannot infer a provider from model id {model_id!r}.")


def _ollama_up(timeout: float = 0.6) -> bool:
    host = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    try:
        with urllib.request.urlopen(f"{host}/api/tags", timeout=timeout):
            return True
    except Exception:
        return False


def auto_select_model() -> str:
    """Pick the highest-priority free model that is actually usable."""
    for model in FREE_MODELS:
        if model.local:
            if _ollama_up():
                return model.id
        elif os.getenv(model.env):
            return model.id
    raise MissingCredentialError(
        "No free provider is configured. Set one of OPENROUTER_API_KEY, "
        "GEMINI_API_KEY, GROQ_API_KEY, CEREBRAS_API_KEY, MISTRAL_API_KEY, "
        "or install Ollama. See .env.example and the README."
    )


def credentials_for(model_id: str) -> tuple[str, str | None]:
    """Return (api_key, base_url) for a free or opted-in primary model id."""
    entry = next((m for m in FREE_MODELS + PRIMARY_MODELS if m.id == model_id), None)
    if entry is not None:
        env, base_url, local = entry.env, entry.base_url, entry.local
    else:
        provider = provider_of(model_id)
        env = _ENV_BY_PROVIDER[provider]
        base_url = _DEFAULT_BASE.get(provider)
        local = provider == "ollama"

    if local:
        host = os.getenv("OLLAMA_HOST", base_url or "http://localhost:11434")
        return os.getenv("OLLAMA_API_KEY", "ollama"), host

    api_key = os.getenv(env)
    if not api_key:
        raise MissingCredentialError(
            f"{model_id} needs {env}. Create a free key (no card required) and "
            "put it in your environment or .env file."
        )
    return api_key, base_url


def resolve_llm(model: str | None = None, temperature: float = 0.2, allow_unknown: bool = False):
    """Build an ``openhands.sdk.LLM`` bound to a free model."""
    from openhands.sdk import LLM  # imported lazily to keep --help fast

    chosen = model or os.getenv("FREEAGENT_MODEL") or auto_select_model()
    assert_free_model(chosen, allow_unknown=allow_unknown)
    api_key, base_url = credentials_for(chosen)

    kwargs: dict = {
        "model": chosen,
        "api_key": api_key,
        "temperature": temperature,
        "num_retries": 3,
        "drop_params": True,
    }
    if base_url:
        kwargs["base_url"] = base_url
    return LLM(**kwargs)


def describe_models() -> list[dict]:
    rows = [
        {
            "id": m.id,
            "provider": m.provider,
            "env": m.env or "(none)",
            "configured": m.configured,
            "label": m.label,
            "note": m.note,
            "paid": False,
        }
        for m in FREE_MODELS
    ]
    return rows


def describe_primary_models() -> list[dict]:
    """The opt-in billed primary models, with their real state."""
    return [
        {
            "id": m.id,
            "provider": m.provider,
            "env": m.env or "(none)",
            "configured": m.configured,
            "label": m.label,
            "note": m.note,
            "paid": True,
            "primary": True,
            "enabled": primary_enabled(),
            "selected": primary_model() == m.id,
        }
        for m in PRIMARY_MODELS
    ]


def refresh_openrouter_free() -> list[dict]:
    """Fetch the live list of zero-price OpenRouter models."""
    with urllib.request.urlopen(OPENROUTER_MODELS_URL, timeout=20) as response:
        data = json.load(response)["data"]
    free = []
    for item in data:
        pricing = item.get("pricing") or {}
        try:
            if float(pricing.get("prompt", 1)) != 0 or float(pricing.get("completion", 1)) != 0:
                continue
        except (TypeError, ValueError):
            continue
        params = item.get("supported_parameters") or []
        free.append(
            {
                "id": item["id"],
                "context": item.get("context_length"),
                "tools": "tools" in params,
            }
        )
    return sorted(free, key=lambda x: -(x["context"] or 0))

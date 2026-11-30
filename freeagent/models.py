"""Free-model registry and the zero-cost guard.

Everything the runtime can talk to is declared here. A model id is only
accepted if it is on this allowlist, ends with ``:free`` (OpenRouter's free
convention), is the OpenRouter free auto-router, or is a local Ollama model.
Anything else raises :class:`FreeModelError`, so a typo or a copy-pasted paid
model id can never silently start spending money.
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

_ENV_BY_PROVIDER = {
    "openrouter": "OPENROUTER_API_KEY",
    "google": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "ollama": "",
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


def assert_free_model(model_id: str, allow_unknown: bool = False) -> None:
    """Fail closed unless ``model_id`` is known to be free."""
    if is_free_model(model_id):
        return
    message = (
        f"{model_id!r} is not on the free allowlist, so it may cost money. "
        "Use `freeagent models` to see allowed ids, or pass --allow-unknown-model "
        "if you are certain the provider will not bill you."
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
    """Return (api_key, base_url) for a free model id."""
    entry = next((m for m in FREE_MODELS if m.id == model_id), None)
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
    return [
        {
            "id": m.id,
            "provider": m.provider,
            "env": m.env or "(none)",
            "configured": m.configured,
            "label": m.label,
            "note": m.note,
        }
        for m in FREE_MODELS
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

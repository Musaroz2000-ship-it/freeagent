"""Secret redaction, subprocess env hygiene, and logging setup for the mini engine."""

from __future__ import annotations

import logging
import os

SECRET_ENV_VARS = (
    "OPENROUTER_API_KEY",
    "OPENHANDS_API_KEY",
    "FREEAGENT_ADMIN_PASSWORD",
    "GITHUB_TOKEN",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "CEREBRAS_API_KEY",
    "MISTRAL_API_KEY",
    "TASKCLOUD_API_KEY",
    "E2B_API_KEY",
    "TELEGRAM_BOT_TOKEN",
)

MIN_SECRET_LEN = 8


def secret_values() -> list[str]:
    """Current secret values, longest first so overlapping values redact fully."""
    values = [os.environ[name] for name in SECRET_ENV_VARS if os.getenv(name)]
    return sorted((v for v in values if len(v) >= MIN_SECRET_LEN), key=len, reverse=True)


def redact(text: object) -> str:
    out = str(text)
    for value in secret_values():
        out = out.replace(value, "***redacted***")
    return out


def scrubbed_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for child processes, with credentials removed."""
    env = dict(os.environ if base is None else base)
    for name in SECRET_ENV_VARS:
        env.pop(name, None)
    return env


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def setup_logging(verbose: bool = False) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("freeagent.mini")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False

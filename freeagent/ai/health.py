"""Per-provider quotas, health and circuit breaker (stdlib only).

Every provider has its own counter file entry and its own daily limit: a busy
OpenRouter day never blocks Gemini, and an exhausted Groq key never hides
OpenRouter's state. Records are updated by the same attempt observer that feeds
the journal, so one HTTP attempt is one unit.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..mini.safety import redact

@dataclass(frozen=True)
class ProviderLimits:
    """A daily request cap plus where the number comes from."""

    daily_requests: int  # 0 = unlimited
    source: str  # "official" | "internal" | "local"


# Only OpenRouter's 50/day mirrors the provider's documented free-model limit
# (and the existing FREEAGENT_DAILY_REQUESTS guard). The rest are conservative
# Free-Ares safety valves, not provider-official numbers.
DEFAULT_LIMITS: dict[str, ProviderLimits] = {
    "openrouter": ProviderLimits(50, "official"),
    "google": ProviderLimits(200, "internal"),
    "groq": ProviderLimits(1000, "internal"),
    "cerebras": ProviderLimits(1000, "internal"),
    "mistral": ProviderLimits(500, "internal"),
    "ollama": ProviderLimits(0, "local"),
}

LIMIT_ENV: dict[str, str] = {
    "openrouter": "FREEAGENT_DAILY_REQUESTS",
    "google": "FREEAGENT_DAILY_GEMINI",
    "groq": "FREEAGENT_DAILY_GROQ",
    "cerebras": "FREEAGENT_DAILY_CEREBRAS",
    "mistral": "FREEAGENT_DAILY_MISTRAL",
    "ollama": "FREEAGENT_DAILY_OLLAMA",
}


def limits_for(provider: str) -> ProviderLimits:
    base = DEFAULT_LIMITS.get(provider, ProviderLimits(0, "internal"))
    env = LIMIT_ENV.get(provider)
    raw = (os.getenv(env, "") if env else "").strip()
    if raw.isdigit():
        return ProviderLimits(int(raw), base.source)
    return base


def _today(clock: Callable[[], float]) -> str:
    return datetime.fromtimestamp(clock(), tz=timezone.utc).strftime("%Y-%m-%d")


def _fresh(day: str) -> dict[str, Any]:
    return {
        "day": day,
        "attempts": 0,
        "ok": 0,
        "failed": 0,
        "consecutive_failures": 0,
        "last_error": None,
        "last_error_kind": None,
        "last_error_at": None,
        "last_success_at": None,
        "open_until": 0.0,
        "cooldown_s": 0.0,
        "total_attempts": 0,
        "total_failed": 0,
        "latency_ms_avg": None,
        "latency_ms_last": None,
    }


class ProviderHealth:
    """Health, per-day usage and a circuit breaker for every provider."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        limits: dict[str, ProviderLimits] | None = None,
        failure_threshold: int = 3,
        cooldown_s: float = 60.0,
        max_cooldown_s: float = 900.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path else None
        self.limits = dict(limits) if limits is not None else None
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_s = float(cooldown_s)
        self.max_cooldown_s = float(max_cooldown_s)
        self._clock = clock
        self._lock = threading.RLock()
        self._state: dict[str, dict[str, Any]] = {}
        self._load()

    # -- persistence ----------------------------------------------------

    def _load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            for provider, state in data.items():
                if isinstance(state, dict):
                    self._state[provider] = {**_fresh(_today(self._clock)), **state}

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -- helpers --------------------------------------------------------

    def limit(self, provider: str) -> ProviderLimits:
        if self.limits is not None and provider in self.limits:
            return self.limits[provider]
        return limits_for(provider)

    def _roll(self, provider: str) -> dict[str, Any]:
        day = _today(self._clock)
        state = self._state.get(provider)
        if state is None:
            state = _fresh(day)
            self._state[provider] = state
        elif state.get("day") != day:
            totals = (state.get("total_attempts", 0), state.get("total_failed", 0))
            state = _fresh(day)
            state["total_attempts"], state["total_failed"] = totals
            self._state[provider] = state
        return state

    # -- recording ------------------------------------------------------

    def record(
        self,
        provider: str,
        *,
        ok: bool,
        error_kind: str | None = None,
        detail: str | None = None,
        latency_ms: float | None = None,
    ) -> None:
        if not provider:
            return
        with self._lock:
            state = self._roll(provider)
            now = self._clock()
            state["attempts"] += 1
            state["total_attempts"] += 1
            if latency_ms is not None:
                value = float(latency_ms)
                state["latency_ms_last"] = value
                previous = state.get("latency_ms_avg")
                state["latency_ms_avg"] = value if previous is None else 0.7 * previous + 0.3 * value
            if ok:
                state["ok"] += 1
                state["last_success_at"] = now
                state["consecutive_failures"] = 0
                state["open_until"] = 0.0
                state["cooldown_s"] = 0.0
            else:
                state["failed"] += 1
                state["total_failed"] += 1
                state["consecutive_failures"] += 1
                state["last_error"] = (detail or error_kind or "error")[:300]
                state["last_error_kind"] = error_kind
                state["last_error_at"] = now
                if state["consecutive_failures"] >= self.failure_threshold:
                    cooldown = state["cooldown_s"] * 2 if state["cooldown_s"] else self.cooldown_s
                    state["cooldown_s"] = min(cooldown, self.max_cooldown_s)
                    state["open_until"] = now + state["cooldown_s"]
            self._save()

    def allows(self, provider: str) -> bool:
        with self._lock:
            state = self._roll(provider)
            now = self._clock()
            if state["open_until"] > now:
                return False
            limit = self.limit(provider)
            if limit.daily_requests and state["attempts"] >= limit.daily_requests:
                return False
            return True

    def reason(self, provider: str) -> str | None:
        with self._lock:
            state = self._roll(provider)
            now = self._clock()
            if state["open_until"] > now:
                return "circuit_open"
            limit = self.limit(provider)
            if limit.daily_requests and state["attempts"] >= limit.daily_requests:
                return "daily_limit"
            return None

    def metrics(self, provider: str) -> dict[str, Any]:
        """Cheap per-provider view for scoring: no full snapshot."""
        with self._lock:
            state = self._roll(provider)
            limit = self.limit(provider)
            return {
                "attempts": state["attempts"],
                "ok": state["ok"],
                "failed": state["failed"],
                "consecutive_failures": state["consecutive_failures"],
                "daily_limit": limit.daily_requests,
                "remaining": (
                    None
                    if not limit.daily_requests
                    else max(0, limit.daily_requests - state["attempts"])
                ),
                "latency_ms": state.get("latency_ms_avg"),
                "allowed": self.allows(provider),
            }

    def configure(
        self,
        *,
        limits: dict[str, int] | None = None,
        failure_threshold: int | None = None,
        cooldown_s: float | None = None,
        max_cooldown_s: float | None = None,
    ) -> None:
        with self._lock:
            if limits is not None:
                current = self.limits or {}
                self.limits = {
                    provider: ProviderLimits(int(value), self.limit(provider).source)
                    for provider, value in limits.items()
                }
                for provider, value in current.items():
                    self.limits.setdefault(provider, value)
            if failure_threshold is not None:
                self.failure_threshold = max(1, int(failure_threshold))
            if cooldown_s is not None:
                self.cooldown_s = float(cooldown_s)
            if max_cooldown_s is not None:
                self.max_cooldown_s = float(max_cooldown_s)
            self._save()

    def limits_config(self) -> dict[str, int]:
        with self._lock:
            providers = sorted(set(DEFAULT_LIMITS) | set(self.limits or {}))
            return {provider: self.limit(provider).daily_requests for provider in providers}

    def circuit_config(self) -> dict[str, float]:
        return {
            "failure_threshold": self.failure_threshold,
            "cooldown_s": self.cooldown_s,
            "max_cooldown_s": self.max_cooldown_s,
        }

    def reset(self, provider: str | None = None) -> None:
        with self._lock:
            if provider is None:
                self._state.clear()
            else:
                self._state.pop(provider, None)
            self._save()

    # -- diagnostics ----------------------------------------------------

    def snapshot(self, *, now: float | None = None) -> dict[str, dict[str, Any]]:
        with self._lock:
            now = self._clock() if now is None else now
            out: dict[str, dict[str, Any]] = {}
            for provider in sorted(set(self._state) | set(self.limits or DEFAULT_LIMITS)):
                state = self._roll(provider)
                limit = self.limit(provider)
                remaining = (
                    None
                    if not limit.daily_requests
                    else max(0, limit.daily_requests - state["attempts"])
                )
                out[provider] = {
                    "provider": provider,
                    "day": state["day"],
                    "attempts_today": state["attempts"],
                    "ok_today": state["ok"],
                    "failed_today": state["failed"],
                    "daily_limit": limit.daily_requests,
                    "remaining": remaining,
                    "limit_source": limit.source,
                    "consecutive_failures": state["consecutive_failures"],
                    "last_error": state["last_error"],
                    "last_error_kind": state["last_error_kind"],
                    "last_error_at": state["last_error_at"],
                    "last_success_at": state["last_success_at"],
                    "circuit_open": state["open_until"] > now,
                    "cooldown_remaining_s": round(max(0.0, state["open_until"] - now), 1),
                    "total_attempts": state["total_attempts"],
                    "total_failed": state["total_failed"],
                    "latency_ms_avg": state.get("latency_ms_avg"),
                    "latency_ms_last": state.get("latency_ms_last"),
                }
            return out


def attach_health(client: Any, health: ProviderHealth) -> bool:
    """Record every attempt of ``client`` in the provider health ledger."""
    add = getattr(client, "add_observer", None)
    if not callable(add):
        return False
    provider = getattr(client, "provider", None)

    def observer(event: dict[str, Any]) -> None:
        name = event.get("provider") or provider or ""
        if not name:
            return
        health.record(
            name,
            ok=bool(event.get("ok")),
            error_kind=event.get("error_kind"),
            detail=redact(str(event.get("error_detail") or "")) or None,
            latency_ms=event.get("latency_ms"),
        )

    add(observer)
    return True

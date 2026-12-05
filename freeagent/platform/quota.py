"""Daily free-model request budget.

OpenRouter's free tier allows about 50 requests per day per account. A platform
run spends one request per agent step, so an unguarded project can burn the
whole day in minutes. This guard keeps a persisted per-UTC-day counter and
refuses new runs (and further steps) when the budget is gone.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .task import ResourceExhausted

DAILY_REQUESTS_DEFAULT = 50


class DailyQuota:
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        limit: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path else None
        self.limit = int(limit if limit is not None else os.getenv("FREEAGENT_DAILY_REQUESTS", DAILY_REQUESTS_DEFAULT))
        self._clock = clock
        self._lock = threading.RLock()
        self._state = {"day": self._today(), "used": 0}
        self._load()

    def _today(self) -> str:
        return datetime.fromtimestamp(self._clock(), tz=timezone.utc).strftime("%Y-%m-%d")

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._state.update(data)
        except (OSError, json.JSONDecodeError):
            pass
        if self._state.get("day") != self._today():
            self._state = {"day": self._today(), "used": 0}

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    def _roll(self) -> None:
        today = self._today()
        if self._state.get("day") != today:
            self._state = {"day": today, "used": 0}

    @property
    def used(self) -> int:
        with self._lock:
            self._roll()
            return int(self._state.get("used") or 0)

    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def check(self) -> None:
        with self._lock:
            remaining = self.remaining()
            if remaining <= 0:
                raise ResourceExhausted(
                    f"daily free-model request budget is used up ({self.limit}/day). "
                    "The OpenRouter free tier resets at 00:00 UTC; no paid model was called."
                )

    def consume(self, amount: int = 1) -> None:
        with self._lock:
            self._roll()
            self._state["used"] = int(self._state.get("used") or 0) + max(0, int(amount))
            self._save()

    def summary(self) -> dict[str, Any]:
        with self._lock:
            self._roll()
            return {
                "day": self._state.get("day"),
                "used": int(self._state.get("used") or 0),
                "limit": self.limit,
                "remaining": self.remaining(),
            }

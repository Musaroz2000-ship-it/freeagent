"""Run-level resource control: requests, wall clock, concurrency, cost."""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable

from .task import ResourceExhausted


@dataclass
class Limits:
    max_requests: int = 40
    max_seconds: float = 1800.0
    max_concurrency: int = 2
    max_cost_usd: float = 0.0
    max_steps_per_task: int = 10

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_requests": self.max_requests,
            "max_seconds": self.max_seconds,
            "max_concurrency": self.max_concurrency,
            "max_cost_usd": self.max_cost_usd,
            "max_steps_per_task": self.max_steps_per_task,
        }


def attach_attempt_meter(client: Any, on_attempt: Callable[[], None]) -> bool:
    """Count every model HTTP attempt the client makes.

    Returns False for clients that cannot report attempts (scripted test
    doubles), so the caller can fall back to one unit per completed chat.
    """
    add = getattr(client, "add_observer", None)
    if not callable(add):
        return False

    def observer(_event: dict[str, Any]) -> None:
        on_attempt()

    try:
        add(observer)
    except Exception:
        return False
    return True


class ResourceManager:
    """Counts every model request and stops a run before it overspends."""

    def __init__(
        self,
        limits: Limits | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        quota: Any = None,
    ) -> None:
        self.limits = limits or Limits()
        self.quota = quota
        self._clock = clock
        self._started = self._clock()
        self._requests = 0
        self._attempts = 0
        self._cost = 0.0
        self._semaphore = asyncio.Semaphore(max(1, self.limits.max_concurrency))

    @property
    def requests(self) -> int:
        return self._requests

    @property
    def attempts(self) -> int:
        return self._attempts

    @property
    def cost_usd(self) -> float:
        return self._cost

    def elapsed(self) -> float:
        return self._clock() - self._started

    def check(self) -> None:
        if self.quota is not None:
            self.quota.check()
        if self._requests >= self.limits.max_requests:
            raise ResourceExhausted(
                f"request limit reached ({self._requests}/{self.limits.max_requests})"
            )
        if self.elapsed() > self.limits.max_seconds:
            raise ResourceExhausted(
                f"time limit reached ({self.elapsed():.0f}s > {self.limits.max_seconds:.0f}s)"
            )
        if self.limits.max_cost_usd is not None and self._cost > self.limits.max_cost_usd:
            raise ResourceExhausted(f"cost limit reached (${self._cost:.4f} > ${self.limits.max_cost_usd:.4f})")

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        """Reserve one concurrent execution slot, re-checking limits inside."""
        self.check()
        async with self._semaphore:
            self.check()
            yield

    def record_request(self, *, cost_usd: float = 0.0) -> None:
        """One completed chat call, for the run-level request budget."""
        self._requests += 1
        self._cost += max(0.0, float(cost_usd or 0.0))

    def record_attempt(self) -> None:
        """One HTTP attempt against the provider, for the daily quota.

        Retries and 429s count too: the provider bills the free daily limit per
        request it receives, not per successful answer.
        """
        self._attempts += 1
        if self.quota is not None:
            self.quota.consume()

    def snapshot(self) -> dict[str, Any]:
        return {
            "requests": self._requests,
            "attempts": self._attempts,
            "cost_usd": round(self._cost, 6),
            "elapsed_s": round(self.elapsed(), 3),
            "limits": self.limits.to_dict(),
            "remaining_requests": max(0, self.limits.max_requests - self._requests),
        }

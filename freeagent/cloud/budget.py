"""Cloud-computer spending guard.

The free plan is a one-time pool of 20 ``default``-size hours. FreeAgent must
never silently move to a paid plan or leave a VM running while nobody uses it.
This module keeps a conservative local meter (persisted, restart-safe), merges
it with the provider's ``GET /limits`` numbers, and refuses to start a sandbox
when the remaining budget is below a reserve.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .client import TaskCloudBudgetError
from .errors import CloudError

FREE_HOURS_DEFAULT = 20.0
RESERVE_HOURS_DEFAULT = 0.25
MAX_SESSION_SECONDS_DEFAULT = 3600.0


@dataclass
class CloudBudgetConfig:
    free_hours: float = FREE_HOURS_DEFAULT
    reserve_hours: float = RESERVE_HOURS_DEFAULT
    max_session_seconds: float = MAX_SESSION_SECONDS_DEFAULT
    allow_paid: bool = False
    idle_timeout: int = 120
    limits_ttl: float = 60.0
    provider: str = "TaskCloud"


class CloudBudget:
    """Persisted meter for free hours and session length of the selected backend."""

    def __init__(
        self,
        path: str | Path,
        *,
        config: CloudBudgetConfig | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path)
        self.config = config or CloudBudgetConfig()
        self._clock = clock
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "used_seconds": 0.0,
            "sandbox_id": None,
            "running_since": None,
            "plan": None,
            "free_hours_remaining": None,
            "limits": {},
            "limits_checked_at": 0.0,
            "updated_at": 0.0,
        }
        self._load()

    # -- persistence ------------------------------------------------------

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._state.update(raw)
        except (OSError, json.JSONDecodeError):
            pass

        # A crashed process leaves ``running_since`` behind. Account for the
        # time up to the auto-pause deadline, but never assume the VM ran for
        # days.
        running_since = self._state.get("running_since")
        if running_since:
            now = self._clock()
            try:
                elapsed = max(0.0, now - float(running_since))
            except (TypeError, ValueError):
                elapsed = 0.0
            cap = float(self.config.idle_timeout) + 300.0
            self._state["used_seconds"] = float(self._state.get("used_seconds") or 0.0) + min(elapsed, cap)
            self._state["running_since"] = now

    def _save(self) -> None:
        self._state["updated_at"] = self._clock()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -- meter ------------------------------------------------------------

    def note_running(self, sandbox_id: str | None = None) -> None:
        with self._lock:
            if self._state.get("running_since") is None:
                self._state["running_since"] = self._clock()
            if sandbox_id:
                self._state["sandbox_id"] = sandbox_id
            self._save()

    def note_paused(self) -> None:
        with self._lock:
            self._accumulate()
            self._state["running_since"] = None
            self._save()

    def note_state(self, state: str, sandbox_id: str | None = None) -> None:
        if state == "running":
            self.note_running(sandbox_id)
        elif state in {"paused", "deleted", "error", "pausing"}:
            self.note_paused()

    def _accumulate(self) -> None:
        running_since = self._state.get("running_since")
        if not running_since:
            return
        try:
            elapsed = max(0.0, self._clock() - float(running_since))
        except (TypeError, ValueError):
            elapsed = 0.0
        self._state["used_seconds"] = float(self._state.get("used_seconds") or 0.0) + elapsed

    @property
    def used_hours(self) -> float:
        with self._lock:
            used = float(self._state.get("used_seconds") or 0.0)
            running_since = self._state.get("running_since")
            if running_since:
                try:
                    used += max(0.0, self._clock() - float(running_since))
                except (TypeError, ValueError):
                    pass
            return used / 3600.0

    def session_seconds(self) -> float:
        with self._lock:
            running_since = self._state.get("running_since")
            if not running_since:
                return 0.0
            try:
                return max(0.0, self._clock() - float(running_since))
            except (TypeError, ValueError):
                return 0.0

    def remaining_hours(self) -> float:
        local = max(0.0, self.config.free_hours - self.used_hours)
        provider = self._state.get("free_hours_remaining")
        if provider is not None:
            try:
                local = min(local, max(0.0, float(provider)))
            except (TypeError, ValueError):
                pass
        return local

    # -- provider limits --------------------------------------------------

    def limits_due(self) -> bool:
        with self._lock:
            checked = float(self._state.get("limits_checked_at") or 0.0)
            return self._clock() - checked >= self.config.limits_ttl

    def refresh_limits(self, limits: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        """Merge a fresh ``GET /limits`` response into the meter."""
        with self._lock:
            if not limits and not force:
                return self._state.get("limits") or {}
            now = self._clock()
            self._state["limits"] = limits or {}
            self._state["limits_checked_at"] = now
            plan = (limits or {}).get("plan")
            if plan:
                self._state["plan"] = plan
            remaining = (limits or {}).get("free_hours_remaining")
            if remaining is not None:
                try:
                    self._state["free_hours_remaining"] = float(remaining)
                except (TypeError, ValueError):
                    pass
            self._save()
            return self._state["limits"]

    @property
    def plan(self) -> str | None:
        return self._state.get("plan")

    def check(self, *, starting: bool = True) -> None:
        """Raise before an action that could run (and bill) a VM."""
        with self._lock:
            plan = self._state.get("plan")
            if plan and plan != "free" and not self.config.allow_paid:
                raise TaskCloudBudgetError(
                    f"{self.config.provider} account plan is {plan!r}, not the free plan. "
                    "FreeAgent refuses to use a paid plan. Set TASKCLOUD_ALLOW_PAID=1 "
                    "only if you explicitly accept the charges.",
                    code="paid_plan_refused",
                )
            limits = self._state.get("limits") or {}
            if starting and limits.get("can_create") is False:
                raise TaskCloudBudgetError(
                    f"{self.config.provider} reports that a new sandbox cannot be created now "
                    "(plan limit or free hours exhausted).",
                    code="cannot_create",
                )
            remaining = self.remaining_hours()
            if remaining <= self.config.reserve_hours:
                raise TaskCloudBudgetError(
                    f"{self.config.provider} free hours are almost exhausted ({remaining:.2f} h left, "
                    f"reserve {self.config.reserve_hours:.2f} h). Pause or delete the sandbox; "
                    "no paid plan will be started.",
                    code="free_hours_reserve",
                )
            if self.session_seconds() >= self.config.max_session_seconds:
                raise TaskCloudBudgetError(
                    f"{self.config.provider} session exceeded {self.config.max_session_seconds / 60:.0f} minutes. "
                    "Pause the computer and start a new task to stay inside the free budget.",
                    code="session_too_long",
                )

    # -- reporting --------------------------------------------------------

    def summary(self) -> dict[str, Any]:
        with self._lock:
            limits = self._state.get("limits") or {}
            remaining = self.remaining_hours()
            plan = self._state.get("plan")
            return {
                "plan": plan,
                "free_hours": self.config.free_hours,
                "used_hours": round(self.used_hours, 3),
                "remaining_hours": round(remaining, 3),
                "reserve_hours": self.config.reserve_hours,
                "session_seconds": round(self.session_seconds(), 1),
                "max_session_seconds": self.config.max_session_seconds,
                "can_start": bool(remaining > self.config.reserve_hours)
                and (plan in (None, "free") or self.config.allow_paid)
                and limits.get("can_create") is not False,
                "can_create": limits.get("can_create"),
                "period_spend_usd": limits.get("period_spend_usd"),
                "sandbox_id": self._state.get("sandbox_id"),
                "checked_at": self._state.get("limits_checked_at"),
            }

    def record_provider_error(self, exc: CloudError) -> None:
        with self._lock:
            if exc.code in {"free_hours_exhausted", "spend_limit_reached", "payment_required"}:
                self._state["free_hours_remaining"] = 0.0
                self._state["last_error"] = exc.code
                self._save()

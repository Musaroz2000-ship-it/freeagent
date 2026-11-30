"""Failure handling: retry, switch model, escalate, or abort."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RecoveryAction:
    kind: str  # "fallback_model" | "retry" | "escalate" | "abort"
    reason: str
    role: str | None = None


class RecoveryPolicy:
    """Deterministic escalation ladder, bounded by attempt and escalation caps."""

    def __init__(self, *, max_attempts: int = 2, escalate_to: str = "lead", max_escalations: int = 1) -> None:
        self.max_attempts = max(1, max_attempts)
        self.escalate_to = escalate_to
        self.max_escalations = max(0, max_escalations)

    def decide(
        self,
        *,
        attempt: int,
        error: str,
        role: str,
        tried_models: list[str],
        escalations: int = 0,
    ) -> RecoveryAction:
        limit = max(self.max_attempts, 1)
        if attempt < limit and not tried_models:
            return RecoveryAction("fallback_model", f"attempt {attempt} failed: {error[:120]}; trying another free model")
        if attempt < limit:
            return RecoveryAction("retry", f"attempt {attempt} failed: {error[:120]}; retrying")
        if escalations < self.max_escalations and role != self.escalate_to:
            return RecoveryAction(
                "escalate",
                f"task failed after {attempt} attempt(s): {error[:120]}; escalating to {self.escalate_to}",
                role=self.escalate_to,
            )
        return RecoveryAction("abort", f"giving up after {attempt} attempt(s): {error[:200]}")

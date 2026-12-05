"""Provider-neutral errors shared by the cloud backends."""

from __future__ import annotations

from typing import Any


class CloudError(RuntimeError):
    """A failed cloud-provider call, with the provider fields attached."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        retryable: bool = False,
        request_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.request_id = request_id
        self.details = details or {}

    @property
    def exhausted(self) -> bool:
        return self.code in {"free_hours_exhausted", "spend_limit_reached", "payment_required"}


class CloudBudgetError(CloudError):
    """A local guard refused an action that could cost money."""


class CloudUnavailableError(CloudError):
    """The selected backend or its SDK is not available."""

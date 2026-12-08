"""Hard limits shared by every document parser.

Every loop that walks untrusted structure checks :class:`Deadline`, so a
pathological file cannot hold a worker forever even when its size is small.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .errors import DocumentError


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 20 * 1024 * 1024
    pages: int = 100
    sheets: int = 50
    rows: int = 2000
    columns: int = 100
    cells: int = 20_000
    text_chars: int = 200_000
    seconds: float = 20.0
    zip_entries: int = 5000
    zip_bytes: int = 200 * 1024 * 1024


class Deadline:
    """A wall-clock budget for one analysis."""

    def __init__(self, seconds: float) -> None:
        self.seconds = max(0.5, float(seconds))
        self._started = time.monotonic()

    @property
    def remaining(self) -> float:
        return self.seconds - (time.monotonic() - self._started)

    def check(self, what: str = "document") -> None:
        if self.remaining <= 0:
            raise DocumentError("timeout", f"stopped after {self.seconds:.0f}s while reading the {what}")


def clip(text: str, limit: int) -> tuple[str, bool]:
    """Return ``(text, truncated)`` for the shared character budget."""
    if len(text) <= limit:
        return text, False
    return text[:limit], True

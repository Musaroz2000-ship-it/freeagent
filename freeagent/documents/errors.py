"""A document could not be analysed.

The code is stable and safe to show to a model: ``unsupported``, ``too_large``,
``corrupt``, ``encrypted``, ``timeout``, ``limit``, ``unsafe``, ``missing``.
"""

from __future__ import annotations


class DocumentError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message

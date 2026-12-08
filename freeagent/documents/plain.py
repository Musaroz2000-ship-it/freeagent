"""Plain text files: decode, normalise, clip."""

from __future__ import annotations

from .detect import looks_like_text
from .limits import Deadline, Limits, clip


def decode_text(data: bytes) -> tuple[str, str]:
    """Return ``(text, encoding)``; never raises on undecodable bytes."""
    encoding = looks_like_text(data[:65536]) or "latin-1"
    try:
        return data.decode(encoding, errors="replace"), encoding
    except LookupError:  # an exotic BOM name the codec table does not know
        return data.decode("latin-1", errors="replace"), "latin-1"


def read_plain(data: bytes, limits: Limits, deadline: Deadline) -> dict:
    text, encoding = decode_text(data)
    deadline.check("text file")
    body, truncated = clip(text, limits.text_chars)
    return {
        "text": body,
        "encoding": encoding,
        "lines": len(body.splitlines()),
        "bytes": len(data),
        "truncated": truncated,
    }

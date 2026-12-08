"""One entry point for document analysis, confined to a workspace root.

Every path goes through :class:`~freeagent.safefs.SafeRoot`, so ``..``,
absolute paths and symlinks never reach a parser. Every parser gets the same
:class:`Limits` and :class:`Deadline`, and the text it returns is wrapped as
untrusted data before it can reach a model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..safefs import DIR, SafePathError, SafeRoot
from . import docx as docx_parser
from . import pdf as pdf_parser
from . import plain, tabular, xlsx as xlsx_parser
from .detect import SUPPORTED, Detected, extension, sniff, zip_kind
from .errors import DocumentError
from .limits import Deadline, Limits, clip
from .office import open_zip
from .text import NOTICE, wrap_untrusted

HEAD_BYTES = 8192


def _unsafe(exc: SafePathError) -> DocumentError:
    return DocumentError("unsafe", f"refused by the workspace guard: {exc}")


class DocumentService:
    def __init__(self, root: str | Path, limits: Limits | None = None) -> None:
        self.root = Path(root).resolve()
        self.limits = limits or Limits()

    # -- reading ----------------------------------------------------------

    def _size(self, root: SafeRoot, path: str) -> int:
        try:
            info = root.lstat(path)
        except FileNotFoundError:
            raise DocumentError("missing", f"{path} does not exist") from None
        except SafePathError as exc:
            raise _unsafe(exc) from None
        except OSError as exc:
            raise DocumentError("unsafe", str(exc)) from None
        return int(info.st_size)

    def _load(self, path: str) -> tuple[bytes, int]:
        _, size = self._head(path)
        try:
            with SafeRoot(self.root) as root:
                return root.read_bytes(path, max_bytes=self.limits.file_bytes), size
        except SafePathError as exc:
            raise _unsafe(exc) from None
        except FileNotFoundError:
            raise DocumentError("missing", f"{path} does not exist") from None

    def _head(self, path: str) -> tuple[bytes, int]:
        """The first bytes and the size; enough to classify without a full read."""
        if str(path).startswith("~"):
            raise DocumentError("unsafe", "home-relative paths are not allowed")
        try:
            with SafeRoot(self.root) as root:
                if root.kind(path) == DIR:
                    raise DocumentError("unsupported", f"{path} is a directory")
                size = self._size(root, path)
                if size > self.limits.file_bytes:
                    raise DocumentError(
                        "too_large", f"{path} is {size} bytes, limit {self.limits.file_bytes}"
                    )
                return root.read_prefix(path, HEAD_BYTES), size
        except SafePathError as exc:
            raise _unsafe(exc) from None
        except FileNotFoundError:
            raise DocumentError("missing", f"{path} does not exist") from None

    def _detect(self, path: str, data: bytes) -> Detected:
        detected = sniff(path, data[:HEAD_BYTES])
        if detected.kind == "zip" and data[:4].startswith(b"PK"):
            archive = open_zip(data, self.limits, Deadline(self.limits.seconds))
            with archive:
                detected = zip_kind(set(archive.namelist()))
            expected = {".docx": "docx", ".xlsx": "xlsx"}.get(extension(path))
            if expected and detected.kind == "zip":
                raise DocumentError(
                    "corrupt", f"{path} is named like a {expected} but the archive has no office parts"
                )
        return detected

    # -- public API -------------------------------------------------------

    def detect(self, path: str) -> dict[str, Any]:
        head, size = self._head(path)
        if head[:2] == b"PK":
            data, _ = self._load(path)
            detected = self._detect(path, data)
        else:
            detected = sniff(path, head)
        return {
            "ok": True,
            "path": path,
            "kind": detected.kind,
            "mime": detected.mime,
            "extension": extension(path),
            "size": size,
            "supported": detected.supported,
            "reason": detected.reason,
        }

    def extract(self, path: str, *, max_chars: int | None = None) -> dict[str, Any]:
        deadline = Deadline(self.limits.seconds)
        data, size = self._load(path)
        detected = self._detect(path, data)
        if not detected.supported:
            raise DocumentError("unsupported", f"{detected.kind}: {detected.reason}")
        parsed = self._parse(detected.kind, path, data, deadline)
        limit = self.limits.text_chars
        if max_chars:
            limit = max(200, min(int(max_chars), limit))
        body, clipped = clip(parsed.pop("text", ""), limit)
        return {
            "ok": True,
            "path": path,
            "kind": detected.kind,
            "mime": detected.mime,
            "size": size,
            "untrusted": True,
            "notice": NOTICE,
            "chars": len(body),
            "truncated": bool(parsed.pop("truncated", False) or clipped),
            "text": wrap_untrusted(body, source=f"{path} ({detected.kind})"),
            "meta": parsed,
        }

    def structure(self, path: str) -> dict[str, Any]:
        deadline = Deadline(self.limits.seconds)
        data, size = self._load(path)
        detected = self._detect(path, data)
        if not detected.supported:
            raise DocumentError("unsupported", f"{detected.kind}: {detected.reason}")
        parsed = self._parse(detected.kind, path, data, deadline)
        parsed.pop("text", None)
        return {
            "ok": True,
            "path": path,
            "kind": detected.kind,
            "mime": detected.mime,
            "size": size,
            "untrusted": True,
            "notice": NOTICE,
            "structure": parsed,
        }

    # -- dispatch ---------------------------------------------------------

    def _parse(self, kind: str, path: str, data: bytes, deadline: Deadline) -> dict[str, Any]:
        limits = self.limits
        if kind == "pdf":
            return pdf_parser.read_pdf(data, limits, deadline)
        if kind == "docx":
            return docx_parser.read_docx(data, limits, deadline)
        if kind == "xlsx":
            return xlsx_parser.read_xlsx(data, limits, deadline)
        if kind in ("csv", "tsv"):
            return tabular.read_tabular(data, suffix=extension(path), limits=limits, deadline=deadline)
        if kind == "txt":
            return plain.read_plain(data, limits, deadline)
        raise DocumentError("unsupported", f"{kind} is not one of {', '.join(SUPPORTED)}")


__all__ = ["DocumentService", "DocumentError", "Limits"]

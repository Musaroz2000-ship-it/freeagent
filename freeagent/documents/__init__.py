"""Read-only analysis of documents inside a project workspace.

Supported: PDF (text layer), DOCX, XLSX, CSV/TSV and plain text. Parsers are
stdlib-only, bounded by :class:`~freeagent.documents.limits.Limits`, and every
path is resolved with :class:`~freeagent.safefs.SafeRoot`. Nothing is executed
and all extracted text is returned as untrusted data.
"""

from __future__ import annotations

from .errors import DocumentError
from .limits import Limits
from .service import DocumentService
from .tools import DOCUMENT_TOOLS, DocumentTools

__all__ = [
    "DOCUMENT_TOOLS",
    "DocumentError",
    "DocumentService",
    "DocumentTools",
    "Limits",
]

"""Which kind of document is this?

Magic bytes win over the extension, because a ``.pdf`` that is really a zip is
more interesting than the name. Only the five supported formats are mapped to a
parser; everything else is reported with a reason instead of guessed.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass

SUPPORTED = ("pdf", "docx", "xlsx", "csv", "tsv", "txt")

MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "tsv": "text/tab-separated-values",
    "txt": "text/plain",
}

TEXT_EXTENSIONS = frozenset(
    {
        ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".ini", ".cfg", ".conf",
        ".yaml", ".yml", ".json", ".xml", ".html", ".htm", ".py", ".js", ".ts",
        ".css", ".sql", ".sh", ".toml", ".env",
    }
)

ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
OLE_MAGIC = b"\xd0\xcf\x11\xe0"


@dataclass(frozen=True)
class Detected:
    kind: str
    mime: str
    reason: str

    @property
    def supported(self) -> bool:
        return self.kind in SUPPORTED


def extension(name: str) -> str:
    return posixpath.splitext(name.rsplit("/", 1)[-1])[1].lower()


BINARY_MAGIC = (b"\x89PNG", b"GIF8", b"\xff\xd8\xff", b"\x7fELF", b"\x1f\x8b", b"BM")


def looks_like_text(sample: bytes, *, allow_legacy: bool = True) -> str | None:
    """Return the encoding that decodes ``sample`` or ``None`` for binary data.

    Legacy single-byte encodings are only tried when asked: any byte string
    decodes as cp1251, so guessing it for an unknown file would call a PNG a
    text file.
    """
    if not sample:
        return "utf-8"
    if sample.startswith(BINARY_MAGIC):
        return None
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    if b"\x00" in sample:
        return None
    control = sum(1 for byte in sample if byte < 9 or 13 < byte < 32 or byte == 127)
    if control > max(2, len(sample) // 100):
        return None
    try:
        sample.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    if not allow_legacy:
        return None
    for encoding in ("cp1251", "latin-1"):
        try:
            sample.decode(encoding)
            return encoding
        except UnicodeDecodeError:
            continue
    return None


def zip_kind(names: set[str]) -> Detected:
    if "word/document.xml" in names:
        return Detected("docx", MIME["docx"], "zip with word/document.xml")
    if "xl/workbook.xml" in names:
        return Detected("xlsx", MIME["xlsx"], "zip with xl/workbook.xml")
    if any(name.startswith("ppt/") for name in names):
        return Detected("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "zip with ppt/")
    return Detected("zip", "application/zip", "zip archive without a supported office document")


def sniff(name: str, head: bytes, *, zip_detected: Detected | None = None) -> Detected:
    """Classify a file from its name, its first bytes and (for zips) its entries."""
    suffix = extension(name)
    if head.startswith(b"%PDF-"):
        return Detected("pdf", MIME["pdf"], "magic %PDF-")
    if head.startswith(ZIP_MAGIC):
        return zip_detected or Detected("zip", "application/zip", "zip archive")
    if head.startswith(OLE_MAGIC):
        return Detected(
            "ole",
            "application/x-ole-storage",
            "legacy binary Office file (.doc/.xls); save it as .docx or .xlsx",
        )
    if suffix == ".pdf":
        return Detected("pdf", MIME["pdf"], "extension .pdf without a %PDF- header")
    if suffix == ".docx":
        return Detected("docx", MIME["docx"], "extension .docx")
    if suffix == ".xlsx":
        return Detected("xlsx", MIME["xlsx"], "extension .xlsx")
    if suffix == ".csv":
        return Detected("csv", MIME["csv"], "extension .csv")
    if suffix == ".tsv":
        return Detected("tsv", MIME["tsv"], "extension .tsv")
    if suffix in TEXT_EXTENSIONS:
        return Detected("txt", MIME["txt"], f"text file ({suffix})")
    encoding = looks_like_text(head, allow_legacy=False)
    if encoding:
        return Detected("txt", MIME["txt"], f"plain text ({encoding})")
    return Detected("binary", "application/octet-stream", "unrecognised binary data")

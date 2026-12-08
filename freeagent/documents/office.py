"""Shared OOXML plumbing: a guarded zip reader and a guarded XML parser.

An office file is a zip of XML. Both layers are attacker-controlled, so the
reader caps entry count, declared size and encryption, and the parser refuses
any document that declares a DTD (entity expansion) before ElementTree sees it.
"""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET

from .errors import DocumentError
from .limits import Deadline, Limits

MAX_XML_BYTES = 8 * 1024 * 1024


def open_zip(data: bytes, limits: Limits, deadline: Deadline) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise DocumentError("corrupt", "not a valid zip archive") from None
    infos = archive.infolist()
    if len(infos) > limits.zip_entries:
        raise DocumentError("too_large", f"{len(infos)} zip entries, limit {limits.zip_entries}")
    total = sum(info.file_size for info in infos)
    if total > limits.zip_bytes:
        raise DocumentError("too_large", f"the archive expands to {total} bytes")
    for info in infos:
        if info.flag_bits & 0x1:
            raise DocumentError("encrypted", f"{info.filename} is encrypted")
    deadline.check("archive")
    return archive


def read_member(archive: zipfile.ZipFile, name: str, *, limit: int = MAX_XML_BYTES) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError:
        raise DocumentError("corrupt", f"the archive has no {name}") from None
    if info.file_size > limit:
        raise DocumentError("too_large", f"{name} is {info.file_size} bytes, limit {limit}")
    with archive.open(info) as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise DocumentError("too_large", f"{name} grew past {limit} bytes")
    return data


def parse_xml(data: bytes, what: str) -> ET.Element:
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise DocumentError("unsafe", f"{what} declares a DTD; refusing to expand entities")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise DocumentError("corrupt", f"{what} is not valid XML: {exc}") from None


def local(tag: str) -> str:
    """Drop the ``{namespace}`` prefix."""
    return tag.rsplit("}", 1)[-1]


def text_of(element: ET.Element) -> str:
    """Concatenate every ``w:t``/``t`` run, honouring tabs and breaks."""
    parts: list[str] = []
    for node in element.iter():
        name = local(node.tag)
        if name == "t" and node.text:
            parts.append(node.text)
        elif name == "tab":
            parts.append("\t")
        elif name in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)

"""DOCX: headings, paragraphs and tables in document order.

Only ``word/document.xml`` is read; headers, footers, comments, macros
(``word/vbaProject.bin``) and embedded objects are never opened.
"""

from __future__ import annotations

from .errors import DocumentError
from .limits import Deadline, Limits, clip
from .office import local, open_zip, parse_xml, read_member, text_of

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HEADING_STYLES = {"title": 1, "subtitle": 2}


def _style(paragraph) -> str:
    node = paragraph.find(f"{W}pPr/{W}pStyle")
    return (node.get(f"{W}val") or "") if node is not None else ""


def _outline_level(paragraph) -> int | None:
    node = paragraph.find(f"{W}pPr/{W}outlineLvl")
    if node is None:
        return None
    try:
        return min(int(node.get(f"{W}val") or 0) + 1, 9)
    except ValueError:
        return None


def _heading_level(style: str, paragraph) -> int | None:
    name = style.strip().lower().replace(" ", "")
    if name in HEADING_STYLES:
        return HEADING_STYLES[name]
    if name.startswith("heading") and name[7:].isdigit():
        return min(max(int(name[7:]), 1), 9)
    return _outline_level(paragraph)


def read_docx(data: bytes, limits: Limits, deadline: Deadline) -> dict:
    archive = open_zip(data, limits, deadline)
    with archive:
        root = parse_xml(read_member(archive, "word/document.xml"), "word/document.xml")

    body = root.find(f"{W}body")
    if body is None:
        raise DocumentError("corrupt", "word/document.xml has no body")

    headings: list[dict] = []
    paragraphs: list[dict] = []
    tables: list[dict] = []
    chunks: list[str] = []

    for child in body:
        deadline.check("document")
        tag = local(child.tag)
        if tag == "p":
            text = text_of(child).strip()
            if not text:
                continue
            style = _style(child)
            level = _heading_level(style, child)
            if level:
                headings.append({"level": level, "text": text[:300]})
            if len(paragraphs) < limits.rows:
                paragraphs.append({"style": style, "text": text[:4000]})
            chunks.append(text)
        elif tag == "tbl":
            if len(tables) >= 50:
                continue
            rows: list[list[str]] = []
            for row in child.findall(f"{W}tr"):
                cells = [text_of(cell).strip()[:2000] for cell in row.findall(f"{W}tc")]
                if cells:
                    rows.append(cells[: limits.columns])
                if len(rows) >= min(limits.rows, 50):
                    break
            if not rows:
                continue
            tables.append(
                {"rows": len(rows), "columns": max(len(row) for row in rows), "cells": rows}
            )
            chunks.append("\n".join("\t".join(row) for row in rows))

    text, truncated = clip("\n\n".join(chunks), limits.text_chars)
    return {
        "text": text,
        "headings": headings[:200],
        "paragraphs": len(paragraphs),
        "tables": tables,
        "table_count": len(tables),
        "truncated": truncated or len(paragraphs) >= limits.rows,
    }

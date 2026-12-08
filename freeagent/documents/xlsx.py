"""XLSX: sheets, dimensions, cell values and formula text.

Formulas are read as text and never evaluated. ``xl/vbaProject.bin`` (macros),
external links and cached pivot data are not opened at all.
"""

from __future__ import annotations

import posixpath
import re

from .errors import DocumentError
from .limits import Deadline, Limits, clip
from .office import local, open_zip, parse_xml, read_member, text_of

S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
CELL_REF = re.compile(r"^([A-Z]{1,3})(\d{1,7})$")


def _column_index(ref: str) -> int:
    match = CELL_REF.match(ref.strip().upper())
    if not match:
        return 0
    index = 0
    for char in match.group(1):
        index = index * 26 + (ord(char) - 64)
    return index


def _shared_strings(archive, deadline: Deadline) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = parse_xml(read_member(archive, "xl/sharedStrings.xml"), "xl/sharedStrings.xml")
    values: list[str] = []
    for item in root:
        if local(item.tag) != "si":
            continue
        values.append(text_of(item)[:4000])
        if len(values) % 500 == 0:
            deadline.check("spreadsheet")
    return values


def _relationships(archive) -> dict[str, str]:
    name = "xl/_rels/workbook.xml.rels"
    if name not in archive.namelist():
        return {}
    root = parse_xml(read_member(archive, name), name)
    targets: dict[str, str] = {}
    for node in root:
        identifier = node.get("Id") or ""
        target = node.get("Target") or ""
        if not identifier or not target:
            continue
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            path = posixpath.normpath(posixpath.join("xl", target))
        targets[identifier] = path
    return targets


def _cell(cell, shared: list[str]) -> tuple[str, str | None]:
    kind = (cell.get("t") or "").strip()
    formula_node = cell.find(f"{S}f")
    formula: str | None = None
    if formula_node is not None:
        formula = (formula_node.text or "").strip() or "<shared formula>"
    value_node = cell.find(f"{S}v")
    raw = value_node.text if value_node is not None and value_node.text else ""
    if kind == "s":
        index = int(raw) if raw.isdigit() else -1
        text = shared[index] if 0 <= index < len(shared) else ""
    elif kind == "inlineStr":
        inline = cell.find(f"{S}is")
        text = text_of(inline) if inline is not None else ""
    elif kind == "b":
        text = "TRUE" if raw == "1" else "FALSE"
    else:
        text = raw
    return text.strip()[:4000], formula


def _sheet_text(name: str, rows: list[dict[int, str]], columns: int) -> str:
    lines = [f"## Sheet: {name}"]
    for row in rows:
        cells = [row.get(column, "") for column in range(1, columns + 1)]
        lines.append("\t".join(cells).rstrip())
    return "\n".join(lines)


def read_xlsx(data: bytes, limits: Limits, deadline: Deadline) -> dict:
    archive = open_zip(data, limits, deadline)
    with archive:
        shared = _shared_strings(archive, deadline)
        targets = _relationships(archive)
        workbook = parse_xml(read_member(archive, "xl/workbook.xml"), "xl/workbook.xml")
        container = workbook.find(f"{S}sheets")
        if container is None:
            raise DocumentError("corrupt", "xl/workbook.xml has no sheets")
        sheets: list[dict] = []
        chunks: list[str] = []
        cells_total = 0
        truncated = False

        for sheet in container.findall(f"{S}sheet"):
            deadline.check("spreadsheet")
            if len(sheets) >= limits.sheets:
                truncated = True
                break
            name = (sheet.get("name") or f"Sheet{len(sheets) + 1}")[:100]
            path = targets.get(sheet.get(f"{REL}id") or "")
            if not path or path not in archive.namelist():
                sheets.append({"name": name, "error": "worksheet part is missing"})
                continue
            root = parse_xml(read_member(archive, path), path)
            dimension_node = root.find(f"{S}dimension")
            dimension = (dimension_node.get("ref") or "") if dimension_node is not None else ""

            rows: list[dict[int, str]] = []
            formulas: list[dict] = []
            widest = 0
            for row in root.iter(f"{S}row"):
                if len(rows) >= limits.rows:
                    truncated = True
                    break
                values: dict[int, str] = {}
                for cell in row.findall(f"{S}c"):
                    cells_total += 1
                    if cells_total > limits.cells:
                        truncated = True
                        break
                    column = _column_index(cell.get("r") or "")
                    if not column:
                        column = len(values) + 1
                    if column > limits.columns:
                        continue
                    text, formula = _cell(cell, shared)
                    if formula is not None and len(formulas) < 200:
                        formulas.append({"cell": cell.get("r") or f"{column}", "formula": formula[:500]})
                    if text or formula is not None:
                        values[column] = text if text or formula is None else f"={formula}"
                        widest = max(widest, column)
                if values:
                    rows.append(values)
                if cells_total > limits.cells:
                    break
            columns = max(widest, 1)
            sheets.append(
                {
                    "name": name,
                    "dimension": dimension,
                    "rows": len(rows),
                    "columns": columns,
                    "formulas": formulas,
                    "formula_count": len(formulas),
                }
            )
            chunks.append(_sheet_text(name, rows, min(columns, limits.columns)))
            if cells_total > limits.cells:
                break

    text, clipped = clip("\n\n".join(chunks), limits.text_chars)
    return {
        "text": text,
        "sheets": sheets,
        "sheet_count": len(sheets),
        "truncated": truncated or clipped,
    }

"""Builders for small, real documents used by the document tests.

Everything is generated in memory: no binary fixtures in the repository, and
each builder can produce a deliberately broken variant.
"""

from __future__ import annotations

import io
import zipfile
import zlib


def _pdf_object(number: int, body: bytes) -> bytes:
    return b"%d 0 obj\n" % number + body + b"\nendobj\n"


def make_pdf(pages: list[list[str]], *, compress: bool = False, table: bool = False) -> bytes:
    """A PDF whose pages hold ``pages[i]`` as one text line each.

    With ``table=True`` the first page also gets three columns of numbers.
    """
    objects: dict[int, bytes] = {}
    page_numbers = []
    next_number = 3
    for index, lines in enumerate(pages):
        page_number = next_number
        content_number = next_number + 1
        next_number += 2
        commands = [b"BT /F1 12 Tf 14 TL 72 720 Td"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(b"(" + escaped.encode("latin-1", "replace") + b") Tj T*")
        commands.append(b"ET")
        if table and index == 0:
            rows = [("Item", "Qty", "Price"), ("Widget", "2", "10.50"), ("Gadget", "1", "7.25")]
            for row_index, row in enumerate(rows):
                y = 640 - row_index * 16
                for column, value in enumerate(row):
                    x = 72 + column * 110
                    commands.append(
                        b"BT /F1 10 Tf 1 0 0 1 %d %d Tm (%s) Tj ET"
                        % (x, y, value.encode("latin-1"))
                    )
        stream = b"\n".join(commands)
        if compress:
            stream = zlib.compress(stream)
            dictionary = b"<< /Length %d /Filter /FlateDecode >>" % len(stream)
        else:
            dictionary = b"<< /Length %d >>" % len(stream)
        objects[content_number] = dictionary + b"\nstream\n" + stream + b"\nendstream"
        objects[page_number] = (
            b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R /MediaBox [0 0 612 792] >>"
            % content_number
        )
        page_numbers.append(page_number)

    kids = b" ".join(b"%d 0 R" % number for number in page_numbers)
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_numbers))

    out = bytearray(b"%PDF-1.4\n")
    for number in sorted(objects):
        out += _pdf_object(number, objects[number])
    out += b"trailer\n<< /Root 1 0 R /Size %d >>\n%%%%EOF\n" % (max(objects) + 1)
    return bytes(out)


def make_zip(files: dict[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


DOCX_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)

DOCX_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    "</Relationships>"
)


def _w_paragraph(text: str, style: str = "") -> str:
    style_xml = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{style_xml}<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def make_docx(
    *,
    paragraphs: list[tuple[str, str]] | None = None,
    table: list[list[str]] | None = None,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    """``paragraphs`` is a list of ``(style, text)`` pairs."""
    body = "".join(_w_paragraph(text, style) for style, text in (paragraphs or []))
    if table:
        rows = "".join(
            "<w:tr>"
            + "".join(f"<w:tc>{_w_paragraph(cell)}</w:tc>" for cell in row)
            + "</w:tr>"
            for row in table
        )
        body += f"<w:tbl>{rows}</w:tbl>"
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    files = {
        "[Content_Types].xml": DOCX_CONTENT_TYPES.encode(),
        "_rels/.rels": DOCX_RELS.encode(),
        "word/document.xml": document.encode(),
    }
    files.update(extra or {})
    return make_zip(files)


XLSX_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    "</Types>"
)


def make_xlsx(sheets: list[dict]) -> bytes:
    """Each sheet: ``{"name": str, "rows": [[cell, ...], ...]}``.

    A cell that starts with ``=`` becomes a formula with a cached value of 1.
    """
    shared: list[str] = []
    index: dict[str, int] = {}

    def shared_id(value: str) -> int:
        if value not in index:
            index[value] = len(shared)
            shared.append(value)
        return index[value]

    files: dict[str, bytes] = {"[Content_Types].xml": XLSX_CONTENT_TYPES.encode()}
    workbook_sheets = []
    relationships = []
    for number, sheet in enumerate(sheets, start=1):
        name = sheet["name"]
        rows_xml = []
        for row_number, row in enumerate(sheet["rows"], start=1):
            cells = []
            for column_number, value in enumerate(row, start=1):
                ref = f"{chr(64 + column_number)}{row_number}"
                if isinstance(value, str) and value.startswith("="):
                    cells.append(f'<c r="{ref}"><f>{value[1:]}</f><v>1</v></c>')
                elif isinstance(value, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                elif value == "":
                    continue
                else:
                    cells.append(f'<c r="{ref}" t="s"><v>{shared_id(value)}</v></c>')
            rows_xml.append(f'<row r="{row_number}">' + "".join(cells) + "</row>")
        dimension = f"A1:{chr(64 + max(len(r) for r in sheet['rows']))}{len(sheet['rows'])}"
        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<dimension ref="{dimension}"/><sheetData>{"".join(rows_xml)}</sheetData></worksheet>'
        )
        files[f"xl/worksheets/sheet{number}.xml"] = sheet_xml.encode()
        workbook_sheets.append(f'<sheet name="{name}" sheetId="{number}" r:id="rId{number}"/>')
        relationships.append(
            f'<Relationship Id="rId{number}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{number}.xml"/>'
        )

    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{''.join(workbook_sheets)}</sheets></workbook>"
    )
    files["xl/workbook.xml"] = workbook.encode()
    files["xl/_rels/workbook.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(relationships)
        + "</Relationships>"
    ).encode()
    strings = "".join(f"<si><t>{value}</t></si>" for value in shared)
    files["xl/sharedStrings.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{strings}</sst>"
    ).encode()
    return make_zip(files)

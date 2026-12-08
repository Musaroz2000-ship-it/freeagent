"""DOCX and XLSX: structure, formulas, macros and hostile archives."""

from __future__ import annotations

import json

import pytest

from freeagent.documents.docx import read_docx
from freeagent.documents.errors import DocumentError
from freeagent.documents.limits import Deadline, Limits
from freeagent.documents.service import DocumentService
from freeagent.documents.xlsx import read_xlsx
from tests.document_fixtures import make_docx, make_xlsx, make_zip


@pytest.fixture()
def service(tmp_path) -> DocumentService:
    return DocumentService(tmp_path)


def write(tmp_path, name: str, data: bytes):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def mark_encrypted(data: bytes) -> bytes:
    """Set the "encrypted" flag in every central-directory entry."""
    out = bytearray(data)
    index = 0
    while True:
        index = out.find(b"PK\x01\x02", index)
        if index < 0:
            return bytes(out)
        out[index + 8] |= 1
        index += 4


# -- DOCX -----------------------------------------------------------------


def test_docx_headings_paragraphs_and_tables(tmp_path, service) -> None:
    write(
        tmp_path,
        "plan.docx",
        make_docx(
            paragraphs=[("Heading1", "Overview"), ("", "First paragraph."), ("Heading2", "Details")],
            table=[["Name", "Qty"], ["Widget", "2"]],
        ),
    )
    out = service.extract("plan.docx")
    assert out["kind"] == "docx"
    assert [heading["text"] for heading in out["meta"]["headings"]] == ["Overview", "Details"]
    assert [heading["level"] for heading in out["meta"]["headings"]] == [1, 2]
    assert out["meta"]["table_count"] == 1
    assert out["meta"]["tables"][0]["cells"] == [["Name", "Qty"], ["Widget", "2"]]
    assert "First paragraph." in out["text"]
    assert "Widget" in out["text"]


def test_docx_outline_levels_are_headings(tmp_path, service) -> None:
    document = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:r><w:t>Deep</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )
    write(tmp_path, "outline.docx", make_zip({
        "word/document.xml": document.encode(),
        "[Content_Types].xml": b"<Types/>",
    }))
    out = service.extract("outline.docx")
    assert out["meta"]["headings"] == [{"level": 2, "text": "Deep"}]


def test_docx_macros_are_never_opened(tmp_path, service) -> None:
    marker = b"MACRO-SECRET-PAYLOAD"
    write(
        tmp_path,
        "macro.docx",
        make_docx(
            paragraphs=[("", "Visible text")],
            extra={"word/vbaProject.bin": marker, "word/embeddings/object1.bin": marker},
        ),
    )
    out = service.extract("macro.docx")
    assert "Visible text" in out["text"]
    assert "MACRO-SECRET-PAYLOAD" not in json.dumps(out, ensure_ascii=False)


def test_docx_without_document_xml_is_corrupt(tmp_path, service) -> None:
    write(tmp_path, "empty.docx", make_zip({"[Content_Types].xml": b"<Types/>"}))
    with pytest.raises(DocumentError) as caught:
        service.extract("empty.docx")
    assert caught.value.code == "corrupt"


def test_docx_with_a_doctype_is_refused(tmp_path, service) -> None:
    document = (
        '<?xml version="1.0"?><!DOCTYPE w:document [<!ENTITY boom "boom">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&boom;</w:t></w:r></w:p></w:body></w:document>"
    )
    write(tmp_path, "entity.docx", make_zip({"word/document.xml": document.encode()}))
    with pytest.raises(DocumentError) as caught:
        service.extract("entity.docx")
    assert caught.value.code == "unsafe"


def test_docx_with_invalid_xml_is_corrupt(tmp_path, service) -> None:
    write(tmp_path, "broken.docx", make_zip({"word/document.xml": b"<w:document><unclosed>"}))
    with pytest.raises(DocumentError) as caught:
        service.extract("broken.docx")
    assert caught.value.code == "corrupt"


def test_docx_with_an_encrypted_entry_is_refused(tmp_path, service) -> None:
    data = mark_encrypted(make_docx(paragraphs=[("", "hi")]))
    write(tmp_path, "locked.docx", data)
    with pytest.raises(DocumentError) as caught:
        service.extract("locked.docx")
    assert caught.value.code == "encrypted"


def test_docx_archive_budget_is_enforced(tmp_path) -> None:
    data = make_docx(paragraphs=[("", "x" * 5000)])
    with pytest.raises(DocumentError) as caught:
        read_docx(data, Limits(zip_bytes=1000), Deadline(5))
    assert caught.value.code == "too_large"


def test_docx_entry_count_is_enforced() -> None:
    data = make_zip({"word/document.xml": b"<w:document/>", **{f"f{i}": b"x" for i in range(20)}})
    with pytest.raises(DocumentError) as caught:
        read_docx(data, Limits(zip_entries=5), Deadline(5))
    assert caught.value.code == "too_large"


# -- XLSX -----------------------------------------------------------------


def test_xlsx_sheets_values_and_formulas(tmp_path, service) -> None:
    write(
        tmp_path,
        "book.xlsx",
        make_xlsx([
            {"name": "Sales", "rows": [["Item", "Qty", "Total"], ["Widget", 2, "=SUM(B2:B2)"]]},
            {"name": "Costs", "rows": [["Item", "Cost"], ["Widget", 3.5]]},
        ]),
    )
    out = service.extract("book.xlsx")
    assert out["meta"]["sheet_count"] == 2
    sheets = out["meta"]["sheets"]
    assert [sheet["name"] for sheet in sheets] == ["Sales", "Costs"]
    assert sheets[0]["dimension"] == "A1:C2"
    assert sheets[0]["rows"] == 2
    assert sheets[0]["columns"] == 3
    assert sheets[0]["formulas"] == [{"cell": "C2", "formula": "SUM(B2:B2)"}]
    assert "## Sheet: Sales" in out["text"]
    assert "Widget" in out["text"]
    assert "Costs" in out["text"]


def test_xlsx_inline_strings_booleans_and_errors(tmp_path, service) -> None:
    sheet = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Inline</t></is></c>'
        '<c r="B1" t="b"><v>1</v></c><c r="C1" t="e"><v>#DIV/0!</v></c></row>'
        "</sheetData></worksheet>"
    )
    workbook = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Odd" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    write(tmp_path, "odd.xlsx", make_zip({
        "xl/workbook.xml": workbook.encode(),
        "xl/_rels/workbook.xml.rels": rels.encode(),
        "xl/worksheets/sheet1.xml": sheet.encode(),
    }))
    out = service.extract("odd.xlsx")
    assert "Inline" in out["text"]
    assert "TRUE" in out["text"]
    assert "#DIV/0!" in out["text"]


def test_xlsx_shared_formula_follower_is_marked(tmp_path, service) -> None:
    sheet = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><f t="shared" si="0" ref="B1:B2">A1*2</f><v>2</v></c></row>'
        '<row r="2"><c r="A2"><v>2</v></c><c r="B2"><f t="shared" si="0"/><v>4</v></c></row>'
        "</sheetData></worksheet>"
    )
    workbook = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    write(tmp_path, "shared.xlsx", make_zip({
        "xl/workbook.xml": workbook.encode(),
        "xl/_rels/workbook.xml.rels": rels.encode(),
        "xl/worksheets/sheet1.xml": sheet.encode(),
    }))
    formulas = service.structure("shared.xlsx")["structure"]["sheets"][0]["formulas"]
    assert formulas == [
        {"cell": "B1", "formula": "A1*2"},
        {"cell": "B2", "formula": "<shared formula>"},
    ]


def test_xlsx_missing_worksheet_part_is_reported(tmp_path, service) -> None:
    workbook = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Ghost" sheetId="1" r:id="rId9"/></sheets></workbook>'
    )
    write(tmp_path, "ghost.xlsx", make_zip({"xl/workbook.xml": workbook.encode()}))
    sheets = service.structure("ghost.xlsx")["structure"]["sheets"]
    assert sheets == [{"name": "Ghost", "error": "worksheet part is missing"}]


def test_xlsx_without_workbook_is_corrupt(tmp_path, service) -> None:
    write(tmp_path, "nobook.xlsx", make_zip({"xl/worksheets/sheet1.xml": b"<worksheet/>"}))
    with pytest.raises(DocumentError) as caught:
        service.extract("nobook.xlsx")
    assert caught.value.code == "corrupt"


def test_xlsx_cell_budget_truncates(tmp_path, service) -> None:
    rows = [[f"r{index}c{column}" for column in range(5)] for index in range(20)]
    write(tmp_path, "wide.xlsx", make_xlsx([{"name": "S", "rows": rows}]))
    limited = DocumentService(tmp_path, Limits(cells=10))
    out = limited.extract("wide.xlsx")
    assert out["truncated"] is True


def test_xlsx_sheet_budget_truncates(tmp_path, service) -> None:
    write(tmp_path, "many.xlsx", make_xlsx([
        {"name": f"S{index}", "rows": [["x"]]} for index in range(4)
    ]))
    limited = DocumentService(tmp_path, Limits(sheets=2))
    out = limited.extract("many.xlsx")
    assert out["meta"]["sheet_count"] == 2
    assert out["truncated"] is True


def test_xlsx_with_a_doctype_is_refused() -> None:
    sheet = b'<?xml version="1.0"?><!DOCTYPE x><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>'
    workbook = (
        b'<?xml version="1.0"?>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        b'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        b'<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        b'<?xml version="1.0"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    )
    data = make_zip({
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": rels,
        "xl/worksheets/sheet1.xml": sheet,
    })
    with pytest.raises(DocumentError) as caught:
        read_xlsx(data, Limits(), Deadline(5))
    assert caught.value.code == "unsafe"

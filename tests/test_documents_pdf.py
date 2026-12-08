"""PDF: pages, text operators, tables, compression and failure modes."""

from __future__ import annotations

import pytest

from freeagent.documents.errors import DocumentError
from freeagent.documents.limits import Deadline, Limits
from freeagent.documents.pdf import read_pdf
from freeagent.documents.service import DocumentService
from tests.document_fixtures import make_pdf


@pytest.fixture()
def service(tmp_path) -> DocumentService:
    return DocumentService(tmp_path)


def write(tmp_path, name: str, data: bytes):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def raw_pdf(streams: list[bytes], *, extra: bytes = b"", filters: str = "") -> bytes:
    """A minimal PDF whose pages contain exactly ``streams``."""
    objects: dict[int, bytes] = {}
    kids = []
    number = 3
    for stream in streams:
        dictionary = b"<< /Length %d %s>>" % (len(stream), filters.encode())
        objects[number] = dictionary + b"\nstream\n" + stream + b"\nendstream"
        objects[number + 1] = (
            b"<< /Type /Page /Parent 2 0 R /Contents %d 0 R /MediaBox [0 0 612 792] >>"
            % number
        )
        kids.append(number + 1)
        number += 2
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = (
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % kid for kid in kids), len(kids))
    )
    out = bytearray(b"%PDF-1.4\n")
    for key in sorted(objects):
        out += b"%d 0 obj\n" % key + objects[key] + b"\nendobj\n"
    out += b"trailer\n<< /Root 1 0 R" + extra + b" >>\n%%EOF\n"
    return bytes(out)


# -- text extraction ------------------------------------------------------


def test_multiple_pages_keep_their_text(tmp_path, service) -> None:
    write(tmp_path, "doc.pdf", make_pdf([["First page line one", "line two"], ["Second page"], ["Third page"]]))
    out = service.extract("doc.pdf")
    assert out["meta"]["page_count"] == 3
    assert "[page 1]" in out["text"]
    assert "First page line one" in out["text"]
    assert "Third page" in out["text"]
    assert out["meta"]["has_text_layer"] is True


def test_flate_compressed_streams_are_decoded(tmp_path, service) -> None:
    write(tmp_path, "z.pdf", make_pdf([["Compressed text"]], compress=True))
    out = service.extract("z.pdf")
    assert "Compressed text" in out["text"]
    assert out["meta"]["skipped_filters"] == []


def test_tables_come_from_column_positions(tmp_path, service) -> None:
    write(tmp_path, "table.pdf", make_pdf([["Report"]], table=True))
    structure = service.structure("table.pdf")["structure"]
    assert structure["table_count"] == 1
    table = structure["tables"][0]
    assert table["page"] == 1
    assert table["rows"][0] == ["Item", "Qty", "Price"]
    assert table["rows"][1] == ["Widget", "2", "10.50"]
    assert "Widget" in service.extract("table.pdf")["text"]


def test_text_operators_quotes_and_kerning(tmp_path) -> None:
    content = (
        b"BT /F1 12 Tf 14 TL 72 700 Td (Line one) Tj T* (Line two) Tj "
        b"(Line three) ' [(Hello) -400 (World)] TJ ET"
    )
    result = read_pdf(raw_pdf([content]), Limits(), Deadline(5))
    text = result["text"]
    assert "Line one" in text
    assert "Line two" in text
    assert "Line three" in text
    assert "Hello World" in text


def test_hex_strings_and_escapes(tmp_path) -> None:
    content = b"BT /F1 12 Tf 72 700 Td <48656C6C6F> Tj (a\\(b\\)c \\101) Tj ET"
    result = read_pdf(raw_pdf([content]), Limits(), Deadline(5))
    assert "Hello" in result["text"]
    assert "a(b)c A" in result["text"]


def test_a_page_without_text_reports_no_text_layer(tmp_path, service) -> None:
    write(tmp_path, "scan.pdf", raw_pdf([b"0 0 1 rg 10 10 100 100 re f"]))
    out = service.extract("scan.pdf")
    assert out["meta"]["has_text_layer"] is False
    assert out["meta"]["page_count"] == 1


def test_an_unsupported_filter_is_reported(tmp_path, service) -> None:
    write(tmp_path, "odd.pdf", raw_pdf([b"garbage"], filters="/Filter /RunLengthDecode "))
    out = service.extract("odd.pdf")
    assert out["meta"]["skipped_filters"] == ["RunLengthDecode"]
    assert out["meta"]["has_text_layer"] is False


# -- limits and failures --------------------------------------------------


def test_page_budget_truncates(tmp_path, service) -> None:
    write(tmp_path, "many.pdf", make_pdf([["one"], ["two"], ["three"]]))
    limited = DocumentService(tmp_path, Limits(pages=1))
    out = limited.extract("many.pdf")
    assert out["meta"]["page_count"] == 1
    assert out["truncated"] is True


def test_character_budget_truncates(tmp_path, service) -> None:
    write(tmp_path, "long.pdf", make_pdf([["x" * 400]]))
    out = service.extract("long.pdf", max_chars=300)
    assert out["truncated"] is True
    assert out["chars"] == 300


def test_encrypted_pdfs_are_refused(tmp_path, service) -> None:
    write(tmp_path, "locked.pdf", raw_pdf([b"BT ET"], extra=b" /Encrypt 9 0 R"))
    with pytest.raises(DocumentError) as caught:
        service.extract("locked.pdf")
    assert caught.value.code == "encrypted"


def test_truncated_pdf_is_corrupt(tmp_path, service) -> None:
    write(tmp_path, "cut.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\n")
    with pytest.raises(DocumentError) as caught:
        service.extract("cut.pdf")
    assert caught.value.code == "corrupt"


def test_a_pdf_without_the_header_is_corrupt(tmp_path, service) -> None:
    write(tmp_path, "fake.pdf", b"just some text\n")
    with pytest.raises(DocumentError) as caught:
        service.extract("fake.pdf")
    assert caught.value.code == "corrupt"


def test_a_spent_deadline_stops_the_reader() -> None:
    deadline = Deadline(0.5)
    deadline._started -= 10
    with pytest.raises(DocumentError) as caught:
        read_pdf(make_pdf([["one"], ["two"]]), Limits(), deadline)
    assert caught.value.code == "timeout"

"""Detection and the text formats: CSV, TSV and plain text."""

from __future__ import annotations

import pytest

from freeagent.documents.detect import looks_like_text, sniff
from freeagent.documents.errors import DocumentError
from freeagent.documents.limits import Deadline, Limits
from freeagent.documents.service import DocumentService
from freeagent.documents.tabular import read_tabular
from tests.document_fixtures import make_docx, make_pdf, make_xlsx, make_zip


@pytest.fixture()
def service(tmp_path) -> DocumentService:
    return DocumentService(tmp_path)


def write(tmp_path, name: str, data: bytes):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# -- detection ------------------------------------------------------------


def test_magic_bytes_win_over_the_extension(tmp_path, service) -> None:
    write(tmp_path, "really-a.pdf", make_docx(paragraphs=[("", "hi")]))
    assert service.detect("really-a.pdf")["kind"] == "docx"


def test_every_supported_format_is_recognised(tmp_path, service) -> None:
    write(tmp_path, "a.pdf", make_pdf([["x"]]))
    write(tmp_path, "a.docx", make_docx(paragraphs=[("", "x")]))
    write(tmp_path, "a.xlsx", make_xlsx([{"name": "S", "rows": [["x"]]}]))
    write(tmp_path, "a.csv", b"a,b\n1,2\n")
    write(tmp_path, "a.tsv", b"a\tb\n1\t2\n")
    write(tmp_path, "a.txt", b"hello\n")
    kinds = {name: service.detect(name)["kind"] for name in ("a.pdf", "a.docx", "a.xlsx", "a.csv", "a.tsv", "a.txt")}
    assert kinds == {"a.pdf": "pdf", "a.docx": "docx", "a.xlsx": "xlsx", "a.csv": "csv", "a.tsv": "tsv", "a.txt": "txt"}
    assert all(service.detect(name)["supported"] for name in kinds)


def test_legacy_office_files_are_refused_with_a_reason(tmp_path, service) -> None:
    write(tmp_path, "old.doc", b"\xd0\xcf\x11\xe0" + b"\x00" * 64)
    detected = service.detect("old.doc")
    assert detected["kind"] == "ole"
    assert detected["supported"] is False
    assert ".docx" in detected["reason"]


def test_a_zip_that_is_not_an_office_file_is_unsupported(tmp_path, service) -> None:
    write(tmp_path, "bundle.zip", make_zip({"notes.txt": b"hi"}))
    detected = service.detect("bundle.zip")
    assert detected["kind"] == "zip"
    assert detected["supported"] is False


def test_a_broken_zip_is_corrupt_not_a_document(tmp_path, service) -> None:
    write(tmp_path, "broken.docx", b"PK\x03\x04" + b"\x00" * 64)
    with pytest.raises(DocumentError) as caught:
        service.detect("broken.docx")
    assert caught.value.code == "corrupt"


def test_binary_data_is_not_guessed_as_text() -> None:
    assert looks_like_text(b"\x00\x01\x02binary") is None
    assert looks_like_text(b"plain ascii") == "utf-8"
    assert looks_like_text("привет".encode("cp1251")) == "cp1251"
    assert looks_like_text(b"\xef\xbb\xbfbom") == "utf-8-sig"


def test_unknown_binary_extension_is_reported() -> None:
    assert sniff("image.png", b"\x89PNG\r\n\x1a\n").supported is False


# -- CSV and TSV ----------------------------------------------------------


def test_csv_semicolon_and_cp1251(tmp_path, service) -> None:
    write(tmp_path, "sales.csv", "Название;Количество\nВиджет;2\nГаджет;1\n".encode("cp1251"))
    out = service.extract("sales.csv")
    assert out["kind"] == "csv"
    assert out["meta"]["encoding"] == "cp1251"
    assert out["meta"]["delimiter"] == ";"
    assert out["meta"]["has_header"] is True
    assert out["meta"]["headers"] == ["Название", "Количество"]
    assert out["meta"]["rows"] == 2
    assert "Виджет" in out["text"]


def test_csv_utf8_bom_is_stripped(tmp_path, service) -> None:
    write(tmp_path, "bom.csv", "\ufeffname,value\nalpha,1\n".encode("utf-8"))
    out = service.extract("bom.csv")
    assert out["meta"]["encoding"] == "utf-8-sig"
    assert out["meta"]["headers"] == ["name", "value"]


def test_csv_quoted_newlines_stay_in_one_row(tmp_path, service) -> None:
    write(tmp_path, "notes.csv", b'title,note\n"two\nlines",ok\n')
    out = service.extract("notes.csv")
    assert out["meta"]["rows"] == 1
    assert "two\nlines" in out["text"]


def test_csv_without_a_header_reports_the_first_row_as_data(tmp_path, service) -> None:
    write(tmp_path, "plain.csv", b"1,2\n3,4\n")
    out = service.extract("plain.csv")
    assert out["meta"]["has_header"] is False
    assert out["meta"]["headers"] == []
    assert out["meta"]["rows"] == 2


def test_tsv_always_uses_tabs(tmp_path, service) -> None:
    write(tmp_path, "data.tsv", b"name\tqty\nwidget\t2\n")
    out = service.extract("data.tsv")
    assert out["meta"]["delimiter"] == "\t"
    assert out["meta"]["headers"] == ["name", "qty"]


def test_csv_row_budget_is_enforced(tmp_path) -> None:
    body = "a,b\n" + "".join(f"{index},{index}\n" for index in range(50))
    limits = Limits(rows=10)
    result = read_tabular(body.encode(), suffix=".csv", limits=limits, deadline=Deadline(5))
    assert result["rows"] == 10
    assert result["truncated"] is True


def test_csv_column_budget_is_enforced(tmp_path) -> None:
    body = "a,b,c,d\n" + ",".join("x" for _ in range(4)) + "\n"
    result = read_tabular(body.encode(), suffix=".csv", limits=Limits(columns=2), deadline=Deadline(5))
    assert result["columns"] == 2


def test_csv_with_nul_bytes_is_refused(tmp_path, service) -> None:
    write(tmp_path, "bad.csv", b"a,b\n\x00,2\n")
    with pytest.raises(DocumentError) as caught:
        service.extract("bad.csv")
    assert caught.value.code == "unsupported"


# -- plain text -----------------------------------------------------------


def test_text_encodings_round_trip(tmp_path, service) -> None:
    write(tmp_path, "ru.txt", "Привет\nмир\n".encode("cp1251"))
    out = service.extract("ru.txt")
    assert out["meta"]["encoding"] == "cp1251"
    assert "Привет" in out["text"]
    assert out["meta"]["lines"] == 2


def test_utf16_text_is_decoded(tmp_path, service) -> None:
    write(tmp_path, "wide.txt", "hello\nworld\n".encode("utf-16"))
    out = service.extract("wide.txt")
    assert out["meta"]["encoding"] == "utf-16"
    assert "hello" in out["text"]


def test_text_is_clipped_to_the_character_budget(tmp_path, service) -> None:
    write(tmp_path, "long.txt", ("x" * 5000).encode())
    out = service.extract("long.txt", max_chars=300)
    assert out["chars"] == 300
    assert out["truncated"] is True


def test_markdown_and_json_are_treated_as_text(tmp_path, service) -> None:
    write(tmp_path, "readme.md", b"# Title\n")
    write(tmp_path, "data.json", b'{"a": 1}')
    assert service.detect("readme.md")["kind"] == "txt"
    assert service.detect("data.json")["kind"] == "txt"

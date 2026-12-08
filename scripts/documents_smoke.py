#!/usr/bin/env python3
"""Live smoke test for document analysis inside an E2B sandbox.

Creates a throwaway sandbox, uploads the ``freeagent.documents`` package and one
small file of each supported format, runs the real parsers there and prints a
JSON report. It makes no model requests, touches no user project and deletes
the sandbox afterwards.

    E2B_API_KEY=... python scripts/documents_smoke.py
    E2B_API_KEY=... python scripts/documents_smoke.py --keep

Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from freeagent.cloud.service import CloudService, CloudServiceConfig  # noqa: E402
from tests.document_fixtures import make_docx, make_pdf, make_xlsx  # noqa: E402

APP = "/home/user/app"

RUNNER = r'''
import json
from freeagent.documents import DocumentService

service = DocumentService("/home/user/app/docs")
report = {}
for name in ("report.pdf", "plan.docx", "book.xlsx", "sales.csv", "notes.txt"):
    detected = service.detect(name)
    extracted = service.extract(name)
    structure = service.structure(name)
    report[name] = {
        "kind": detected["kind"],
        "mime": detected["mime"],
        "chars": extracted["chars"],
        "untrusted": extracted["untrusted"],
        "wrapped": extracted["text"].startswith("<<<BEGIN UNTRUSTED DOCUMENT DATA>>>"),
        "meta": extracted["meta"],
        "structure": structure["structure"],
        "text": extracted["text"].split("---\n", 1)[1][:400],
    }
for bad in ("../secrets.txt", "/etc/passwd", "~/.ssh/id_rsa"):
    try:
        service.extract(bad)
    except Exception as exc:
        report.setdefault("refused", {})[bad] = getattr(exc, "code", type(exc).__name__)
    else:
        report.setdefault("refused", {})[bad] = "READ!"
print("RESULT:" + json.dumps(report, ensure_ascii=False))
'''


def documents() -> dict[str, bytes]:
    return {
        "report.pdf": make_pdf(
            [["Quarterly report", "Revenue grew by 12%"], ["Second page", "Thanks"]], table=True
        ),
        "plan.docx": make_docx(
            paragraphs=[("Heading1", "Overview"), ("", "Body text"), ("Heading2", "Details")],
            table=[["Name", "Qty"], ["Widget", "2"]],
        ),
        "book.xlsx": make_xlsx(
            [{"name": "Sales", "rows": [["Item", "Qty", "Total"], ["Widget", 2, "=SUM(B2:B2)"]]}]
        ),
        "sales.csv": "Название;Количество;Цена\nВиджет;2;10,50\n".encode("cp1251"),
        "notes.txt": "Заметка\nвторая строка\n".encode("utf-8"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="keep the sandbox for debugging")
    args = parser.parse_args()

    if not os.getenv("E2B_API_KEY"):
        print("E2B_API_KEY is not set", file=sys.stderr)
        return 2
    os.environ.setdefault("FREEAGENT_CLOUD_BACKEND", "e2b")

    workspace = Path(tempfile.mkdtemp(prefix="freeagent-documents-"))
    service = CloudService(workspace / "data", config=CloudServiceConfig.from_env())
    computer = service.for_project("documents-smoke", workspace / "project")
    report: dict[str, Any] = {}
    failures: list[str] = []

    def check(name: str, call: Callable[[], Any]) -> None:
        started = time.time()
        try:
            report[name] = {"ok": True, "value": call(), "seconds": round(time.time() - started, 2)}
        except Exception as exc:  # noqa: BLE001 - the report needs every failure
            report[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            failures.append(name)

    package = Path(__file__).resolve().parents[1] / "freeagent"

    def upload() -> dict:
        computer.exec(f"mkdir -p {APP}/docs {APP}/freeagent/documents", timeout_seconds=120)
        for name, data in documents().items():
            computer.write_file(f"{APP}/docs/{name}", data)
        files = ["__init__.py", "safefs.py"] + [
            f"documents/{path.name}" for path in sorted((package / "documents").glob("*.py"))
        ]
        for relative in files:
            computer.write_file(f"{APP}/freeagent/{relative}", (package / relative).read_bytes())
        computer.write_file(f"{APP}/run_docs.py", RUNNER)
        listed = computer.list_files(f"{APP}/docs")
        names = sorted(Path(str(item.get("path") or item.get("name"))).name for item in listed)
        return {"files": names, "modules": len(files)}

    def analyse() -> dict:
        result = computer.exec(f"cd {APP} && python3 run_docs.py", timeout_seconds=180)
        if result.exit_code != 0:
            raise AssertionError(f"runner failed: {result.stderr[-800:]}")
        line = next(
            (row for row in (result.stdout or "").splitlines() if row.startswith("RESULT:")), None
        )
        if not line:
            raise AssertionError(f"no RESULT line in {result.stdout[-500:]}")
        data = json.loads(line[len("RESULT:") :])

        assert data["report.pdf"]["kind"] == "pdf", data["report.pdf"]
        assert data["report.pdf"]["meta"]["page_count"] == 2, data["report.pdf"]["meta"]
        assert "Widget" in data["report.pdf"]["text"], data["report.pdf"]["text"]
        assert data["plan.docx"]["kind"] == "docx", data["plan.docx"]
        assert data["plan.docx"]["structure"]["headings"][0]["text"] == "Overview"
        assert data["book.xlsx"]["structure"]["sheets"][0]["formulas"] == [
            {"cell": "C2", "formula": "SUM(B2:B2)"}
        ], data["book.xlsx"]["structure"]
        assert data["sales.csv"]["meta"]["encoding"] == "cp1251", data["sales.csv"]["meta"]
        assert data["sales.csv"]["meta"]["delimiter"] == ";"
        assert data["sales.csv"]["meta"]["headers"][0] == "Название"
        assert data["notes.txt"]["meta"]["encoding"] == "utf-8"
        assert all(data[name]["wrapped"] for name in documents()), "a result was not wrapped"
        assert all(data[name]["untrusted"] for name in documents())
        assert data["refused"] == {
            "../secrets.txt": "unsafe",
            "/etc/passwd": "unsafe",
            "~/.ssh/id_rsa": "unsafe",
        }, data["refused"]
        return {
            "kinds": {name: data[name]["kind"] for name in documents()},
            "pdf_pages": data["report.pdf"]["meta"]["page_count"],
            "pdf_tables": data["report.pdf"]["meta"]["table_count"],
            "docx_headings": [item["text"] for item in data["plan.docx"]["structure"]["headings"]],
            "xlsx_sheets": [item["name"] for item in data["book.xlsx"]["structure"]["sheets"]],
            "xlsx_formulas": data["book.xlsx"]["structure"]["sheets"][0]["formula_count"],
            "csv": {
                "encoding": data["sales.csv"]["meta"]["encoding"],
                "delimiter": data["sales.csv"]["meta"]["delimiter"],
                "headers": data["sales.csv"]["meta"]["headers"],
            },
            "txt_lines": data["notes.txt"]["meta"]["lines"],
            "untrusted_wrapped": True,
            "refused": data["refused"],
        }

    try:
        check("upload", upload)
        check("analyse", analyse)
    finally:
        try:
            if not args.keep:
                computer.delete()
                report["cleanup"] = {"ok": True, "sandbox_deleted": True}
            else:
                report["cleanup"] = {"ok": True, "kept": computer.status().get("sandbox_id")}
        except Exception as exc:  # noqa: BLE001
            report["cleanup"] = {"ok": False, "error": str(exc)}

    print(json.dumps(report, indent=2, ensure_ascii=False))
    if failures:
        print(f"FAILED: {', '.join(failures)}", file=sys.stderr)
        return 1
    print("documents smoke: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""CSV and TSV: encoding, delimiter and header detection with bounded rows."""

from __future__ import annotations

import csv
import io

from .errors import DocumentError
from .limits import Deadline, Limits, clip
from .plain import decode_text

CANDIDATES = (",", ";", "\t", "|")


def _count(line: str, delimiter: str) -> int:
    # Counting outside quotes is enough to pick a delimiter; the csv module
    # does the real parsing afterwards.
    return line.count(delimiter)


def sniff_delimiter(text: str, *, suffix: str) -> str:
    if suffix == ".tsv":
        return "\t"
    lines = [line for line in text.splitlines()[:20] if line.strip()]
    if not lines:
        return ","
    best, best_score = ",", -1.0
    for delimiter in CANDIDATES:
        counts = [_count(line, delimiter) for line in lines]
        positive = [count for count in counts if count > 0]
        if not positive:
            continue
        common = max(set(positive), key=positive.count)
        consistent = positive.count(common) / len(counts)
        score = common * consistent
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _looks_like_header(row: list[str], following: list[list[str]]) -> bool:
    if not row or any(not cell.strip() for cell in row):
        return False
    if len(set(cell.strip().lower() for cell in row)) != len(row):
        return False
    if not following:
        return False

    def numeric(cell: str) -> bool:
        try:
            float(cell.strip().replace(",", "."))
            return True
        except ValueError:
            return False

    return not any(numeric(cell) for cell in row)


def read_tabular(
    data: bytes, *, suffix: str, limits: Limits, deadline: Deadline
) -> dict:
    text, encoding = decode_text(data)
    if "\x00" in text:
        raise DocumentError("unsupported", "the file contains NUL bytes, so it is not a text table")
    delimiter = sniff_delimiter(text, suffix=suffix)
    deadline.check("table")

    csv.field_size_limit(min(limits.text_chars * 4, 4 * 1024 * 1024))
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[list[str]] = []
    total_rows = 0
    widest = 0
    try:
        for row in reader:
            total_rows += 1
            if len(rows) < limits.rows + 1:  # header plus the row budget
                cells = [cell[:2000] for cell in row[: limits.columns]]
                widest = max(widest, len(cells))
                rows.append(cells)
            elif total_rows > limits.rows + 1000:
                break
            if total_rows % 200 == 0:
                deadline.check("table")
    except csv.Error as exc:
        raise DocumentError("corrupt", f"the table stops making sense: {exc}") from None

    header, data_rows = (rows[0], rows[1:]) if rows else ([], [])
    has_header = _looks_like_header(header, data_rows[:20])
    columns = max(widest, len(header))
    rendered = "\n".join(delimiter.join(row) for row in rows)
    text, clipped = clip(rendered, limits.text_chars)
    return {
        "text": text,
        "encoding": encoding,
        "delimiter": delimiter,
        "has_header": has_header,
        "headers": header if has_header else [],
        "rows": len(data_rows) if has_header else len(rows),
        "total_rows": total_rows,
        "columns": columns,
        "truncated": clipped or total_rows > len(rows),
    }

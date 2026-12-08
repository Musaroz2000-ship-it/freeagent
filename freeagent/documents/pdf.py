"""PDF text extraction from the text layer, without third-party libraries.

The file is scanned for ``N G obj`` blocks (no xref parsing), page objects are
ordered through the ``/Pages`` tree when one exists, and each page's content
stream is replayed with the text matrix, so lines and rough columns survive.
Flate, ASCIIHex and ASCII85 streams are decoded; anything else is skipped.

Limits of this approach, reported honestly to the caller: fonts with a custom
CMap (Type0/Identity-H) carry no readable text, and scanned pages have no text
layer at all. Tables are a layout heuristic (columns split on horizontal gaps),
not a real table model.
"""

from __future__ import annotations

import base64
import re
import zlib

from .errors import DocumentError
from .limits import Deadline, Limits, clip

OBJECT = re.compile(rb"(?<![0-9])(\d{1,9})\s+(\d{1,5})\s+obj\b")
PAGE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
PAGES = re.compile(rb"/Type\s*/Pages\b")
ENCRYPT = re.compile(rb"/Encrypt\s*(\d+\s+\d+\s+R|<<)")
CONTENTS = re.compile(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)")
REF = re.compile(rb"(\d+)\s+\d+\s+R")
FILTER = re.compile(rb"/([A-Za-z0-9]+Decode)")

MAX_OBJECTS = 20_000
MAX_STREAM_BYTES = 8 * 1024 * 1024
LINE_TOLERANCE = 2.5
COLUMN_GAP = 12.0


def _objects(data: bytes, deadline: Deadline) -> dict[int, bytes]:
    found: dict[int, bytes] = {}
    for match in OBJECT.finditer(data):
        number = int(match.group(1))
        end = data.find(b"endobj", match.end())
        stop = end if end != -1 else len(data)
        stop = min(stop, match.end() + MAX_STREAM_BYTES)
        found.setdefault(number, data[match.end() : stop])
        if len(found) % 500 == 0:
            deadline.check("PDF")
        if len(found) >= MAX_OBJECTS:
            break
    return found


def _page_order(objects: dict[int, bytes]) -> list[int]:
    pages = [number for number, body in objects.items() if PAGE.search(body)]
    if not pages:
        return []
    order: list[int] = []
    seen: set[int] = set()

    def walk(start: int) -> None:
        stack = [start]
        while stack:
            number = stack.pop()
            body = objects.get(number, b"")
            if number in seen:
                continue
            seen.add(number)
            if PAGE.search(body):
                order.append(number)
                continue
            kids: list[int] = []
            for group in re.findall(rb"/Kids\s*\[(.*?)\]", body, re.S):
                kids.extend(int(ref) for ref in REF.findall(group))
            stack.extend(reversed(kids))
            if len(seen) > MAX_OBJECTS:
                return

    for number, body in objects.items():
        if PAGES.search(body):
            walk(number)
            if order:
                break
    return order or sorted(pages)


def _streams(body: bytes) -> tuple[list[bytes], list[str]]:
    """Split an object body into decoded streams and their filter names."""
    parts = body.split(b"stream")
    if len(parts) < 2:
        return [], []
    dictionary = parts[0]
    filters = [name.decode("latin-1") for name in FILTER.findall(dictionary)]
    raw = b"stream".join(parts[1:])
    if raw.startswith(b"\r\n"):
        raw = raw[2:]
    elif raw[:1] in (b"\n", b"\r"):
        raw = raw[1:]
    end = raw.find(b"endstream")
    if end != -1:
        raw = raw[:end]
    return [raw], filters


def _decode(raw: bytes, filters: list[str]) -> bytes | None:
    data = raw
    for name in filters:
        if name == "FlateDecode":
            try:
                data = zlib.decompress(data)
            except zlib.error:
                try:
                    data = zlib.decompressobj(-15).decompress(data)
                except zlib.error:
                    return None
        elif name == "ASCIIHexDecode":
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", data.split(b">", 1)[0])
            if len(digits) % 2:
                digits += b"0"
            try:
                data = bytes.fromhex(digits.decode("ascii"))
            except ValueError:
                return None
        elif name == "ASCII85Decode":
            payload = data.strip()
            if payload.startswith(b"<~"):
                payload = payload[2:]
            if payload.endswith(b"~>"):
                payload = payload[:-2]
            try:
                data = base64.a85decode(re.sub(rb"\s+", b"", payload))
            except ValueError:
                return None
        else:
            return None
    return data


def _literal(stream: bytes, start: int) -> tuple[bytes, int]:
    out = bytearray()
    depth = 1
    index = start + 1
    length = len(stream)
    while index < length:
        byte = stream[index]
        if byte == 0x5C:  # backslash
            index += 1
            if index >= length:
                break
            escaped = stream[index]
            mapping = {0x6E: 0x0A, 0x72: 0x0D, 0x74: 0x09, 0x62: 0x08, 0x66: 0x0C}
            if escaped in mapping:
                out.append(mapping[escaped])
                index += 1
            elif escaped in b"01234567":
                digits = stream[index : index + 3]
                keep = 0
                while keep < len(digits) and digits[keep : keep + 1] in b"01234567":
                    keep += 1
                out.append(int(digits[:keep], 8) & 0xFF)
                index += keep
            elif escaped == 0x0A:
                index += 1
            elif escaped == 0x0D:
                index += 2 if stream[index + 1 : index + 2] == b"\n" else 1
            else:
                out.append(escaped)
                index += 1
            continue
        if byte == 0x28:
            depth += 1
            out.append(byte)
        elif byte == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), index + 1
            out.append(byte)
        else:
            out.append(byte)
        index += 1
    return bytes(out), length


def _tokens(stream: bytes):
    index = 0
    length = len(stream)
    while index < length:
        byte = stream[index]
        if byte in b" \t\r\n\x0c\x00":
            index += 1
        elif byte == 0x25:  # %
            end = stream.find(b"\n", index)
            index = length if end < 0 else end + 1
        elif byte == 0x28:  # (
            text, index = _literal(stream, index)
            yield "str", text
        elif byte == 0x3C:  # <
            if stream[index + 1 : index + 2] == b"<":
                depth, cursor = 0, index
                while cursor < length:
                    if stream[cursor : cursor + 2] == b"<<":
                        depth += 1
                        cursor += 2
                    elif stream[cursor : cursor + 2] == b">>":
                        depth -= 1
                        cursor += 2
                        if depth <= 0:
                            break
                    else:
                        cursor += 1
                index = cursor
                yield "dict", None
            else:
                end = stream.find(b">", index)
                if end < 0:
                    return
                digits = re.sub(rb"[^0-9A-Fa-f]", b"", stream[index + 1 : end])
                if len(digits) % 2:
                    digits += b"0"
                try:
                    yield "str", bytes.fromhex(digits.decode("ascii"))
                except ValueError:
                    pass
                index = end + 1
        elif byte == 0x5B:  # [
            yield "[", None
            index += 1
        elif byte == 0x5D:  # ]
            yield "]", None
            index += 1
        elif byte == 0x2F:  # /
            cursor = index + 1
            while cursor < length and stream[cursor] not in b" \t\r\n\x0c\x00/[]<>(){}%":
                cursor += 1
            yield "name", stream[index + 1 : cursor]
            index = cursor
        elif byte in b"+-.0123456789":
            match = re.match(rb"[+-]?(?:\d+\.?\d*|\.\d+)", stream[index:])
            if not match:
                index += 1
                continue
            try:
                yield "num", float(match.group(0))
            except ValueError:
                pass
            index += match.end()
        else:
            cursor = index
            while cursor < length and stream[cursor] not in b" \t\r\n\x0c\x00/[]<>(){}%":
                cursor += 1
            if cursor == index:
                index += 1
                continue
            yield "op", stream[index:cursor]
            index = cursor


def _decode_string(raw: bytes) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _number(item) -> float:
    return float(item[1]) if item and item[0] == "num" else 0.0


def _items(stream: bytes) -> list[tuple[float, float, str]]:
    items: list[tuple[float, float, str]] = []
    stack: list[tuple[str, object]] = []
    array: list[tuple[str, object]] | None = None
    x = y = 0.0
    leading = 0.0

    for kind, value in _tokens(stream):
        if kind == "[":
            array = []
            continue
        if kind == "]":
            if array is not None:
                stack.append(("array", array))
                array = None
            continue
        if array is not None:
            array.append((kind, value))
            continue
        if kind in ("str", "num", "name"):
            stack.append((kind, value))
            continue
        if kind != "op":
            continue

        operator = value
        if operator == b"BT":
            x = y = 0.0
        elif operator == b"Td" and len(stack) >= 2:
            x += _number(stack[-2])
            y += _number(stack[-1])
        elif operator == b"TD" and len(stack) >= 2:
            x += _number(stack[-2])
            y += _number(stack[-1])
            leading = -_number(stack[-1])
        elif operator == b"Tm" and len(stack) >= 6:
            x = _number(stack[-2])
            y = _number(stack[-1])
        elif operator == b"T*":
            y -= leading
        elif operator == b"TL" and stack:
            leading = _number(stack[-1])
        elif operator == b"Tj" and stack and stack[-1][0] == "str":
            items.append((x, y, _decode_string(stack[-1][1])))
        elif operator == b"'" and stack and stack[-1][0] == "str":
            y -= leading
            items.append((x, y, _decode_string(stack[-1][1])))
        elif operator == b'"' and stack and stack[-1][0] == "str":
            y -= leading
            items.append((x, y, _decode_string(stack[-1][1])))
        elif operator == b"TJ" and stack and stack[-1][0] == "array":
            pieces: list[str] = []
            for item_kind, item_value in stack[-1][1]:
                if item_kind == "str":
                    pieces.append(_decode_string(item_value))
                elif item_kind == "num" and float(item_value) < -120:
                    pieces.append(" ")
            items.append((x, y, "".join(pieces)))
        stack.clear()
    return items


def _lines(items: list[tuple[float, float, str]]) -> list[list[str]]:
    if not items:
        return []
    ordered = sorted(items, key=lambda item: (-round(item[1], 1), item[0]))
    grouped: list[list[tuple[float, str]]] = []
    current: list[tuple[float, str]] = []
    current_y: float | None = None
    for x, y, text in ordered:
        if current_y is None or abs(y - current_y) <= LINE_TOLERANCE:
            current.append((x, text))
            current_y = y if current_y is None else current_y
        else:
            grouped.append(current)
            current = [(x, text)]
            current_y = y
    if current:
        grouped.append(current)

    lines: list[list[str]] = []
    for group in grouped:
        cells: list[str] = []
        previous_x: float | None = None
        previous_text = ""
        for x, text in sorted(group, key=lambda item: item[0]):
            if previous_x is not None and x - (previous_x + len(previous_text) * 4.5) <= COLUMN_GAP:
                cells[-1] = f"{cells[-1]} {text}"
            else:
                cells.append(text)
            previous_x = x
            previous_text = text
        if cells:
            lines.append([" ".join(cell.split()) for cell in cells])
    return lines


def _tables(lines: list[list[str]]) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    block: list[list[str]] = []
    for cells in lines:
        if len(cells) >= 2:
            block.append(cells)
        else:
            if len(block) >= 2:
                tables.append(block)
            block = []
    if len(block) >= 2:
        tables.append(block)
    return tables


def read_pdf(data: bytes, limits: Limits, deadline: Deadline) -> dict:
    if ENCRYPT.search(data):
        raise DocumentError("encrypted", "the PDF is encrypted; decrypt it first")
    if not data.lstrip().startswith(b"%PDF-"):
        raise DocumentError("corrupt", "missing the %PDF- header")

    objects = _objects(data, deadline)
    order = _page_order(objects)
    if not order:
        raise DocumentError("corrupt", "no page objects found")

    pages: list[dict] = []
    tables: list[dict] = []
    chunks: list[str] = []
    truncated = False
    skipped_filters: set[str] = set()

    for index, number in enumerate(order):
        deadline.check("PDF")
        if index >= limits.pages:
            truncated = True
            break
        body = objects.get(number, b"")
        content_refs: list[int] = []
        for group in CONTENTS.findall(body):
            content_refs.extend(int(ref) for ref in REF.findall(group))
        raw = bytearray()
        filters: list[str] = []
        for ref in content_refs[:20]:
            target = objects.get(ref, b"")
            streams, names = _streams(target)
            filters.extend(names)
            raw.extend(streams[0] if streams else b"")
        decoded = _decode(bytes(raw), filters) if raw else None
        if decoded is None and raw:
            skipped_filters.update(name for name in filters if name not in ("FlateDecode", "ASCIIHexDecode", "ASCII85Decode"))
        items = _items(decoded or b"")
        lines = _lines(items)
        page_text = "\n".join("  ".join(cells) for cells in lines)
        page_tables = _tables(lines)
        for table in page_tables[:5]:
            tables.append({"page": index + 1, "rows": table[:50]})
        pages.append(
            {
                "number": index + 1,
                "lines": len(lines),
                "chars": len(page_text),
                "has_text": bool(page_text.strip()),
                "tables": len(page_tables),
            }
        )
        if page_text:
            chunks.append(f"[page {index + 1}]\n{page_text}")

    text, clipped = clip("\n\n".join(chunks), limits.text_chars)
    return {
        "text": text,
        "pages": pages,
        "page_count": len(pages),
        "tables": tables,
        "table_count": len(tables),
        "has_text_layer": any(page["has_text"] for page in pages),
        "skipped_filters": sorted(skipped_filters),
        "truncated": truncated or clipped,
    }

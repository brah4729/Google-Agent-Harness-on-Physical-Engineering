"""Text extraction for binary document formats, stdlib only.

``read_file`` used to hand every file through ``data.decode("utf-8",
"replace")``, so a PDF or a DOCX arrived as mojibake and the model could not
read the task inputs. These helpers pull real text out of the formats the dev
set actually ships, with no third-party dependency.

Only used for formats we can identify; anything else returns an empty string
and the caller keeps the existing text decode. Extracted text is returned to
the model and never written to the session log.

Every decompression and zip read is size-capped. A 10 MB ``read_file`` can
inflate to gigabytes (a 204 KB Flate stream measured 200 MB), which would
OOM-kill the 4 GB harness container, so a payload past the cap is dropped
rather than read.
"""

from __future__ import annotations

import base64
import html
import io
import re
import zipfile
import zlib

__all__ = ["extract", "kind_of"]

# Ceilings for anything that expands.  A single read_file carries at most
# 10 MB, so these bound the worst case at roughly the input size instead of
# the ~1000x a compression bomb reaches.
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024
MAX_STREAM_BYTES = 4 * 1024 * 1024
MAX_ZIP_ENTRY_BYTES = 8 * 1024 * 1024
MAX_PDF_STREAMS = 200
MAX_SCAN_BYTES = 32 * 1024 * 1024


def kind_of(path: str, data: bytes) -> str:
    """Identify a binary document by magic bytes first, then extension."""
    head = data[:8]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        lowered = path.lower()
        if lowered.endswith(".docx"):
            return "docx"
        if lowered.endswith(".xlsx"):
            return "xlsx"
        if lowered.endswith(".pptx"):
            return "pptx"
        return "zip"
    lowered = path.lower()
    if lowered.endswith(".dxf"):
        return "dxf"
    if head.startswith((b"\x89PNG", b"\xff\xd8")) or head[:4] == b"RIFF":
        return "image"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole"  # legacy .doc/.xls/.ppt
    return ""


def extract(path: str, data: bytes) -> str:
    """Return extracted text for a supported binary document, else ``""``."""
    kind = kind_of(path, data)
    if kind == "pdf":
        return _pdf_text(data)
    if kind == "docx":
        return _docx_text(data)
    if kind == "xlsx":
        return _xlsx_text(data)
    if kind == "pptx":
        return _pptx_text(data)
    if kind == "dxf":
        return _dxf_text(data)
    if kind == "image":
        return f"[binary image, {len(data)} bytes; no text layer]"
    if kind == "ole":
        return (
            "[legacy Office binary (.doc/.xls/.ppt); cannot extract text. "
            "Try `libreoffice --headless --convert-to txt` if installed.]"
        )
    return ""


def _zip_text(archive: zipfile.ZipFile, name: str) -> str:
    """Read one zip entry as text, refusing to inflate past the cap.

    ``ZipInfo.file_size`` comes from the archive and can lie, so the read is
    bounded as well: ``read(n)`` stops at ``n`` bytes regardless.
    """
    try:
        info = archive.getinfo(name)
    except KeyError:
        return ""
    if info.file_size > MAX_ZIP_ENTRY_BYTES:
        return ""
    try:
        with archive.open(name) as handle:
            raw = handle.read(MAX_ZIP_ENTRY_BYTES + 1)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return ""
    return raw[:MAX_ZIP_ENTRY_BYTES].decode("utf-8", "replace")


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------

_WS = " \t\r\n\f\0"
_DELIMS = _WS + "[]()<>/"
_NUMBER = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)")


def _pdf_unescape(text: str) -> str:
    out: list[str] = []
    i = 0
    length = len(text)
    escapes = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}
    while i < length:
        char = text[i]
        if char == "\\" and i + 1 < length:
            nxt = text[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if nxt.isdigit():
                j = i + 1
                while j < length and j < i + 4 and text[j].isdigit():
                    j += 1
                try:
                    out.append(chr(int(text[i + 1 : j], 8)))
                except ValueError:
                    pass
                i = j
                continue
            if nxt in "\\()":
                out.append(nxt)
                i += 2
                continue
            i += 2
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _pdf_text_of(raw: str) -> str:
    """Decode one PDF string operand to readable text (UTF-16BE when marked)."""
    if raw.startswith(("\xfe\xff", "þÿ")):
        body = raw.encode("latin-1", "ignore")[2:]
        return body.decode("utf-16-be", "replace")
    return raw


def _scan_literal(text: str, start: int) -> tuple[str, int]:
    """Scan a ``( ... )`` literal string in linear time, honouring nesting."""
    out: list[str] = []
    depth = 1
    i = start + 1
    n = len(text)
    while i < n:
        char = text[i]
        if char == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
            continue
        if char == "(":
            depth += 1
            out.append(char)
            i += 1
            continue
        if char == ")":
            depth -= 1
            if depth == 0:
                return "".join(out), i + 1
            out.append(char)
            i += 1
            continue
        out.append(char)
        i += 1
    return "".join(out), i


def _hex_to_text(hexed: str) -> str:
    cleaned = re.sub(r"\s+", "", hexed)
    if len(cleaned) % 2:
        cleaned += "0"
    try:
        return bytes.fromhex(cleaned).decode("latin-1")
    except ValueError:
        return ""


def _pdf_show_strings(text: str) -> list[str]:
    """Return the strings shown by ``Tj``/``TJ``/``'``/``"`` in one stream.

    A hand-written scanner replaces the previous regex pair, which backtracked
    quadratically on a run of ``(\\(``: 40k opens took ~30 s, so a tiny Flate
    stream could hang ``read_file`` for minutes. This walk is linear.
    """
    chunks: list[str] = []
    operands: list[tuple[str, object]] = []
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        if char in _WS:
            i += 1
            continue
        if char == "%":
            end = text.find("\n", i)
            i = n if end == -1 else end + 1
            continue
        if char == "(":
            literal, i = _scan_literal(text, i)
            operands.append(("str", literal))
            continue
        if char == "<":
            if text.startswith("<<", i):
                i += 2
                continue
            end = text.find(">", i + 1)
            if end == -1:
                break
            operands.append(("str", _hex_to_text(text[i + 1 : end])))
            i = end + 1
            continue
        if char == "[":
            i += 1
            items: list[tuple[str, object]] = []
            while i < n and text[i] != "]":
                inner = text[i]
                if inner in _WS:
                    i += 1
                    continue
                if inner == "(":
                    literal, i = _scan_literal(text, i)
                    items.append(("str", literal))
                    continue
                if inner == "<":
                    if text.startswith("<<", i):
                        i += 2
                        continue
                    end = text.find(">", i + 1)
                    if end == -1:
                        i = n
                        break
                    items.append(("str", _hex_to_text(text[i + 1 : end])))
                    i = end + 1
                    continue
                start = i
                while i < n and text[i] not in _DELIMS:
                    i += 1
                word = text[start:i]
                if _NUMBER.fullmatch(word):
                    items.append(("num", float(word)))
                if i == start:
                    i += 1
            i += 1
            operands.append(("arr", items))
            continue
        start = i
        while i < n and text[i] not in _DELIMS:
            i += 1
        word = text[start:i]
        if i == start:
            i += 1
            continue
        if word in ("Tj", "'", '"'):
            for kind, value in reversed(operands):
                if kind == "str":
                    chunks.append(_pdf_text_of(_pdf_unescape(str(value))) + "\n")
                    break
            operands.clear()
        elif word == "TJ":
            for kind, value in reversed(operands):
                if kind == "arr":
                    parts: list[str] = []
                    for item_kind, item in value:  # type: ignore[union-attr]
                        if item_kind == "str":
                            parts.append(_pdf_text_of(_pdf_unescape(str(item))))
                        elif item_kind == "num" and float(item) <= -200:
                            # A large negative kern is a word gap, not kerning.
                            parts.append(" ")
                    chunks.append("".join(parts) + "\n")
                    break
            operands.clear()
        else:
            operands.append(("op", word))
            if len(operands) > 64:
                del operands[:-64]
    return chunks


def _pdf_streams(data: bytes) -> list[bytes]:
    """Inflate every content stream (ASCII85 and/or Flate as declared)."""
    streams: list[bytes] = []
    # `(?<!end)stream` stops the pattern matching the tail of `endstream`;
    # without it every stream was emitted twice and text came out duplicated.
    for match in re.finditer(rb"(?<!end)stream\r?\n", data):
        if len(streams) >= MAX_PDF_STREAMS:
            break
        start = match.end()
        end = data.find(b"endstream", start)
        if end == -1:
            continue
        raw = data[start:end].rstrip(b"\r\n")
        header = data[max(0, match.start() - 2000) : match.start()]
        if b"ASCII85Decode" in header:
            try:
                raw = base64.a85decode(raw, adobe=True)
            except ValueError:
                cleaned = raw.split(b"~>")[0] + b"~>"
                try:
                    raw = base64.a85decode(cleaned, adobe=True)
                except ValueError:
                    continue
        if b"FlateDecode" in header or raw[:1] == b"x":
            try:
                # Bounded inflate: a bomb yields at most MAX_STREAM_BYTES.
                raw = zlib.decompressobj().decompress(raw, MAX_STREAM_BYTES)
            except zlib.error:
                # Not actually deflated; keep the bytes instead of dropping.
                pass
        streams.append(raw[:MAX_STREAM_BYTES])
    return streams


def _pdf_text(data: bytes) -> str:
    chunks: list[str] = []
    produced = 0
    scanned = 0
    for stream in _pdf_streams(data):
        scanned += len(stream)
        chunks.extend(_pdf_show_strings(stream.decode("latin-1", "replace")))
        produced = sum(len(chunk) for chunk in chunks[-32:])
        if scanned >= MAX_SCAN_BYTES or produced >= MAX_PAYLOAD_BYTES:
            break
    text = "".join(chunks)
    if text.strip():
        return text
    # Only call it scanned when extraction genuinely produced nothing. The old
    # `/Image` count gate discarded real text: 40 of 43 flagged PDFs in the dev
    # set yielded text once the heuristic was bypassed.  A PDF with images and
    # no extractable text is a scan (JPEG/DCT streams, CCITT fax, JPX).
    if (
        b"/Image" in data
        or b"CCITTFaxDecode" in data
        or b"DCTDecode" in data
        or b"JPXDecode" in data
        or b"/Font" not in data
    ):
        return (
            f"[scanned PDF, {len(data)} bytes: no text layer found. "
            "It is images only; OCR would be needed.]"
        )
    return ""


# --------------------------------------------------------------------------
# DOCX / XLSX / PPTX (OOXML are zip files)
# --------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")


def _docx_part_text(xml: str) -> str:
    """Flatten one WordprocessingML part to plain text."""
    # A table cell ends the paragraph inside it, so emit the cell separator
    # before turning paragraph ends into newlines.
    xml = re.sub(r"</w:p>\s*</w:tc>", " | ", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    xml = xml.replace("</w:p>", "\n")
    return html.unescape(_TAG.sub("", xml))


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if "word/document.xml" not in names:
            return ""
        parts = ["word/document.xml"]
        parts.extend(sorted(n for n in names if re.fullmatch(r"word/header\d*\.xml", n)))
        parts.extend(sorted(n for n in names if re.fullmatch(r"word/footer\d*\.xml", n)))
        for extra in ("word/footnotes.xml", "word/endnotes.xml"):
            if extra in names:
                parts.append(extra)
        rendered = [_docx_part_text(_zip_text(archive, name)) for name in parts]
    return "\n".join(part for part in rendered if part.strip())


def _part_number(name: str) -> tuple[int, str]:
    """Order ``sheet2`` before ``sheet10``."""
    match = re.search(r"(\d+)", name.rsplit("/", 1)[-1])
    return (int(match.group(1)) if match else 0, name)


def _xlsx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sx = _zip_text(archive, "xl/sharedStrings.xml")
            # Self-closing <si/> entries still occupy an index, so they must be
            # kept: dropping them shifted every later shared-string lookup.
            for si in re.findall(r"<si\b[^>]*?(?:/>|>(.*?)</si>)", sx, re.DOTALL):
                shared.append(html.unescape(_TAG.sub("", si or "")))
        out: list[str] = []
        sheets = sorted(
            (n for n in names if n.startswith("xl/worksheets/sheet")),
            key=_part_number,
        )
        for name in sheets:
            sheet = _zip_text(archive, name)
            for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet, re.DOTALL):
                cells: list[str] = []
                # An empty <c/> must not swallow the next cell's value.
                for cell_xml in re.findall(r"<c[^>]*/>|<c(?:(?!/>)[^>])*>.*?</c>", row, re.DOTALL):
                    if cell_xml.endswith("/>"):
                        continue
                    value = re.search(r"<v>(.*?)</v>", cell_xml, re.DOTALL)
                    if value:
                        raw = value.group(1)
                        if 't="s"' in cell_xml:
                            try:
                                raw = shared[int(raw)]
                            except (ValueError, IndexError):
                                pass
                        cells.append(html.unescape(raw))
                        continue
                    inline = re.search(r"<is>(.*?)</is>", cell_xml, re.DOTALL)
                    if inline:
                        cells.append(html.unescape(_TAG.sub("", inline.group(1))))
                if cells:
                    out.append(" | ".join(cells))
        return "\n".join(out)


def _pptx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        slides = sorted(
            (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=_part_number,
        )
        out: list[str] = []
        for name in slides:
            xml = _zip_text(archive, name).replace("</a:p>", "\n")
            text = html.unescape(_TAG.sub("", xml)).strip()
            if text:
                out.append(text)
        return "\n".join(out)


# --------------------------------------------------------------------------
# DXF (AutoCAD exchange format: pairs of group-code lines)
# --------------------------------------------------------------------------

_DXF_TEXT_CODES = {"1", "3"}  # TEXT/MTEXT/ATTRIB string values


def _dxf_text(data: bytes) -> str:
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        # Real drawings are frequently cp1252, not UTF-8.
        decoded = data.decode("cp1252", "replace")
    lines = decoded.splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]
    layer_codes = {value for code, value in pairs if code == "8"}
    body: list[str] = []
    for code, value in pairs:
        if code in _DXF_TEXT_CODES and value:
            body.append(value)
    header = ""
    if layer_codes:
        header = "LAYERS: " + ", ".join(sorted(layer_codes)) + "\n"
    return header + "\n".join(body)

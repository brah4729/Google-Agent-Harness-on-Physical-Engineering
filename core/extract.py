"""Text extraction for binary document formats, stdlib only.

``read_file`` used to hand every file through ``data.decode("utf-8",
"replace")``, so a PDF or a DOCX arrived as mojibake and the model could not
read the task inputs. These helpers pull real text out of the formats the dev
set actually ships, with no third-party dependency.

Only used for formats we can identify; anything else returns an empty string
and the caller keeps the existing text decode. Extracted text is returned to
the model and never written to the session log.
"""

from __future__ import annotations

import base64
import io
import re
import zipfile
import zlib

__all__ = ["extract", "kind_of"]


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


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------

_PDF_SHOW = re.compile(
    r"\(((?:[^()\\]|\\.)*)\)\s*Tj"
    r"|\[([^\[\]]*)\]\s*TJ"
    r"|<([0-9A-Fa-f\s]+)>\s*Tj",
    re.DOTALL,
)
_PDF_STRING = re.compile(r"\(((?:[^()\\]|\\.)*)\)|<([0-9A-Fa-f\s]+)>", re.DOTALL)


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


def _pdf_decode(match: re.Match[str]) -> str:
    if match.group(1) is not None:
        return _pdf_unescape(match.group(1))
    hexed = re.sub(r"\s+", "", match.group(2) or "")
    if len(hexed) % 2:
        hexed += "0"
    try:
        return bytes.fromhex(hexed).decode("latin-1")
    except ValueError:
        return ""


def _pdf_streams(data: bytes) -> list[bytes]:
    """Inflate every content stream (ASCII85 and/or Flate as declared)."""
    streams: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n", data):
        start = match.end()
        end = data.find(b"endstream", start)
        if end == -1:
            continue
        raw = data[start:end].rstrip(b"\r\n")
        header = data[max(0, match.start() - 300) : match.start()]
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
                raw = zlib.decompress(raw)
            except zlib.error:
                continue
        streams.append(raw)
    return streams


def _pdf_text(data: bytes) -> str:
    if b"ToUnicode" not in data and data.count(b"/Image") > 20:
        return (
            f"[scanned PDF, {len(data)} bytes: no text layer found. "
            "It is images only; OCR would be needed.]"
        )
    chunks: list[str] = []
    for stream in _pdf_streams(data):
        text = stream.decode("latin-1", "replace")
        for match in _PDF_SHOW.finditer(text):
            if match.group(2) is not None:
                parts = [_pdf_decode(s) for s in _PDF_STRING.finditer(match.group(2))]
                chunks.append("".join(parts))
            elif match.group(1) is not None:
                chunks.append(_pdf_unescape(match.group(1)))
            else:
                hexed = re.sub(r"\s+", "", match.group(3) or "")
                if len(hexed) % 2:
                    hexed += "0"
                try:
                    chunks.append(bytes.fromhex(hexed).decode("latin-1"))
                except ValueError:
                    pass
            chunks.append("\n")
    return "".join(chunks)


# --------------------------------------------------------------------------
# DOCX / XLSX (OOXML are zip files)
# --------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        if "word/document.xml" not in names:
            return ""
        xml = archive.read("word/document.xml").decode("utf-8", "replace")
    xml = xml.replace("</w:p>", "\n")
    xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    text = _TAG.sub("", xml)
    return text


def _xlsx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            sx = archive.read("xl/sharedStrings.xml").decode("utf-8", "replace")
            shared = [
                re.sub(r"<[^>]+>", "", si) for si in re.findall(r"<si>(.*?)</si>", sx, re.DOTALL)
            ]
        out: list[str] = []
        sheets = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
        for name in sheets:
            sheet = archive.read(name).decode("utf-8", "replace")
            for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet, re.DOTALL):
                cells: list[str] = []
                for cell_xml in re.findall(r"<c[^>]*>.*?</c>|<c[^>]*/>", row, re.DOTALL):
                    value = re.search(r"<v>(.*?)</v>", cell_xml, re.DOTALL)
                    if value:
                        raw = value.group(1)
                        if 't="s"' in cell_xml:
                            try:
                                raw = shared[int(raw)]
                            except (ValueError, IndexError):
                                pass
                        cells.append(raw)
                        continue
                    inline = re.search(r"<is>(.*?)</is>", cell_xml, re.DOTALL)
                    if inline:
                        cells.append(re.sub(r"<[^>]+>", "", inline.group(1)))
                if cells:
                    out.append(" | ".join(cells))
        return "\n".join(out)


# --------------------------------------------------------------------------
# DXF (AutoCAD exchange format: pairs of group-code lines)
# --------------------------------------------------------------------------

_DXF_TEXT_CODES = {"1", "3"}  # TEXT/MTEXT/ATTRIB string values


def _dxf_text(data: bytes) -> str:
    lines = data.decode("utf-8", "replace").splitlines()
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

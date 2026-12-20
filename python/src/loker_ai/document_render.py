"""Shared, dependency-free selectable-text PDF renderer for generated documents.

Cover letters and tailored resumes render through this module so the preview
template and exported PDF share one layout contract (title + wrapped body
text, standard Helvetica fonts, selectable text). No network or filesystem
access; callers pass already-sanitized text.
"""

from __future__ import annotations

import textwrap

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
MARGIN_X = 72
MARGIN_BOTTOM = 72
TOP_Y = 720
TITLE_SIZE = 16
BODY_SIZE = 11
TITLE_LEADING = 22
BODY_LEADING = 15
TITLE_CHARS = 56
BODY_CHARS = 82

_REPLACEMENTS = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2026": "...",
    "\u2022": "-",
    "\u00a0": " ",
}


def _clean_text(value: str) -> str:
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    for source, target in _REPLACEMENTS.items():
        text = text.replace(source, target)
    cleaned = []
    for ch in text:
        if ch in "\n\t":
            cleaned.append(ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            continue
        elif ord(ch) <= 0xFF:
            cleaned.append(ch)
        else:
            cleaned.append("?")
    return "".join(cleaned)


def _pdf_literal(line: str) -> bytes:
    escaped = (
        line.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )
    return escaped.encode("latin-1", errors="replace")


def _wrap(value: str, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in _clean_text(value).split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        wrapped = textwrap.wrap(
            paragraph.strip(),
            width=width,
            break_long_words=True,
            break_on_hyphens=False,
            drop_whitespace=True,
        )
        lines.extend(wrapped or [""])
    return lines


def _build_pages(title: str, content: str) -> list[list[tuple[str, int, int, float]]]:
    """Return pages of (text, font_number, size, y_position) tuples."""
    pages: list[list[tuple[str, int, int, float]]] = []
    current: list[tuple[str, int, int, float]] = []
    y = float(TOP_Y)

    def new_page() -> None:
        nonlocal current, y
        pages.append(current)
        current = []
        y = float(TOP_Y)

    title_lines = _wrap(title, TITLE_CHARS)
    for line in title_lines:
        if y < MARGIN_BOTTOM + TITLE_LEADING:
            new_page()
        if line:
            current.append((line, 2, TITLE_SIZE, y))
        y -= TITLE_LEADING
    y -= 8

    body_lines = _wrap(content, BODY_CHARS)
    for line in body_lines:
        if y < MARGIN_BOTTOM:
            new_page()
        if line:
            current.append((line, 1, BODY_SIZE, y))
        y -= BODY_LEADING
    pages.append(current)
    return [page for page in pages if page]


def _content_stream(lines: list[tuple[str, int, int, float]]) -> bytes:
    ops: list[bytes] = []
    for text, font, size, y in lines:
        font_name = "F2" if font == 2 else "F1"
        prefix = f"BT /{font_name} {size} Tf 1 0 0 1 {MARGIN_X} {y:.2f} Tm (".encode(
            "ascii"
        )
        ops.append(prefix + _pdf_literal(text) + b") Tj ET")
    return b"\n".join(ops) + b"\n"


def render_text_document_pdf(*, title: str, content: str) -> bytes:
    """Render a title + body document as a valid PDF with selectable text."""
    pages = _build_pages(title or "", content or "")
    if not pages:
        pages = [[("", 1, BODY_SIZE, float(TOP_Y))]]

    objects: list[bytes] = []
    # IDs: 1 catalog, 2 pages, 3 F1, 4 F2, then page/content pairs.
    first_page_id = 5
    kids = " ".join(
        f"{first_page_id + index * 2} 0 R" for index in range(len(pages))
    )
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii")
    )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    for index, page_lines in enumerate(pages):
        page_id = first_page_id + index * 2
        content_id = page_id + 1
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {content_id} 0 R >>"
            ).encode("ascii")
        )
        stream = _content_stream(page_lines)
        objects.append(
            b"<< /Length "
            + str(len(stream)).encode("ascii")
            + b" >>\nstream\n"
            + stream
            + b"endstream"
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)

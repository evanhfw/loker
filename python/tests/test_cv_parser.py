import html
import io
import json
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

from loker_ai.cv_parser import (
    CorruptedFileError,
    EmptyDocumentError,
    EncryptedFileError,
    FileTooLargeError,
    UnsupportedFileError,
    extract_text,
    generate_fact_candidates,
    redact_contact_info,
    sanitize_text,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture_lines() -> list[str]:
    return (FIXTURES / "cv_sample.txt").read_text(encoding="utf-8").splitlines()


def make_pdf(lines: list[str]) -> bytes:
    def esc(value: str) -> str:
        return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
    for line in lines:
        if line:
            ops.append(f"({esc(line)}) Tj T*")
        else:
            ops.append("T*")
    ops.append("ET")
    content = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (
            b"<< /Length "
            + str(len(content)).encode()
            + b" >>\nstream\n"
            + content
            + b"\nendstream"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def make_encrypted_pdf(lines: list[str]) -> bytes:
    reader = PdfReader(io.BytesIO(make_pdf(lines)))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_docx(paragraphs: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{html.escape(paragraph)}</w:t></w:r></w:p>'
        for paragraph in paragraphs
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", "<Relationships/>")
        archive.writestr("word/document.xml", document)
    return out.getvalue()


def test_sanitize_text_and_contact_redaction():
    raw = (
        "<script>alert('x')</script><p>Hello</p>\r\n"
        "  WORLD\u00a0\u200b\u0007  \r\n\r\n\r\n"
        "Email ayu@example.invalid phone +62 812-3456-7890 url https://example.invalid/cv"
    )
    cleaned = sanitize_text(raw)
    assert "alert" not in cleaned
    assert "Hello" in cleaned
    assert "WORLD" in cleaned
    assert "\u0007" not in cleaned
    assert "\n\n\n" not in cleaned
    redacted = redact_contact_info(cleaned)
    assert "[email]" in redacted
    assert "[phone]" in redacted
    assert "[url]" in redacted
    assert "ayu@example.invalid" not in redacted
    assert redact_contact_info("2020 - 2022") == "2020 - 2022"


def test_extract_pdf_docx_and_sniff_mime():
    lines = _fixture_lines()
    pdf_text = extract_text(make_pdf(lines), "application/pdf")
    assert "Senior Backend Engineer | Example Corp | Jakarta" in pdf_text
    assert "Go, Python, PostgreSQL, Docker, English" in pdf_text
    docx_text = extract_text(make_docx(lines), None)
    assert "Bachelor of Computer Science | Example University" in docx_text
    assert "Certifications" in docx_text
    sniffed = extract_text(make_pdf(lines), "application/octet-stream")
    assert "Professional Summary" in sniffed


def test_generate_candidates_is_golden_and_deterministic():
    fixture_text = (FIXTURES / "cv_sample.txt").read_text(encoding="utf-8")
    expected = json.loads((FIXTURES / "cv_sample_expected.json").read_text(encoding="utf-8"))
    candidates = generate_fact_candidates(
        fixture_text,
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="a" * 64,
        parser_version="rules-v1",
    )
    assert candidates == expected
    assert generate_fact_candidates(
        fixture_text,
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="b" * 64,
        parser_version="rules-v1",
    ) == expected

    kinds = [candidate["kind"] for candidate in candidates]
    assert kinds == [
        "summary",
        "skill",
        "skill",
        "skill",
        "skill",
        "skill",
        "experience",
        "experience",
        "education",
        "certification",
        "achievement",
    ]
    assert len({candidate["id"] for candidate in candidates}) == len(candidates)
    for candidate in candidates:
        assert candidate["category"] == candidate["kind"]
        assert 0 <= candidate["confidence"] <= 1
        assert candidate["source_snippet"]
        assert "ayu@example.invalid" not in candidate["source_snippet"]
        assert "812-3456" not in candidate["source_snippet"]

    other_user = generate_fact_candidates(
        fixture_text,
        user_id="22222222-2222-4222-8222-222222222222",
        cv_sha256="a" * 64,
        parser_version="rules-v1",
    )
    assert [c["id"] for c in other_user] != [c["id"] for c in candidates]
    other_version = generate_fact_candidates(
        fixture_text,
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="a" * 64,
        parser_version="rules-v2",
    )
    assert [c["id"] for c in other_version] != [c["id"] for c in candidates]


def test_pdf_docx_invalid_corrupt_encrypted_unsupported_and_oversized():
    lines = _fixture_lines()
    with pytest.raises(EncryptedFileError) as encrypted:
        extract_text(make_encrypted_pdf(lines), "application/pdf")
    assert encrypted.value.code == "encrypted_file"

    with pytest.raises(CorruptedFileError) as corrupt_pdf:
        extract_text(b"%PDF-1.4\nnot really a pdf", "application/pdf")
    assert corrupt_pdf.value.code == "corrupted_file"

    with pytest.raises(CorruptedFileError):
        extract_text(b"PK\x03\x04brokenzip", "application/octet-stream")

    with pytest.raises(UnsupportedFileError) as unsupported:
        extract_text(make_pdf(lines), "image/png")
    assert unsupported.value.code == "unsupported_file"
    with pytest.raises(UnsupportedFileError):
        extract_text(b"plain text budget 2022", "application/octet-stream")
    with pytest.raises(CorruptedFileError):
        extract_text(make_docx(lines), "application/pdf")

    with pytest.raises(FileTooLargeError) as oversized:
        extract_text(b"x" * (2 * 1024 * 1024 + 1), "application/pdf")
    assert oversized.value.code == "file_too_large"

    with pytest.raises(EmptyDocumentError):
        extract_text(b"", "application/pdf")

    with pytest.raises(EmptyDocumentError):
        extract_text(make_pdf(["   "]), "application/pdf")

    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptionInfo".encode("utf-16-le")
    with pytest.raises(EncryptedFileError):
        extract_text(ole, "application/octet-stream")
    with pytest.raises(UnsupportedFileError):
        extract_text(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy", "application/msword")


def test_indonesian_dates_skills_and_fallback_summary():
    text = """
    Ringkasan
    Analis data dengan pengalaman tiga tahun.

    Pengalaman Kerja
    Data Analyst | Contoh PT | Surabaya
    05/2021 - Sekarang
    • Membuat dashboard penjualan
    • Menulis query SQL

    Pendidikan
    S1 Statistika | Universitas Contoh
    2016 - 2020

    Keahlian
    Python, SQL, Power BI

    Prestasi
    Juara 2 Hackathon 2022
    """
    candidates = generate_fact_candidates(
        text,
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="c" * 64,
        parser_version="rules-v1",
    )
    experience = [c for c in candidates if c["kind"] == "experience"][0]
    assert experience["title"] == "Data Analyst"
    assert experience["organization"] == "Contoh PT"
    assert experience["start_date"] == "2021-05-01"
    assert experience["is_current"] is True
    assert experience["end_date"] is None
    assert "Membuat dashboard penjualan" in experience["bullets"]
    skills = [c["title"] for c in candidates if c["kind"] == "skill"]
    assert skills == ["Python", "SQL", "Power BI"]
    achievement = [c for c in candidates if c["kind"] == "achievement"][0]
    assert achievement["title"] == "Juara 2 Hackathon"
    assert achievement["start_date"] == "2022-01-01"

    fallback = generate_fact_candidates(
        "Ayu Example\nBackend engineer building reliable services.\nayu@example.invalid",
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="d" * 64,
        parser_version="rules-v1",
    )
    assert fallback[0]["kind"] == "summary"
    assert "Backend engineer" in fallback[0]["bullets"][0]
    assert "example.invalid" not in fallback[0]["bullets"][0]


def test_inline_section_headings():
    candidates = generate_fact_candidates(
        "Summary: Backend engineer building APIs.\nSkills: Python, Go\n",
        user_id="11111111-1111-4111-8111-111111111111",
        cv_sha256="e" * 64,
        parser_version="rules-v1",
    )
    assert [c["kind"] for c in candidates] == ["summary", "skill", "skill"]
    assert candidates[0]["bullets"] == ["Backend engineer building APIs."]
    assert [c["title"] for c in candidates[1:]] == ["Python", "Go"]

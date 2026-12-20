"""Deterministic CV text extraction, sanitization, and fact candidates.

No LLM, network, or vector calls happen here. Candidate IDs are UUIDv5 values
derived from user, parser version, kind, and normalized fact fields so retries
and re-parses produce stable IDs. Proposals are always pending for Go API review.
"""

from __future__ import annotations

import html
import io
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import date

MAX_CV_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_CANDIDATES = 200
DEFAULT_PARSER_VERSION = "rules-v1"
CANDIDATE_NAMESPACE = uuid.UUID("2f6f3a4e-1d3a-5c5e-9f43-7b7f7e6d1a19")

FACT_KINDS = (
    "experience",
    "education",
    "project",
    "skill",
    "certification",
    "achievement",
    "summary",
)


class CVParseError(Exception):
    """Safe, classified CV processing failure (no raw CV content)."""

    code = "parse_failed"
    retryable = False

    def __init__(self, code: str | None = None):
        if code:
            self.code = code
        super().__init__(self.code)


class FileTooLargeError(CVParseError):
    code = "file_too_large"


class UnsupportedFileError(CVParseError):
    code = "unsupported_file"


class CorruptedFileError(CVParseError):
    code = "corrupted_file"


class EncryptedFileError(CVParseError):
    code = "encrypted_file"


class EmptyDocumentError(CVParseError):
    code = "empty_document"


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{7,}\d)(?!\d)")
_URL_RE = re.compile(r"https?://\S+", re.I)
_HTML_TAG_BLOCK_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1\s*>")
_HTML_TAG_RE = re.compile(r"(?s)<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")

_MONTHS = {
    "jan": 1,
    "january": 1,
    "januari": 1,
    "feb": 2,
    "february": 2,
    "februari": 2,
    "mar": 3,
    "march": 3,
    "maret": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mei": 5,
    "jun": 6,
    "june": 6,
    "juni": 6,
    "jul": 7,
    "july": 7,
    "juli": 7,
    "aug": 8,
    "august": 8,
    "agu": 8,
    "agustus": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "okt": 10,
    "oktober": 10,
    "nov": 11,
    "november": 11,
    "nop": 11,
    "nopember": 11,
    "dec": 12,
    "december": 12,
    "des": 12,
    "desember": 12,
}
_MONTH_TOKEN = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")"
_YEAR_TOKEN = r"(?:19|20)\d{2}"
_DATE_TOKEN = (
    rf"(?:{_MONTH_TOKEN}\.?\s*,?\s*{_YEAR_TOKEN}"
    rf"|(?:0?[1-9]|1[0-2])/{_YEAR_TOKEN}"
    rf"|{_YEAR_TOKEN})"
)
_PRESENT_TOKEN = r"(?:present|current|now|sekarang|kini)"
_DATE_RANGE_RE = re.compile(
    rf"(?P<start>{_DATE_TOKEN})\s*(?:[-–—]|to|until|through|sampai|s/d|hingga)\s*"
    rf"(?P<end>{_DATE_TOKEN}|{_PRESENT_TOKEN})",
    re.I,
)
_SINGLE_DATE_RE = re.compile(rf"\b{_DATE_TOKEN}\b", re.I)

_SECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "summary",
        re.compile(
            r"^(?:(?:professional|career|executive)\s+)?(?:summary|profile|objective)"
            r"(?:\s+statement)?$|^(?:ringkasan|profil|tentang\s+saya)(?:\s+(?:singkat|profesional))?$",
            re.I,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:(?:work|professional|relevant|employment|industry)\s+)?"
            r"(?:experience|history|employment)$|^(?:pengalaman|riwayat\s+pekerjaan)(?:\s+kerja)?$",
            re.I,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(?:education|academic(?:\s+background)?|educational\s+background"
            r"|pendidikan|riwayat\s+pendidikan|latar\s+belakang\s+pendidikan)$",
            re.I,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:(?:technical|professional|core|key|hard|soft)\s+)*"
            r"(?:skills|competencies|competency|expertise)(?:\s+(?:&\s+)?(?:tools|technologies))?$"
            r"|^(?:keahlian|keterampilan|kompetensi|kemampuan)(?:\s+(?:teknis|profesional))?$",
            re.I,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:(?:personal|key|selected|academic|side)\s+)?(?:projects?|portfolio)$"
            r"|^(?:proyek|portofolio)(?:\s+(?:pribadi|utama))?$",
            re.I,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:certifications?|certificates?|licenses?\s*(?:&|and)\s*certifications?"
            r"|training|sertifikasi|sertifikat|pelatihan)$",
            re.I,
        ),
    ),
    (
        "achievements",
        re.compile(
            r"^(?:achievements?|awards?|honors?|accomplishments?"
            r"|prestasi|penghargaan|pencapaian)$",
            re.I,
        ),
    ),
)

_BULLET_RE = re.compile(r"^\s*(?:[-*•·▪◦‣–—]+|\d+[.)])\s*")
_SKILL_LEXICON = (
    "Python",
    "Go",
    "JavaScript",
    "TypeScript",
    "Java",
    "Kotlin",
    "PHP",
    "C++",
    "C#",
    ".NET",
    "SQL",
    "PostgreSQL",
    "MySQL",
    "MongoDB",
    "Redis",
    "Docker",
    "Kubernetes",
    "AWS",
    "GCP",
    "Azure",
    "Git",
    "Linux",
    "REST",
    "GraphQL",
    "React",
    "Vue",
    "Svelte",
    "Node.js",
    "FastAPI",
    "Django",
    "Flask",
    "Laravel",
    "Excel",
    "Tableau",
    "Power BI",
    "Figma",
    "Agile",
    "Scrum",
    "Machine Learning",
    "Data Analysis",
    "Project Management",
    "Communication",
    "Leadership",
)


def sanitize_text(text: str) -> str:
    """Normalize text and strip control/HTML artifacts; never log the result."""
    if not text:
        return ""
    value = text.replace("\r\n", "\n").replace("\r", "\n")
    value = _HTML_TAG_BLOCK_RE.sub(" ", value)
    value = _HTML_TAG_RE.sub(" ", value)
    value = html.unescape(value)
    value = unicodedata.normalize("NFKC", value)
    value = _ZERO_WIDTH_RE.sub("", value)
    value = value.replace("\u00a0", " ").replace("\f", "\n").replace("\v", "\n")
    value = "".join(
        ch if ch in "\n\t" or (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in value
    )
    lines: list[str] = []
    blank = False
    for raw_line in value.split("\n"):
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            if lines and not blank:
                lines.append("")
            blank = True
            continue
        lines.append(line)
        blank = False
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)[:MAX_TEXT_CHARS].rstrip()


def redact_contact_info(text: str) -> str:
    """Redact emails, phone-like numbers, and URLs from snippets/facts."""

    def _phone(match: re.Match[str]) -> str:
        digits = sum(ch.isdigit() for ch in match.group(0))
        return "[phone]" if digits >= 9 else match.group(0)

    value = _EMAIL_RE.sub("[email]", text)
    value = _URL_RE.sub("[url]", value)
    value = _PHONE_RE.sub(_phone, value)
    return value


def _extract_pdf_text(data: bytes) -> str:
    if not data.lstrip().startswith(b"%PDF-"):
        if _looks_like_ole(data):
            raise _ole_error(data)
        raise CorruptedFileError("corrupted_file")
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency declared
        raise CorruptedFileError("pdf_support_unavailable") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - parser exceptions vary
        raise CorruptedFileError("corrupted_file") from exc
    if getattr(reader, "is_encrypted", False):
        raise EncryptedFileError("encrypted_file")
    try:
        page_texts = [page.extract_text() or "" for page in reader.pages]
    except Exception as exc:  # noqa: BLE001
        if getattr(reader, "is_encrypted", False):
            raise EncryptedFileError("encrypted_file") from exc
        raise CorruptedFileError("corrupted_file") from exc
    text = "\n\n".join(page_texts)
    if not text.strip():
        raise EmptyDocumentError("empty_document")
    return text


def _looks_like_ole(data: bytes) -> bool:
    return data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")


def _ole_error(data: bytes) -> CVParseError:
    encrypted_markers = (
        "EncryptedPackage".encode("utf-16-le"),
        "EncryptionInfo".encode("utf-16-le"),
        b"EncryptedPackage",
        b"EncryptionInfo",
    )
    if any(marker in data for marker in encrypted_markers):
        return EncryptedFileError("encrypted_file")
    return UnsupportedFileError("unsupported_file")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for elem in paragraph.iter():
        tag = _local_tag(elem.tag)
        if tag == "t" and elem.text:
            parts.append(elem.text)
        elif tag == "tab":
            parts.append(" ")
        elif tag in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts).strip()


def _docx_table_text(table: ET.Element) -> list[str]:
    rows: list[str] = []
    for row in table.iter():
        if _local_tag(row.tag) != "tr":
            continue
        cells: list[str] = []
        for cell in list(row):
            if _local_tag(cell.tag) != "tc":
                continue
            cell_parts = [
                _docx_paragraph_text(p)
                for p in cell.iter()
                if _local_tag(p.tag) == "p"
            ]
            cell_text = " ".join(part for part in cell_parts if part)
            if cell_text:
                cells.append(cell_text)
        if cells:
            rows.append(" | ".join(cells))
    return rows


def _docx_body_text(body: ET.Element) -> list[str]:
    lines: list[str] = []
    for child in list(body):
        tag = _local_tag(child.tag)
        if tag == "p":
            text = _docx_paragraph_text(child)
            if text:
                lines.append(text)
        elif tag == "tbl":
            lines.extend(_docx_table_text(child))
        else:
            for p in child.iter():
                if _local_tag(p.tag) == "p":
                    text = _docx_paragraph_text(p)
                    if text:
                        lines.append(text)
    return lines


def _extract_docx_text(data: bytes) -> str:
    if _looks_like_ole(data):
        raise _ole_error(data)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            names = {info.filename for info in infos}
            if "word/document.xml" not in names:
                if any(info.flag_bits & 0x1 for info in infos):
                    raise EncryptedFileError("encrypted_file")
                raise UnsupportedFileError("unsupported_file")
            document_info = archive.getinfo("word/document.xml")
            if document_info.flag_bits & 0x1:
                raise EncryptedFileError("encrypted_file")
            if document_info.file_size > 10 * 1024 * 1024:
                raise CorruptedFileError("corrupted_file")
            xml_bytes = archive.read("word/document.xml")
    except CVParseError:
        raise
    except zipfile.BadZipFile as exc:
        raise CorruptedFileError("corrupted_file") from exc
    except Exception as exc:  # noqa: BLE001 - zip errors vary
        raise CorruptedFileError("corrupted_file") from exc
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise CorruptedFileError("corrupted_file") from exc
    body = None
    for elem in root.iter():
        if _local_tag(elem.tag) == "body":
            body = elem
            break
    if body is None:
        raise CorruptedFileError("corrupted_file")
    text = "\n".join(_docx_body_text(body))
    if not text.strip():
        raise EmptyDocumentError("empty_document")
    return text


def extract_text(data: bytes, mime_type: str | None = None) -> str:
    """Extract text from PDF/DOCX bytes; raises classified CVParseError."""
    if len(data) > MAX_CV_BYTES:
        raise FileTooLargeError("file_too_large")
    if not data:
        raise EmptyDocumentError("empty_document")

    mime = (mime_type or "").split(";", 1)[0].strip().lower()
    pdf_mime = "application/pdf"
    docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    generic_mime = {"", "application/octet-stream"}
    if mime not in {pdf_mime, docx_mime, *generic_mime}:
        raise UnsupportedFileError("unsupported_file")

    if mime == pdf_mime:
        if not data.lstrip().startswith(b"%PDF-"):
            raise CorruptedFileError("corrupted_file")
        extracted = _extract_pdf_text(data)
    elif mime == docx_mime:
        if _looks_like_ole(data):
            raise _ole_error(data)
        if not (data.startswith(b"PK\x03\x04") or data.startswith(b"PK\x05\x06")):
            raise CorruptedFileError("corrupted_file")
        extracted = _extract_docx_text(data)
    elif data.lstrip().startswith(b"%PDF-"):
        extracted = _extract_pdf_text(data)
    elif data.startswith(b"PK\x03\x04") or data.startswith(b"PK\x05\x06"):
        extracted = _extract_docx_text(data)
    elif _looks_like_ole(data):
        raise _ole_error(data)
    else:
        raise UnsupportedFileError("unsupported_file")
    cleaned = sanitize_text(extracted)
    if not cleaned or not any(ch.isalnum() for ch in cleaned):
        raise EmptyDocumentError("empty_document")
    return cleaned


def _heading_kind(line: str) -> str | None:
    raw = line.strip()
    if not raw or len(raw) > 60:
        return None
    raw = re.sub(r"^(?:[#>*•·▪◦‣–—-]+\s*)+", "", raw)
    raw = re.sub(r"^\d+[.)]\s+", "", raw)
    norm = re.sub(r"\s+", " ", raw).strip(" :：.-").lower()
    if not norm:
        return None
    for kind, pattern in _SECTION_PATTERNS:
        if pattern.match(norm):
            return kind
    return None


def _split_sections(text: str) -> tuple[list[str], dict[str, list[str]]]:
    header: list[str] = []
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.split("\n"):
        inline_kind = None
        inline_content = ""
        if ":" in line:
            left, right = line.split(":", 1)
            if right.strip():
                inline_kind = _heading_kind(left + ":")
                inline_content = right.strip()
        if inline_kind is not None:
            current = inline_kind
            sections.setdefault(current, [])
            sections[current].append(inline_content)
            continue
        kind = _heading_kind(line)
        if kind is not None:
            current = kind
            sections.setdefault(current, [])
            continue
        if current is None:
            header.append(line)
        else:
            sections[current].append(line)
    return header, sections


def _strip_bullet(line: str) -> str:
    return _BULLET_RE.sub("", line, count=1).strip()


def _is_bullet(line: str) -> bool:
    return bool(_BULLET_RE.match(line))


def _clean_text_field(value: str, limit: int) -> str:
    cleaned = sanitize_text(value)
    cleaned = redact_contact_info(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–—|,;:")
    if len(cleaned) > limit:
        return cleaned[: limit - 3].rstrip() + "..."
    return cleaned


def _snippet(text: str, limit: int = 240) -> str:
    return _clean_text_field(text, limit)


def _parse_date_token(token: str) -> tuple[date | None, bool]:
    value = token.strip().lower().rstrip(".")
    if value in {"present", "current", "now", "sekarang", "kini"}:
        return None, True
    match = re.fullmatch(r"([a-z]+)\.?\s*,?\s*((?:19|20)\d{2})", value)
    if match:
        month = _MONTHS.get(match.group(1))
        if month is not None:
            return date(int(match.group(2)), month, 1), False
    match = re.fullmatch(r"(0?[1-9]|1[0-2])/((?:19|20)\d{2})", value)
    if match:
        return date(int(match.group(2)), int(match.group(1)), 1), False
    match = re.fullmatch(r"((?:19|20)\d{2})", value)
    if match:
        return date(int(match.group(1)), 1, 1), False
    return None, False


def _parse_dates(text: str) -> tuple[str | None, str | None, bool]:
    match = _DATE_RANGE_RE.search(text)
    if match:
        start, _ = _parse_date_token(match.group("start"))
        end, is_current = _parse_date_token(match.group("end"))
        if is_current:
            end = None
        if start and end and end < start:
            start, end = end, start
        return (
            start.isoformat() if start else None,
            end.isoformat() if end else None,
            is_current,
        )
    single = _SINGLE_DATE_RE.search(text)
    if single:
        start, is_current = _parse_date_token(single.group(0))
        return (start.isoformat() if start else None, None, is_current)
    return None, None, False


def _split_blocks(lines: list[str], *, single_line_items: bool = False) -> list[list[str]]:
    cleaned = [line.rstrip() for line in lines]
    while cleaned and not cleaned[0].strip():
        cleaned.pop(0)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    if not cleaned:
        return []
    if single_line_items and any(_is_bullet(line) for line in cleaned):
        return [[line] for line in cleaned if line.strip()]

    raw_blocks: list[list[str]] = []
    current: list[str] = []
    for line in cleaned:
        if not line.strip():
            if current:
                raw_blocks.append(current)
                current = []
            continue
        current.append(line)
    if current:
        raw_blocks.append(current)

    if single_line_items:
        return [[line] for block in raw_blocks for line in block if line.strip()]

    split_blocks: list[list[str]] = []
    for block in raw_blocks:
        date_lines = [
            idx
            for idx, line in enumerate(block)
            if not _is_bullet(line) and _DATE_RANGE_RE.search(line)
        ]
        if len(date_lines) <= 1:
            split_blocks.append(block)
            continue
        starts = [0]
        for idx in date_lines[1:]:
            start = idx
            if idx > 0 and not _is_bullet(block[idx - 1]) and not _DATE_RANGE_RE.search(block[idx - 1]):
                start = idx - 1
            if start > starts[-1]:
                starts.append(start)
        starts.append(len(block))
        for start, end in zip(starts, starts[1:], strict=False):
            piece = block[start:end]
            if any(line.strip() for line in piece):
                split_blocks.append(piece)
    return split_blocks


def _strip_dates(text: str) -> str:
    value = _DATE_RANGE_RE.sub(" ", text)
    return _SINGLE_DATE_RE.sub(" ", value)


def _entry_from_block(kind: str, block: list[str]) -> dict[str, object] | None:
    header_lines: list[str] = []
    bullets: list[str] = []
    in_bullets = False
    for line in block:
        if _is_bullet(line):
            in_bullets = True
            cleaned = _strip_bullet(line)
            if cleaned:
                bullets.append(cleaned)
            continue
        if in_bullets and bullets:
            bullets[-1] = f"{bullets[-1]} {line.strip()}"
            continue
        if line.strip():
            header_lines.append(line.strip())
    if not header_lines and not bullets:
        return None
    if not bullets and len(header_lines) > 2 and kind in {"experience", "education", "project"}:
        bullets = header_lines[2:]
        header_lines = header_lines[:2]

    combined = "\n".join(block)
    start_date, end_date, is_current = _parse_dates(combined)
    segments: list[str] = []
    for line in header_lines:
        stripped = _strip_dates(line)
        stripped = re.sub(r"\s+", " ", stripped).strip(" -–—|,;()")
        if not stripped:
            continue
        parts = [
            part.strip(" -–—|,;()")
            for part in re.split(r"\s*[|·•]\s*", stripped)
            if part.strip(" -–—|,;()")
        ]
        segments.extend(parts)
    if len(segments) == 1:
        match = re.match(r"^(.+?)\s+(?:at|di)\s+(.+)$", segments[0], re.I)
        if match:
            segments = [match.group(1).strip(), match.group(2).strip()]

    title = _clean_text_field(segments[0], 180) if segments else ""
    organization = _clean_text_field(segments[1], 180) if len(segments) > 1 else ""
    location = _clean_text_field(segments[2], 120) if len(segments) > 2 else ""
    cleaned_bullets = []
    for bullet in bullets[:8]:
        value = _clean_text_field(bullet, 300)
        if value:
            cleaned_bullets.append(value)
    if not title and not cleaned_bullets:
        return None
    confidence = 0.85 if title and (organization or start_date) else (0.75 if title else 0.6)
    return {
        "kind": kind,
        "category": kind,
        "title": title or None,
        "organization": organization or None,
        "location": location or None,
        "start_date": start_date,
        "end_date": end_date,
        "is_current": is_current,
        "bullets": cleaned_bullets,
        "skills": [],
        "source_snippet": _snippet(combined),
        "confidence": confidence,
    }


def _line_item(kind: str, line: str) -> dict[str, object] | None:
    value = _strip_bullet(line)
    if not value:
        return None
    start_date, end_date, is_current = _parse_dates(value)
    title = _clean_text_field(_strip_dates(value), 220)
    if not title:
        return None
    return {
        "kind": kind,
        "category": kind,
        "title": title,
        "organization": None,
        "location": None,
        "start_date": start_date,
        "end_date": end_date,
        "is_current": is_current,
        "bullets": [],
        "skills": [],
        "source_snippet": _snippet(value),
        "confidence": 0.8 if start_date else 0.7,
    }


def _summary_candidate(text: str, confidence: float) -> dict[str, object] | None:
    cleaned = _clean_text_field(text, 600)
    if not cleaned:
        return None
    return {
        "kind": "summary",
        "category": "summary",
        "title": None,
        "organization": None,
        "location": None,
        "start_date": None,
        "end_date": None,
        "is_current": False,
        "bullets": [cleaned],
        "skills": [],
        "source_snippet": _snippet(cleaned),
        "confidence": confidence,
    }


def _extract_skills(lines: list[str], full_text: str) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []
    seen: set[str] = set()
    lines = [line for line in lines if line.strip()]
    if lines:
        for line in lines:
            raw = _strip_bullet(line)
            if not raw:
                continue
            if ":" in raw:
                raw = raw.split(":", 1)[1]
            for token in re.split(r"[,;|•·]|\s{2,}", raw):
                skill = _clean_text_field(token, 60).strip(" -–—.")
                if not skill or len(skill) > 50 or not any(ch.isalpha() for ch in skill):
                    continue
                key = skill.casefold()
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(
                    {
                        "kind": "skill",
                        "category": "skill",
                        "title": skill,
                        "organization": None,
                        "location": None,
                        "start_date": None,
                        "end_date": None,
                        "is_current": False,
                        "bullets": [],
                        "skills": [skill],
                        "source_snippet": _snippet(line),
                        "confidence": 0.9,
                    }
                )
                if len(candidates) >= 50:
                    return candidates
        return candidates

    matches: list[tuple[int, str]] = []
    for skill in _SKILL_LEXICON:
        pattern = re.compile(rf"(?<![A-Za-z0-9+#.]){re.escape(skill)}(?![A-Za-z0-9+#])", re.I)
        match = pattern.search(full_text)
        if match:
            matches.append((match.start(), skill))
    for _, skill in sorted(matches):
        key = skill.casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(
            {
                "kind": "skill",
                "category": "skill",
                "title": skill,
                "organization": None,
                "location": None,
                "start_date": None,
                "end_date": None,
                "is_current": False,
                "bullets": [],
                "skills": [skill],
                "source_snippet": _snippet(skill),
                "confidence": 0.6,
            }
        )
        if len(candidates) >= 30:
            break
    return candidates


def _stable_identity(candidate: dict[str, object]) -> str:
    def norm(value: object) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip().casefold()

    bullets = candidate.get("bullets")
    skills = candidate.get("skills")
    if not isinstance(bullets, list):
        bullets = []
    if not isinstance(skills, list):
        skills = []
    parts = [
        norm(candidate.get("title")),
        norm(candidate.get("organization")),
        norm(candidate.get("location")),
        norm(candidate.get("start_date")),
        norm(candidate.get("end_date")),
        "1" if candidate.get("is_current") else "0",
        norm(" ".join(str(item) for item in bullets)),
        norm(",".join(sorted(str(item) for item in skills))),
    ]
    return "|".join(parts)


def candidate_id(
    user_id: str,
    parser_version: str,
    kind: str,
    identity: str,
) -> str:
    seed = f"{user_id}|{parser_version}|{kind}|{identity}"
    return str(uuid.uuid5(CANDIDATE_NAMESPACE, seed))


def _fallback_summary(text: str) -> dict[str, object] | None:
    lines = [
        line.strip()
        for line in text.split("\n")
        if line.strip()
        and not _EMAIL_RE.search(line)
        and not re.fullmatch(r"[\d\s+().-]{7,}", line.strip())
    ]
    body = " ".join(lines[:4])
    if not body:
        return None
    sentences = re.split(r"(?<=[.!?])\s+", redact_contact_info(body))
    summary = " ".join(sentences[:2]).strip()
    return _summary_candidate(summary, 0.4)


def generate_fact_candidates(
    text: str,
    *,
    user_id: str,
    cv_sha256: str,
    parser_version: str = DEFAULT_PARSER_VERSION,
) -> list[dict[str, object]]:
    """Deterministically extract pending fact candidates from sanitized CV text."""
    del cv_sha256  # stored on proposals; candidate IDs stay stable across CV revisions
    clean = sanitize_text(text)
    if not clean or not any(ch.isalnum() for ch in clean):
        raise EmptyDocumentError("empty_document")

    header, sections = _split_sections(clean)
    raw_candidates: list[dict[str, object]] = []

    summary_lines = [line for line in sections.get("summary", []) if line.strip()]
    if summary_lines:
        summary_text = " ".join(line.strip() for line in summary_lines)
        summary = _summary_candidate(redact_contact_info(summary_text), 0.8)
        if summary:
            raw_candidates.append(summary)

    raw_candidates.extend(_extract_skills(sections.get("skills", []), clean))

    for kind in ("experience", "education", "project"):
        lines = sections.get(kind, [])
        for block in _split_blocks(lines):
            candidate = _entry_from_block(kind, block)
            if candidate:
                raw_candidates.append(candidate)

    for kind in ("certification", "achievement"):
        section_name = "certifications" if kind == "certification" else "achievements"
        lines = sections.get(section_name, [])
        for block in _split_blocks(lines, single_line_items=True):
            for line in block:
                candidate = _line_item(kind, line)
                if candidate:
                    raw_candidates.append(candidate)

    if not raw_candidates:
        fallback = _fallback_summary(clean)
        if fallback:
            raw_candidates.append(fallback)
    elif not any(candidate["kind"] == "summary" for candidate in raw_candidates):
        fallback = _fallback_summary(" ".join(header) if header else clean)
        if fallback and not any(candidate["kind"] == "summary" for candidate in raw_candidates):
            # Keep fallback summary only when a short header exists; avoids
            # duplicating section content as a summary.
            if header and len(str(fallback["source_snippet"])) <= 240:
                raw_candidates.insert(0, fallback)

    if not raw_candidates:
        raise EmptyDocumentError("empty_document")

    result: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for candidate in raw_candidates:
        kind = str(candidate["kind"])
        if kind not in FACT_KINDS:
            continue
        identity = _stable_identity(candidate)
        cid = candidate_id(user_id, parser_version, kind, identity)
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        result.append({**candidate, "id": cid})
        if len(result) >= MAX_CANDIDATES:
            break
    if not result:
        raise EmptyDocumentError("empty_document")
    return result

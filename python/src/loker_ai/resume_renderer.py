"""ATS-friendly single-column HTML/CSS and PDF rendering for tailored resumes.

WeasyPrint is preferred when its native Pango stack is available; Typst is the
bundled pure-wheel fallback so production containers still render selectable
PDFs without Chromium. All resume text is HTML-escaped and rendered as plain
semantic markup (no tables for layout, no icon fonts, no external assets).
"""

from __future__ import annotations

import html as html_lib
import os
from typing import Any

from .config import resume_pdf_engine
from .resume_templates import (
    DEFAULT_TEMPLATE,
    TenantTemplate,
    TenantTemplateRepository,
    default_template_repository,
)

_SECTION_ORDER = (
    "summary",
    "experience",
    "project",
    "education",
    "certification",
    "achievement",
)
_SECTION_LABEL_KEYS = {
    "summary": "summary",
    "experience": "experience",
    "project": "project",
    "education": "education",
    "certification": "certification",
    "achievement": "achievement",
}


class ResumeRenderError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _header_value(header: dict[str, Any], field: str) -> str:
    if not isinstance(header, dict):
        return ""
    return _text(header.get(field))


def _placeholder_label(content: dict[str, Any], field: str, fallback: str) -> str:
    raw = content.get("placeholders")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and str(item.get("field") or "") == field:
                label = _text(item.get("label"))
                if label:
                    return label
    return fallback


def _display_header(content: dict[str, Any]) -> dict[str, str]:
    raw_header = content.get("header")
    header = raw_header if isinstance(raw_header, dict) else {}
    labels = {
        "full_name": "Add your full name",
        "headline": "Add a headline",
        "email": "Add your email",
        "phone": "Add your phone number",
        "location": "Add your location",
        "portfolio_url": "Add a portfolio URL",
        "linkedin_url": "Add a LinkedIn URL",
    }
    out: dict[str, str] = {}
    for field, fallback in labels.items():
        value = _header_value(header, field)
        if not value and field in {"full_name", "email", "phone", "location"}:
            value = f"[{_placeholder_label(content, field, fallback)}]"
        out[field] = value
    return out


def _date_range(section: dict[str, Any], labels: dict[str, str]) -> str:
    start = _text(section.get("start_date"))
    end = _text(section.get("end_date"))
    is_current = bool(section.get("is_current"))
    if start and (end or is_current):
        return f"{start} – {end or labels.get('present', 'Present')}"
    return start or end


def _ordered_sections(content: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    raw = content.get("sections")
    sections = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    grouped: dict[str, list[dict[str, Any]]] = {}
    for section in sections:
        kind = _text(section.get("kind")).lower()
        if kind not in grouped:
            grouped[kind] = []
        grouped[kind].append(section)
    ordered: list[tuple[str, list[dict[str, Any]]]] = []
    for kind in _SECTION_ORDER:
        if kind == "summary":
            continue
        if grouped.get(kind):
            ordered.append((kind, grouped[kind]))
    for kind, items in grouped.items():
        if kind not in _SECTION_ORDER:
            ordered.append((kind, items))
    return ordered


def render_resume_html(
    content: dict[str, Any] | None,
    *,
    tenant: str | None = None,
    templates: TenantTemplateRepository | None = None,
) -> str:
    """Render a standalone ATS-friendly single-column HTML resume."""
    content = content if isinstance(content, dict) else {}
    repo = templates or default_template_repository
    template = repo.get(tenant)
    header = _display_header(content)
    labels = template.labels
    bullets_all: list[str] = []
    for _, sections in _ordered_sections(content):
        for section in sections:
            raw_bullets = section.get("bullets")
            if not isinstance(raw_bullets, list):
                continue
            for bullet in raw_bullets:
                if isinstance(bullet, dict):
                    bullets_all.append(_text(bullet.get("text")))
                else:
                    bullets_all.append(_text(bullet))

    raw_summary = content.get("summary")
    summary = raw_summary if isinstance(raw_summary, dict) else {}
    summary_text = _text(summary.get("text"))
    skills_raw = content.get("skills")
    skills = [str(item).strip() for item in skills_raw if str(item).strip()] if isinstance(skills_raw, list) else []

    css = f"""
@page {{ size: A4 portrait; margin: 14mm 16mm; }}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; padding: 0; background: {template.canvas}; color: {template.ink}; }}
body {{ font-family: {template.font_sans}; font-size: 10.5pt; line-height: 1.42; }}
.sheet {{ max-width: 190mm; margin: 0 auto; background: {template.surface}; padding: 14mm 16mm; }}
.name {{ margin: 0; font-family: {template.font_heading}; font-size: 23pt; line-height: 1.12; font-weight: 700; letter-spacing: -0.02em; color: {template.ink}; }}
.headline {{ margin: 3pt 0 0; font-size: 11pt; font-weight: 600; color: {template.primary}; }}
.contact {{ margin: 7pt 0 0; color: {template.muted}; font-size: 9.5pt; }}
.placeholder {{ color: #B45309; }}
.rule {{ border: 0; border-top: 1.5pt solid {template.primary}; margin: 11pt 0 0; }}
section {{ margin-top: 11pt; }}
h2 {{ margin: 0 0 4pt; font-family: {template.font_heading}; font-size: 9.5pt; font-weight: 700; letter-spacing: 0.09em; text-transform: uppercase; color: {template.primary}; }}
.item {{ margin-top: 6pt; break-inside: avoid; }}
.item:first-child {{ margin-top: 0; }}
.item-head {{ margin: 0; font-size: 10.5pt; font-weight: 700; color: {template.ink}; }}
.item-sub {{ margin: 1pt 0 0; font-size: 9.5pt; color: {template.muted}; }}
p {{ margin: 2pt 0 0; }}
ul {{ margin: 3pt 0 0; padding-left: 13pt; }}
li {{ margin: 1.5pt 0; }}
.skills {{ margin: 2pt 0 0; }}
@media print {{ html, body {{ background: #FFFFFF; }} .sheet {{ padding: 0; max-width: none; }} }}
""".strip()

    parts: list[str] = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html_lib.escape(header.get('full_name') or template.brand_name)} — Resume</title>",
        f"<style>{css}</style>",
        "</head>",
        "<body>",
        '<main class="sheet">',
        "<header>",
        f'<h1 class="name">{html_lib.escape(header.get("full_name") or "[Add your full name]")}</h1>',
    ]
    if header.get("headline"):
        parts.append(f'<p class="headline">{html_lib.escape(header["headline"])}</p>')
    contact_parts: list[str] = []
    for field in ("email", "phone", "location", "portfolio_url", "linkedin_url"):
        value = header.get(field, "")
        if value:
            contact_parts.append(html_lib.escape(value))
    if contact_parts:
        parts.append(f'<p class="contact">{" · ".join(contact_parts)}</p>')
    parts.append('<hr class="rule">')
    parts.append("</header>")

    if summary_text:
        parts.append("<section>")
        parts.append(f"<h2>{html_lib.escape(labels.get('summary', 'Summary'))}</h2>")
        parts.append(f"<p>{html_lib.escape(summary_text)}</p>")
        parts.append("</section>")

    for kind, sections in _ordered_sections(content):
        parts.append("<section>")
        parts.append(f"<h2>{html_lib.escape(labels.get(_SECTION_LABEL_KEYS.get(kind, kind), kind.title()))}</h2>")
        for section in sections:
            org = _text(section.get("organization"))
            title = _text(section.get("title"))
            location = _text(section.get("location"))
            dates = _date_range(section, labels)
            heading = title or org or kind.title()
            if title and org and title.casefold() != org.casefold():
                heading = f"{title} — {org}"
            parts.append('<div class="item">')
            parts.append(f'<p class="item-head">{html_lib.escape(heading)}</p>')
            sub_parts = [part for part in (location, dates) if part]
            if sub_parts:
                parts.append(f'<p class="item-sub">{html_lib.escape(" · ".join(sub_parts))}</p>')
            raw_bullets = section.get("bullets")
            if isinstance(raw_bullets, list) and raw_bullets:
                parts.append("<ul>")
                for bullet in raw_bullets:
                    text = _text(bullet.get("text")) if isinstance(bullet, dict) else _text(bullet)
                    if text:
                        parts.append(f"<li>{html_lib.escape(text)}</li>")
                parts.append("</ul>")
            parts.append("</div>")
        parts.append("</section>")

    if skills:
        parts.append("<section>")
        parts.append(f"<h2>{html_lib.escape(labels.get('skills', 'Skills'))}</h2>")
        parts.append(f'<p class="skills">{html_lib.escape(", ".join(skills))}</p>')
        parts.append("</section>")

    parts.extend(["</main>", "</body>", "</html>"])
    return "\n".join(parts)


def _typst_escape(value: str) -> str:
    escaped = value.replace("\\", "\\\\")
    for char in ("#", "*", "_", "`", "$", "@", "[", "]", "<", ">", "=", "-", "+"):
        escaped = escaped.replace(char, "\\" + char)
    return " ".join(escaped.split())


def _render_pdf_weasyprint(html: str) -> bytes:
    from weasyprint import HTML  # lazy: may fail when native Pango libs are absent

    pdf = HTML(string=html).write_pdf()
    if not isinstance(pdf, (bytes, bytearray)) or not bytes(pdf).startswith(b"%PDF"):
        raise ResumeRenderError("pdf_render_failed")
    return bytes(pdf)


def _render_pdf_typst(content: dict[str, Any], template: TenantTemplate) -> bytes:
    try:
        import typst
    except Exception as exc:  # pragma: no cover - dependency is declared
        raise ResumeRenderError("typst_unavailable") from exc

    header = _display_header(content)
    labels = template.labels
    lines: list[str] = [
        '#set page(paper: "a4", margin: (x: 16mm, y: 14mm))',
        f'#set text(size: 10pt, fill: rgb("{template.ink}"))',
        '#set par(leading: 0.62em)',
    ]

    def add(line: str = "") -> None:
        lines.append(line)

    add(f'#text(size: 21pt, weight: "bold")[{_typst_escape(header.get("full_name") or "[Add your full name]")}]')
    if header.get("headline"):
        add(f'#text(size: 11pt, weight: "semibold", fill: rgb("{template.primary}"))[{_typst_escape(header["headline"])}]')
    contact = " · ".join(
        header.get(field, "")
        for field in ("email", "phone", "location", "portfolio_url", "linkedin_url")
        if header.get(field)
    )
    if contact:
        add(f'#text(size: 9pt, fill: rgb("{template.muted}"))[{_typst_escape(contact)}]')
    add(f'#line(length: 100%, stroke: 0.8pt + rgb("{template.primary}"))')
    add('')

    raw_summary = content.get("summary")
    summary = raw_summary if isinstance(raw_summary, dict) else {}
    summary_text = _text(summary.get("text"))
    if summary_text:
        add(f'#text(size: 9pt, weight: "bold", fill: rgb("{template.primary}"))[{_typst_escape(labels.get("summary", "Summary").upper())}]')
        add(_typst_escape(summary_text))
        add('')

    for kind, sections in _ordered_sections(content):
        add(f'#text(size: 9pt, weight: "bold", fill: rgb("{template.primary}"))[{_typst_escape(labels.get(_SECTION_LABEL_KEYS.get(kind, kind), kind.title()).upper())}]')
        for section in sections:
            org = _text(section.get("organization"))
            title = _text(section.get("title"))
            location = _text(section.get("location"))
            dates = _date_range(section, labels)
            heading = title or org or kind.title()
            if title and org and title.casefold() != org.casefold():
                heading = f"{title} — {org}"
            add(f'#text(weight: "bold")[{_typst_escape(heading)}]')
            sub_parts = [part for part in (location, dates) if part]
            if sub_parts:
                add(f'#text(size: 9pt, fill: rgb("{template.muted}"))[{_typst_escape(" · ".join(sub_parts))}]')
            raw_bullets = section.get("bullets")
            if isinstance(raw_bullets, list):
                for bullet in raw_bullets:
                    text = _text(bullet.get("text")) if isinstance(bullet, dict) else _text(bullet)
                    if text:
                        add(f"- {_typst_escape(text)}")
            add('')

    skills_raw = content.get("skills")
    skills = [str(item).strip() for item in skills_raw if str(item).strip()] if isinstance(skills_raw, list) else []
    if skills:
        add(f'#text(size: 9pt, weight: "bold", fill: rgb("{template.primary}"))[{_typst_escape(labels.get("skills", "Skills").upper())}]')
        add(_typst_escape(", ".join(skills)))

    source = "\n".join(lines).encode("utf-8")
    try:
        pdf = typst.compile(source, format="pdf")
    except Exception as exc:  # noqa: BLE001 - do not leak resume content in errors
        raise ResumeRenderError("pdf_render_failed") from exc
    if not isinstance(pdf, (bytes, bytearray)) or not bytes(pdf).startswith(b"%PDF"):
        raise ResumeRenderError("pdf_render_failed")
    return bytes(pdf)


def render_resume_pdf(
    content: dict[str, Any] | None,
    *,
    tenant: str | None = None,
    templates: TenantTemplateRepository | None = None,
    engine: str | None = None,
) -> bytes:
    """Render the resume to PDF; prefer WeasyPrint, fall back to Typst."""
    content = content if isinstance(content, dict) else {}
    repo = templates or default_template_repository
    template = repo.get(tenant)
    html = render_resume_html(content, tenant=tenant, templates=repo)
    selected = (engine or resume_pdf_engine(os.environ) or "auto").lower()
    if selected in {"auto", "weasyprint"}:
        try:
            return _render_pdf_weasyprint(html)
        except ResumeRenderError:
            raise
        except Exception as exc:  # noqa: BLE001 - missing native libs or engine errors
            if selected == "weasyprint":
                raise ResumeRenderError("pdf_engine_unavailable") from exc
    if selected in {"auto", "typst"}:
        return _render_pdf_typst(content, template)
    raise ResumeRenderError("pdf_engine_unavailable")


__all__ = [
    "DEFAULT_TEMPLATE",
    "ResumeRenderError",
    "render_resume_html",
    "render_resume_pdf",
]

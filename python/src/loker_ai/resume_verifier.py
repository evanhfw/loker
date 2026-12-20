"""Deterministic guardrail for tailored resumes.

Every bullet must point to an approved fact. Companies, dates, metrics/numbers,
and skills are checked against the approved fact bank; unsupported claims are
returned as red findings and missing user-provided fields as yellow findings.
No LLM calls or network access happen here.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

VERIFIER_VERSION = "fact-check-v1"

_SEVERITY_RED = "red"
_SEVERITY_YELLOW = "yellow"

# Numbers with optional percent/currency/scale suffixes. We compare normalized
# tokens so "40%" in a bullet must exist in the supporting fact text.
_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<sign>[+-]?)"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)"
    r"(?P<suffix>\s*(?:%|percent|persen|x|k|rb|ribu|jt|juta|m|mn|million|billion|bn))?"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_NON_WORD_RE = re.compile(r"[^a-z0-9%]+")
_CAP_TOKEN_RE = re.compile(r"\b[A-Z][A-Za-z0-9&.-]{2,}\b")
_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:PT|CV)\.?\s+[A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*)*"
    r"|\b[A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*)*\s+"
    r"(?:Inc|Corp|Corporation|Ltd|Limited|LLC|Co|Company|Group|Bank)\b"
)
_SENTENCE_STARTS = {
    "built",
    "automated",
    "prepared",
    "led",
    "managed",
    "created",
    "developed",
    "designed",
    "analyzed",
    "improved",
    "reduced",
    "increased",
    "delivered",
    "supported",
    "collaborated",
    "architected",
    "implemented",
    "maintained",
    "owned",
    "drove",
    "spearheaded",
    "data",
    "analyst",
    "engineer",
    "professional",
    "experienced",
}

_REQUIRED_HEADER_FIELDS = ("full_name", "email")
_OPTIONAL_HEADER_FIELDS = ("phone", "location")


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def _norm_key(value: Any) -> str:
    return normalize_text(value).casefold()


def _norm_skill(value: Any) -> str:
    return _norm_key(value)


def _norm_date(value: Any) -> str:
    text = normalize_text(value)
    if not text:
        return ""
    # Accept YYYY-MM or YYYY-MM-DD (and normalize relative present markers).
    if text.lower() in {"present", "current", "now", "sekarang", "kini"}:
        return "present"
    match = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$", text)
    if not match:
        return text.lower()
    return f"{match.group(1)}-{match.group(2)}"


def _canonical_number(match: re.Match[str]) -> tuple[str, str]:
    raw_num = match.group("num").replace(",", "").replace(".", "")
    # Decimal separator handling: "1.2" should remain 1.2, while "1,200" folds
    # to 1200. Determine from the original token shape.
    original = match.group("num")
    if "." in original and "," in original:
        # Assume comma thousands, dot decimal ("1,200.5").
        raw_num = original.replace(",", "")
    elif "," in original:
        parts = original.split(",")
        raw_num = original.replace(",", "") if len(parts[-1]) == 3 else original.replace(",", ".")
    elif "." in original:
        parts = original.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[-1]) == 3 and len(parts[0]) <= 3):
            raw_num = original.replace(".", "")
    else:
        raw_num = original
    try:
        number = float(raw_num)
        if number.is_integer():
            num_str = str(int(number))
        else:
            num_str = format(number, ".10g")
    except ValueError:
        num_str = raw_num
    suffix = (match.group("suffix") or "").strip().lower()
    suffix = {
        "percent": "%",
        "persen": "%",
        "rb": "k",
        "ribu": "k",
        "jt": "m",
        "juta": "m",
        "million": "m",
        "mn": "m",
        "billion": "bn",
    }.get(suffix, suffix)
    return num_str, suffix


def _number_tokens(text: str) -> set[tuple[str, str]]:
    tokens: set[tuple[str, str]] = set()
    for match in _NUMBER_RE.finditer(normalize_text(text)):
        tokens.add(_canonical_number(match))
    return tokens


def _fact_search_text(fact: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("organization", "title", "location", "start_date", "end_date"):
        if fact.get(key):
            parts.append(str(fact[key]))
    bullets = fact.get("bullets")
    if isinstance(bullets, list):
        parts.extend(str(item) for item in bullets if item)
    skills = fact.get("skills")
    if isinstance(skills, list):
        parts.extend(str(item) for item in skills if item)
    return " ".join(parts)


def _fact_skills(fact: dict[str, Any]) -> set[str]:
    out = {_norm_skill(s) for s in (fact.get("skills") or []) if str(s).strip()}
    if str(fact.get("kind") or "") == "skill":
        title = _norm_skill(fact.get("title"))
        if title:
            out.add(title)
    return out


@dataclass
class _FindingBuilder:
    findings: list[dict[str, Any]]

    def add(
        self,
        severity: str,
        code: str,
        message: str,
        *,
        path: str = "",
        fact_id: str | None = None,
    ) -> None:
        finding: dict[str, Any] = {
            "severity": severity,
            "code": code,
            "message": message,
        }
        if path:
            finding["path"] = path
        if fact_id:
            finding["fact_id"] = fact_id
        self.findings.append(finding)


def verify_resume(content: dict[str, Any] | None, facts: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Return a deterministic fact-check report for a tailored resume.

    The report status is ``blocked`` when any red finding exists, ``warning``
    when only yellow findings exist, and ``passed`` otherwise.
    """
    content = content if isinstance(content, dict) else {}
    raw_facts = facts if isinstance(facts, list) else []
    approved_facts: dict[str, dict[str, Any]] = {}
    unapproved_facts: dict[str, dict[str, Any]] = {}
    for fact in raw_facts:
        if not isinstance(fact, dict):
            continue
        fact_id = str(fact.get("id") or "").strip()
        if not fact_id:
            continue
        if fact.get("verified", True) is False or fact.get("deleted_at"):
            unapproved_facts[fact_id] = fact
        else:
            approved_facts[fact_id] = fact

    findings: list[dict[str, Any]] = []
    out = _FindingBuilder(findings)
    bullet_fact_map: list[dict[str, str]] = []
    all_fact_skills: set[str] = set()
    for fact in approved_facts.values():
        all_fact_skills.update(_fact_skills(fact))

    def resolve_fact(fact_id: Any, path: str) -> dict[str, Any] | None:
        text_id = str(fact_id or "").strip()
        if not text_id:
            out.add(
                _SEVERITY_RED,
                "missing_fact_id",
                "bullet or section is missing a fact_id",
                path=path,
            )
            return None
        if text_id in unapproved_facts:
            out.add(
                _SEVERITY_RED,
                "unapproved_fact",
                "referenced fact is not approved",
                path=path,
                fact_id=text_id,
            )
            return None
        fact = approved_facts.get(text_id)
        if fact is None:
            out.add(
                _SEVERITY_RED,
                "unknown_fact",
                "referenced fact_id does not exist in the approved fact bank",
                path=path,
                fact_id=text_id,
            )
            return None
        return fact

    def check_claim_numbers(text: str, supporting_facts: list[dict[str, Any]], path: str, fact_id: str | None) -> None:
        if not text.strip():
            return
        supported: set[tuple[str, str]] = set()
        supporting_text = " ".join(_fact_search_text(fact) for fact in supporting_facts).casefold()
        for fact in supporting_facts:
            supported.update(_number_tokens(_fact_search_text(fact)))
        for token in sorted(_number_tokens(text) - supported):
            display = f"{token[0]}{token[1]}"
            out.add(
                _SEVERITY_RED,
                "unsupported_metric",
                f"number or percentage {display!r} is not supported by the linked fact",
                path=path,
                fact_id=fact_id,
            )
        # Companies explicitly named in the bullet must be supported by the
        # linked fact (company suffix patterns, known fact orgs, and mid-sentence
        # capitalized entities not present in the fact text).
        normalized = normalize_text(text)
        for match in _COMPANY_SUFFIX_RE.finditer(normalized):
            candidate = match.group(0).strip()
            if candidate.casefold() not in supporting_text:
                out.add(
                    _SEVERITY_RED,
                    "unsupported_company",
                    "company name is not supported by the linked fact",
                    path=path,
                    fact_id=fact_id,
                )
        all_orgs = {
            normalize_text(fact.get("organization"))
            for fact in approved_facts.values()
            if normalize_text(fact.get("organization"))
        }
        supported_orgs = {
            normalize_text(fact.get("organization")).casefold()
            for fact in supporting_facts
            if normalize_text(fact.get("organization"))
        }
        for org in sorted(all_orgs):
            if org.casefold() in supported_orgs:
                continue
            if re.search(rf"(?<!\w){re.escape(org)}(?!\w)", normalized, re.IGNORECASE):
                out.add(
                    _SEVERITY_RED,
                    "company_mismatch",
                    "company does not match the linked fact",
                    path=path,
                    fact_id=fact_id,
                )
        for match in _CAP_TOKEN_RE.finditer(normalized):
            token = match.group(0)
            prefix = normalized[: match.start()].rstrip()
            at_sentence_start = not prefix or prefix[-1] in ".!?:;-"
            if at_sentence_start and token.casefold() in _SENTENCE_STARTS:
                continue
            if token.casefold() in supporting_text:
                continue
            if token.casefold() in {skill.casefold() for skill in all_fact_skills}:
                continue
            if any(token.casefold() in org.casefold() for org in supported_orgs):
                continue
            if at_sentence_start and not (token.isupper() or len(token) > 4):
                continue
            out.add(
                _SEVERITY_RED,
                "unsupported_entity",
                "named entity or company is not supported by the linked fact",
                path=path,
                fact_id=fact_id,
            )

    def check_metadata(fact: dict[str, Any], item: dict[str, Any], path: str, fact_id: str) -> None:
        # Companies/organizations must match the linked fact.
        fact_org = normalize_text(fact.get("organization"))
        item_org = normalize_text(item.get("organization"))
        if item_org and fact_org and item_org.casefold() != fact_org.casefold():
            out.add(
                _SEVERITY_RED,
                "company_mismatch",
                "organization does not match the linked fact",
                path=f"{path}.organization",
                fact_id=fact_id,
            )
        elif item_org and not fact_org:
            out.add(
                _SEVERITY_RED,
                "company_mismatch",
                "organization is not supported by the linked fact",
                path=f"{path}.organization",
                fact_id=fact_id,
            )
        elif fact_org and not item_org:
            # Rendering falls back to the fact, but explicit content should
            # carry the verified company when present.
            out.add(
                _SEVERITY_YELLOW,
                "missing_organization",
                "organization is omitted; template will use the verified fact value",
                path=f"{path}.organization",
                fact_id=fact_id,
            )

        fact_title = normalize_text(fact.get("title"))
        item_title = normalize_text(item.get("title"))
        if item_title and fact_title and item_title.casefold() != fact_title.casefold():
            out.add(
                _SEVERITY_RED,
                "title_mismatch",
                "title does not match the linked fact",
                path=f"{path}.title",
                fact_id=fact_id,
            )
        elif item_title and not fact_title:
            out.add(
                _SEVERITY_RED,
                "title_mismatch",
                "title is not supported by the linked fact",
                path=f"{path}.title",
                fact_id=fact_id,
            )

        for field in ("start_date", "end_date"):
            fact_date = _norm_date(fact.get(field))
            item_date = _norm_date(item.get(field))
            if item_date and item_date != fact_date:
                out.add(
                    _SEVERITY_RED,
                    "date_mismatch",
                    f"{field} does not match the linked fact",
                    path=f"{path}.{field}",
                    fact_id=fact_id,
                )
            elif item_date and not fact_date:
                out.add(
                    _SEVERITY_RED,
                    "date_mismatch",
                    f"{field} is not supported by the linked fact",
                    path=f"{path}.{field}",
                    fact_id=fact_id,
                )
        fact_current = bool(fact.get("is_current"))
        item_current = bool(item.get("is_current"))
        if item_current != fact_current:
            out.add(
                _SEVERITY_RED,
                "current_mismatch",
                "is_current does not match the linked fact",
                path=f"{path}.is_current",
                fact_id=fact_id,
            )

    # Header/contact missing data becomes yellow placeholders, never invented.
    header = content.get("header")
    header = header if isinstance(header, dict) else {}
    explicit_placeholders = {
        str(p.get("field") or "") for p in (content.get("placeholders") or []) if isinstance(p, dict)
    }
    for field in _REQUIRED_HEADER_FIELDS + _OPTIONAL_HEADER_FIELDS:
        value = normalize_text(header.get(field))
        if not value:
            out.add(
                _SEVERITY_YELLOW,
                "missing_field",
                f"{field} is missing and requires user input",
                path=f"header.{field}",
            )
        if field in explicit_placeholders and not value:
            continue

    # Summary must cite approved facts and be grounded for any numbers.
    summary = content.get("summary")
    if isinstance(summary, dict):
        summary_text = normalize_text(summary.get("text"))
        raw_ids = summary.get("fact_ids")
        fact_ids = [str(x).strip() for x in raw_ids if str(x).strip()] if isinstance(raw_ids, list) else []
        if summary_text:
            if not fact_ids:
                out.add(
                    _SEVERITY_RED,
                    "summary_without_fact",
                    "summary text must cite at least one approved fact_id",
                    path="summary",
                )
            resolved_summary_facts: list[dict[str, Any]] = []
            for idx, fact_id in enumerate(fact_ids):
                fact = resolve_fact(fact_id, f"summary.fact_ids[{idx}]")
                if fact is not None:
                    resolved_summary_facts.append(fact)
            check_claim_numbers(
                summary_text,
                resolved_summary_facts,
                "summary.text",
                fact_ids[0] if fact_ids else None,
            )
    elif summary is not None:
        out.add(_SEVERITY_RED, "invalid_summary", "summary must be an object", path="summary")

    # Sections and bullets.
    sections = content.get("sections")
    if sections is None:
        sections = []
    if not isinstance(sections, list):
        out.add(_SEVERITY_RED, "invalid_sections", "sections must be an array", path="sections")
        sections = []
    for s_idx, section in enumerate(sections):
        section_path = f"sections[{s_idx}]"
        if not isinstance(section, dict):
            out.add(_SEVERITY_RED, "invalid_section", "section must be an object", path=section_path)
            continue
        fact_id_raw = section.get("fact_id")
        fact = resolve_fact(fact_id_raw, f"{section_path}.fact_id")
        fact_id = str(fact_id_raw or "").strip()
        if fact is not None:
            check_metadata(fact, section, section_path, fact_id)
        raw_bullets = section.get("bullets")
        bullets = raw_bullets if isinstance(raw_bullets, list) else []
        for b_idx, bullet in enumerate(bullets):
            bullet_path = f"{section_path}.bullets[{b_idx}]"
            if isinstance(bullet, str):
                text = normalize_text(bullet)
                bullet_fact_id = None
                out.add(
                    _SEVERITY_RED,
                    "missing_fact_id",
                    "bullet must be an object with a fact_id",
                    path=bullet_path,
                )
            elif isinstance(bullet, dict):
                text = normalize_text(bullet.get("text"))
                bullet_fact_id = str(bullet.get("fact_id") or "").strip()
                if not text:
                    out.add(
                        _SEVERITY_RED,
                        "empty_bullet",
                        "bullet text is empty",
                        path=bullet_path,
                    )
                if not bullet_fact_id:
                    out.add(
                        _SEVERITY_RED,
                        "missing_fact_id",
                        "bullet is missing a fact_id",
                        path=bullet_path,
                    )
                elif fact is not None and bullet_fact_id != fact_id:
                    out.add(
                        _SEVERITY_RED,
                        "bullet_section_mismatch",
                        "bullet fact_id does not match its section fact_id",
                        path=bullet_path,
                        fact_id=bullet_fact_id,
                    )
                supporting = resolve_fact(bullet_fact_id, bullet_path) if bullet_fact_id else None
                if supporting is None:
                    supporting = fact
                elif fact is not None and bullet_fact_id != fact_id:
                    supporting = None
                if bullet_fact_id:
                    bullet_fact_map.append({"path": bullet_path, "fact_id": bullet_fact_id})
                check_claim_numbers(
                    text,
                    [supporting] if supporting is not None else [],
                    f"{bullet_path}.text",
                    bullet_fact_id or fact_id or None,
                )
            else:
                out.add(
                    _SEVERITY_RED,
                    "invalid_bullet",
                    "bullet must be an object with text and fact_id",
                    path=bullet_path,
                )
                continue
            if isinstance(bullet, str) and text:
                check_claim_numbers(text, [fact] if fact is not None else [], f"{bullet_path}.text", fact_id or None)

    # Skills must exist in the approved fact bank.
    raw_skills = content.get("skills")
    skills = raw_skills if isinstance(raw_skills, list) else []
    for idx, skill in enumerate(skills):
        skill_key = _norm_skill(skill)
        if skill_key and skill_key not in all_fact_skills:
            out.add(
                _SEVERITY_RED,
                "unsupported_skill",
                "skill is not present in any approved fact",
                path=f"skills[{idx}]",
            )
        if not skill_key:
            out.add(_SEVERITY_RED, "empty_skill", "skill is empty", path=f"skills[{idx}]")

    red = sum(1 for f in findings if f["severity"] == _SEVERITY_RED)
    yellow = sum(1 for f in findings if f["severity"] == _SEVERITY_YELLOW)
    status = "blocked" if red else ("warning" if yellow else "passed")
    return {
        "version": VERIFIER_VERSION,
        "status": status,
        "counts": {"red": red, "yellow": yellow},
        "findings": findings,
        "bullet_fact_map": bullet_fact_map,
    }


def resume_is_exportable(fact_check: dict[str, Any] | None) -> bool:
    """Export/approval requires a non-blocked deterministic fact check."""
    if not isinstance(fact_check, dict):
        return False
    return fact_check.get("status") in {"passed", "warning"}

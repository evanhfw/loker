"""Deterministic guardrails for Bank Profile AI proposals.

The model output is untrusted. Before anything becomes a pending proposal we
verify ownership, schema, placeholders, evidence quotes and grounding against
the user's current message, approved facts and approved profile fields.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FACT_KINDS = (
    "experience",
    "education",
    "project",
    "skill",
    "certification",
    "achievement",
    "summary",
)
FACT_KINDS_SET = set(FACT_KINDS)
PLACEHOLDER_RE = re.compile(r"\[\s*(?:x+|n+|number|metric)\s*\]", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b\d+(?:[.,]\d+)?\+?\s*(?:%|percent\b)?", re.IGNORECASE)
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_WORD_RE = re.compile(r"[a-zA-Z0-9]{2,}")
_DATE_FIELDS = ("start_date", "end_date")
_TEXT_FIELDS = ("organization", "title", "location")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is",
    "of", "on", "or", "the", "to", "with", "my", "our", "your", "this", "that",
    "role", "work", "using",
}
_SAFE_PROFILE_FIELDS = ("headline", "location", "summary", "skills", "years_experience")


class GuardrailViolation(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        requires_input: bool = False,
        question: str = "",
    ):
        self.code = code
        self.message = message
        self.requires_input = requires_input
        self.question = question
        super().__init__(code)


class ModelEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["user_message", "approved_fact", "profile"]
    quote: str = Field(min_length=1, max_length=500)
    fact_id: str | None = None


class ModelFactFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=32)
    organization: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    start_date: str | None = Field(default=None, max_length=10)
    end_date: str | None = Field(default=None, max_length=10)
    is_current: bool = False
    bullets: list[str] = Field(default_factory=list, max_length=50)
    skills: list[str] = Field(default_factory=list, max_length=100)


class ModelProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["edit", "new"]
    target_fact_id: str | None = None
    fields: ModelFactFields
    evidence: list[ModelEvidence] = Field(min_length=1, max_length=5)
    rationale: str = Field(default="", max_length=500)


class AssistantDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["ask", "propose", "reply"]
    reply: str = Field(default="", max_length=4000)
    question: str = Field(default="", max_length=1000)
    proposals: list[ModelProposal] = Field(default_factory=list, max_length=10)


def normalize_for_match(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.casefold()
    return re.sub(r"\s+", " ", text).strip()


def _clean_text_field(value: str | None, *, max_len: int, allow_newlines: bool = False) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value))
    out: list[str] = []
    for ch in text:
        if ch in "\n\t" and allow_newlines:
            out.append(" ")
        elif ord(ch) < 32 or ord(ch) == 127:
            continue
        else:
            out.append(ch)
    cleaned = " ".join("".join(out).split()) if not allow_newlines else "".join(out).strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise GuardrailViolation("field_too_long", "a proposed field is too long")
    return cleaned


def sanitize_user_text(value: str, *, max_len: int) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    if any(ch == "\x00" for ch in text):
        raise ValueError("invalid characters")
    cleaned = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    if not cleaned.strip():
        raise ValueError("message is empty")
    if len(cleaned) > max_len:
        raise ValueError("message is too long")
    return cleaned.strip()


def contains_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        return bool(PLACEHOLDER_RE.search(value))
    if isinstance(value, list):
        return any(contains_placeholder(item) for item in value)
    if isinstance(value, dict):
        return any(contains_placeholder(item) for item in value.values())
    return False


def validate_fact_fields(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, BaseModel):
        try:
            raw = ModelFactFields.model_validate(raw)
        except ValidationError as exc:
            raise GuardrailViolation("invalid_schema", "proposed fact has an invalid shape") from exc
    kind = raw.kind.strip().lower()
    if kind not in FACT_KINDS_SET:
        raise GuardrailViolation("invalid_kind", "proposed fact kind is invalid")
    organization = _clean_text_field(raw.organization, max_len=200)
    title = _clean_text_field(raw.title, max_len=200)
    location = _clean_text_field(raw.location, max_len=200)
    start_date = _clean_date(raw.start_date)
    end_date = _clean_date(raw.end_date)
    if end_date and start_date and end_date < start_date:
        raise GuardrailViolation("invalid_dates", "end date must not be before start date")
    if raw.is_current and end_date is not None:
        raise GuardrailViolation("invalid_dates", "current facts must not have an end date")
    bullets: list[str] = []
    for bullet in raw.bullets:
        cleaned = _clean_text_field(bullet, max_len=1000)
        if cleaned is None:
            raise GuardrailViolation("invalid_schema", "bullets must not contain empty items")
        bullets.append(cleaned)
    if len(bullets) > 50:
        raise GuardrailViolation("invalid_schema", "too many bullets")
    skills: list[str] = []
    seen_skills: set[str] = set()
    for skill in raw.skills:
        cleaned = _clean_text_field(skill, max_len=80)
        if cleaned is None:
            raise GuardrailViolation("invalid_schema", "skills must not contain empty items")
        key = cleaned.casefold()
        if key in seen_skills:
            continue
        seen_skills.add(key)
        skills.append(cleaned)
        if len(skills) > 100:
            raise GuardrailViolation("invalid_schema", "too many skills")
    fields: dict[str, Any] = {
        "kind": kind,
        "organization": organization,
        "title": title,
        "location": location,
        "start_date": start_date,
        "end_date": end_date,
        "is_current": bool(raw.is_current),
        "bullets": bullets,
        "skills": skills,
    }
    if not _has_fact_content(fields):
        raise GuardrailViolation("empty_fact", "proposed fact has no content")
    return fields


def _clean_date(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _DATE_RE.fullmatch(cleaned):
        raise GuardrailViolation("invalid_dates", "dates must be YYYY-MM-DD")
    try:
        return date.fromisoformat(cleaned).isoformat()
    except ValueError as exc:
        raise GuardrailViolation("invalid_dates", "dates must be valid dates") from exc


def _has_fact_content(fields: dict[str, Any]) -> bool:
    return bool(
        fields.get("title")
        or fields.get("organization")
        or fields.get("bullets")
        or fields.get("skills")
    )


def fact_fields_from_row(row: dict[str, Any]) -> dict[str, Any]:
    """Convert a repository fact row into the proposal fact-fields shape."""

    def _date_str(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, date):
            return value.isoformat()
        text = str(value).strip()
        return text[:10] if text else None

    bullets = row.get("bullets")
    if isinstance(bullets, str):
        try:
            bullets = json.loads(bullets)
        except ValueError:
            bullets = []
    skills = row.get("skills")
    if isinstance(skills, str):
        try:
            skills = json.loads(skills)
        except ValueError:
            skills = []
    return {
        "kind": str(row.get("kind") or "").strip().lower(),
        "organization": row.get("organization") or None,
        "title": row.get("title") or None,
        "location": row.get("location") or None,
        "start_date": _date_str(row.get("start_date")),
        "end_date": _date_str(row.get("end_date")),
        "is_current": bool(row.get("is_current")),
        "bullets": [str(b) for b in (bullets or [])],
        "skills": [str(s) for s in (skills or [])],
    }


def fact_fields_text(fields: dict[str, Any]) -> str:
    parts: list[str] = [str(fields.get("kind") or "")]
    for key in ("organization", "title", "location", "start_date", "end_date"):
        if fields.get(key):
            parts.append(str(fields[key]))
    parts.extend(str(item) for item in fields.get("bullets") or [])
    parts.extend(str(item) for item in fields.get("skills") or [])
    if fields.get("is_current"):
        parts.append("current present")
    return " ".join(part for part in parts if part)


def fact_fields_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    keys = (
        "kind",
        "organization",
        "title",
        "location",
        "start_date",
        "end_date",
        "is_current",
        "bullets",
        "skills",
    )
    return all(a.get(key) == b.get(key) for key in keys)


def changed_field_values(
    proposed: dict[str, Any], before: dict[str, Any] | None
) -> list[tuple[str, str]]:
    """Return (field label, changed string value) pairs for grounding checks."""
    changed: list[tuple[str, str]] = []
    for key in ("organization", "title", "location", "start_date", "end_date"):
        old = (before or {}).get(key)
        new = proposed.get(key)
        if new != old and new:
            changed.append((key, str(new)))
    old_bullets = list((before or {}).get("bullets") or [])
    new_bullets = list(proposed.get("bullets") or [])
    for index, value in enumerate(new_bullets):
        old_value = old_bullets[index] if index < len(old_bullets) else None
        if value != old_value:
            changed.append((f"bullets[{index}]", str(value)))
    old_skills = {str(s).casefold() for s in ((before or {}).get("skills") or [])}
    for value in proposed.get("skills") or []:
        if str(value).casefold() not in old_skills:
            changed.append(("skills", str(value)))
    return changed


def extract_factual_tokens(value: str) -> list[str]:
    tokens: list[str] = []
    normalized = normalize_for_match(value)
    for match in _DATE_RE.findall(normalized):
        tokens.append(match)
    for match in _NUMBER_RE.findall(normalized):
        token = re.sub(r"\s+", "", match)
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def _word_tokens(value: str) -> set[str]:
    return {
        word.casefold()
        for word in _WORD_RE.findall(unicodedata.normalize("NFKC", value))
        if word.casefold() not in _STOPWORDS
    }


def verify_evidence_quotes(
    evidence: list[ModelEvidence],
    *,
    user_message: str,
    facts_by_id: dict[str, dict[str, Any]],
    profile_text: str,
) -> tuple[list[dict[str, Any]], str]:
    """Verify every quote against its declared source and return normalized items."""
    verified: list[dict[str, Any]] = []
    verified_user = False
    user_norm = normalize_for_match(user_message)
    for item in evidence:
        quote = _clean_text_field(item.quote, max_len=500)
        if not quote:
            raise GuardrailViolation("invalid_evidence", "evidence quote is empty")
        quote_norm = normalize_for_match(quote)
        if item.source == "user_message":
            if quote_norm not in user_norm:
                raise GuardrailViolation("ungrounded", "evidence quote is not from your message")
            verified_user = True
            verified.append({"source": "user_message", "quote": quote, "fact_id": None})
        elif item.source == "profile":
            if quote_norm not in normalize_for_match(profile_text):
                raise GuardrailViolation("ungrounded", "evidence quote is not from your profile")
            verified.append({"source": "profile", "quote": quote, "fact_id": None})
        else:
            fact_id = (item.fact_id or "").strip().lower()
            if not fact_id or fact_id not in facts_by_id:
                raise GuardrailViolation("unknown_fact", "evidence references an unknown fact")
            fact_text = fact_fields_text(facts_by_id[fact_id])
            if quote_norm not in normalize_for_match(fact_text):
                raise GuardrailViolation("ungrounded", "evidence quote is not from that fact")
            verified.append({"source": "approved_fact", "quote": quote, "fact_id": fact_id})
    if not verified_user:
        raise GuardrailViolation("missing_user_evidence", "proposal must cite your message")
    return verified, " ".join(normalize_for_match(item["quote"]) for item in verified)


def build_proposal(
    *,
    user_id: str,
    scope: str,
    model_proposal: ModelProposal,
    user_message: str,
    facts_by_id: dict[str, dict[str, Any]],
    profile_text: str,
) -> dict[str, Any]:
    """Validate one model proposal and return a grounded pending-proposal draft."""
    return _build_proposal_inner(
        user_id=user_id,
        scope=scope,
        model_proposal=model_proposal,
        user_message=user_message,
        facts_by_id=facts_by_id,
        profile_text=profile_text,
    )


def _build_proposal_inner(
    *,
    user_id: str,
    scope: str,
    model_proposal: ModelProposal,
    user_message: str,
    facts_by_id: dict[str, dict[str, Any]],
    profile_text: str,
) -> dict[str, Any]:
    operation = model_proposal.operation
    target_fact_id = (model_proposal.target_fact_id or "").strip().lower() or None
    before: dict[str, Any] | None = None
    target_version: int | None = None
    if operation == "edit":
        if not target_fact_id:
            raise GuardrailViolation("unknown_fact", "edit proposals need a target fact")
        fact = facts_by_id.get(target_fact_id)
        if fact is None:
            raise GuardrailViolation("unknown_fact", "proposal targets an unapproved fact")
        before = fact_fields_from_row(fact)
        target_version = int(fact.get("version") or 1)
    else:
        if target_fact_id is not None:
            raise GuardrailViolation("invalid_schema", "new facts must not target an existing fact")

    proposed = validate_fact_fields(model_proposal.fields)
    if contains_placeholder(proposed):
        raise GuardrailViolation(
            "placeholder_unresolved",
            "placeholder values require explicit input",
            requires_input=True,
            question=placeholder_question(before or proposed),
        )
    if before is not None:
        if fact_fields_equal(proposed, before):
            raise GuardrailViolation("no_change", "proposal does not change the fact")
        placeholder_gap = _placeholder_needs_explicit_input(
            before=before,
            proposed=proposed,
            user_message=user_message,
        )
        if placeholder_gap:
            raise GuardrailViolation(
                "placeholder_unresolved",
                "placeholder values require explicit input",
                requires_input=True,
                question=placeholder_gap,
            )
        # Prevent adding a duplicate fact via edit/new? handled below for new.
    verified_evidence, verified_text = verify_evidence_quotes(
        model_proposal.evidence,
        user_message=user_message,
        facts_by_id=facts_by_id,
        profile_text=profile_text,
    )
    if before is not None:
        before_text = normalize_for_match(fact_fields_text(before))
        grounding_text = f"{verified_text} {before_text}"
    else:
        grounding_text = verified_text
        # New facts must not duplicate an existing approved fact exactly.
        if any(
            fact_fields_equal(proposed, fact_fields_from_row(fact))
            for fact in facts_by_id.values()
        ):
            raise GuardrailViolation("duplicate_fact", "that fact already exists")

    changed = changed_field_values(proposed, before)
    if before is not None and not changed:
        raise GuardrailViolation("no_change", "proposal does not change the fact")
    for _field_name, value in changed:
        value_norm = normalize_for_match(value)
        for token in extract_factual_tokens(value):
            if token not in grounding_text:
                raise GuardrailViolation("ungrounded", "a number or date is not supported by evidence")
        words = _word_tokens(value)
        if words and not any(word in grounding_text for word in words):
            raise GuardrailViolation("ungrounded", "a proposed change is not supported by evidence")
        if not value_norm:
            raise GuardrailViolation("ungrounded", "a proposed change is empty")

    rationale = _clean_text_field(model_proposal.rationale, max_len=500) or ""
    canonical = json.dumps(
        {
            "user_id": user_id,
            "scope": scope,
            "operation": operation,
            "target_fact_id": target_fact_id,
            "fields": proposed,
            "evidence": verified_evidence,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    proposal_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://loker.app/bank-profile-proposal/{digest}"))
    return {
        "id": proposal_id,
        "operation": operation,
        "target_fact_id": target_fact_id,
        "target_fact_version": target_version,
        "kind": proposed["kind"],
        "before": before,
        "proposed": proposed,
        "evidence": verified_evidence,
        "rationale": rationale,
    }


def placeholder_question(fields: dict[str, Any]) -> str:
    match = PLACEHOLDER_RE.search(fact_fields_text(fields))
    placeholder = match.group(0) if match else "[X]%"
    clean = _clean_text_field(placeholder, max_len=40) or "[X]%"
    return (
        f"Your approved fact contains the placeholder {clean}. "
        "What exact value should replace it? I won't guess metrics or dates."
    )


def _placeholder_needs_explicit_input(
    *,
    before: dict[str, Any],
    proposed: dict[str, Any],
    user_message: str,
) -> str | None:
    if not contains_placeholder(before):
        return None
    user_norm = normalize_for_match(user_message)
    proposed_changed = {name: value for name, value in changed_field_values(proposed, before)}
    before_without = fact_fields_from_row(before)
    for name, value in proposed_changed.items():
        old_value = _field_value(before_without, name)
        if not contains_placeholder(old_value):
            continue
        tokens = extract_factual_tokens(value)
        if not tokens:
            return placeholder_question(before)
        if not any(normalize_for_match(token) in user_norm for token in tokens):
            return placeholder_question(before)
    return None


def _field_value(fields: dict[str, Any], name: str) -> Any:
    if name.startswith("bullets["):
        try:
            index = int(name[name.index("[") + 1 : name.index("]")])
        except ValueError:
            return ""
        bullets = fields.get("bullets") or []
        return bullets[index] if 0 <= index < len(bullets) else ""
    return fields.get(name)


def parse_assistant_decision(raw_text: str, *, max_proposals: int) -> AssistantDecision:
    """Parse strict JSON output; markdown/code fences and extra keys are rejected."""
    text = (raw_text or "").strip()
    if not text or len(text) > 64_000:
        raise GuardrailViolation("invalid_json", "model output is empty or too large")
    if text.startswith("```"):
        raise GuardrailViolation("invalid_json", "model output must be raw JSON")
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise GuardrailViolation("invalid_json", "model output is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GuardrailViolation("invalid_schema", "model output must be a JSON object")
    try:
        decision = AssistantDecision.model_validate(payload)
    except ValidationError as exc:
        raise GuardrailViolation("invalid_schema", "model output does not match the schema") from exc
    if len(decision.proposals) > max_proposals:
        raise GuardrailViolation("too_many_proposals", "too many proposals in one turn")
    if decision.action == "ask":
        question = _clean_text_field(decision.question, max_len=1000)
        if not question:
            raise GuardrailViolation("invalid_schema", "question is required")
        return decision.model_copy(update={"question": question, "reply": "", "proposals": []})
    if decision.action == "propose":
        if not decision.proposals:
            raise GuardrailViolation("invalid_schema", "proposals are required")
        reply = _clean_text_field(decision.reply, max_len=4000) or "Here are the proposed changes."
        return decision.model_copy(update={"reply": reply, "question": "", "proposals": decision.proposals})
    reply = _clean_text_field(decision.reply, max_len=4000)
    if not reply:
        raise GuardrailViolation("invalid_schema", "reply is required")
    return decision.model_copy(update={"reply": reply, "question": "", "proposals": []})

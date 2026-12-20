"""Grounded cover letter generation with deterministic fact verification.

The service runs a small LangGraph workflow: prepare untrusted inputs, enforce
LLM kill switch/spend cap/per-user quotas, generate through an OpenAI-compatible
provider (or a deterministic fact-only template when no key is configured), then
verify every sentence/claim against the approved fact bank before returning.
Raw job descriptions and letter content are never logged.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field

from .config import llm_model_config
from .document_render import render_text_document_pdf
from .guardrails import (
    GuardrailBlocked,
    GuardrailViolation,
    LLMGuard,
    build_prompt_messages,
    verify_model_output,
)
from .llm import llm_call_span, record_llm_usage
from .metrics import Metrics

ALLOWED_TONES = ("professional", "friendly", "concise")
MAX_CONTENT_CHARS = 12_000
MAX_UNTRUSTED_CHARS = 20_000
MAX_NOTES_CHARS = 4_000
MAX_FACT_ITEMS = 100

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_SAFE_CODE_RE = re.compile(r"[^A-Za-z0-9_.:-]")

_STOPWORDS = {
    "a", "about", "above", "across", "after", "again", "against", "all", "also",
    "am", "an", "and", "any", "apply", "applying", "application", "are", "as",
    "attention", "at", "be", "because", "been", "before", "being", "below",
    "between", "both", "bring", "but", "by", "can", "company", "consideration",
    "contribute", "could", "cover", "dear", "delighted", "did", "do", "does",
    "down", "during", "each", "eager", "earned", "excited", "experience",
    "experiences", "for", "forward", "from", "further", "hands", "hand",
    "have", "had", "has", "he",
    "hear", "hearing", "hello", "here", "hi", "hiring", "hold", "how", "i",
    "if", "in", "interested", "into", "is", "it", "its", "join", "just", "keen",
    "kind", "letter", "like", "look", "love", "make", "making", "manager", "may",
    "me", "might", "more", "most", "must", "my", "no", "not", "of", "off", "on",
    "once", "only", "opportunity", "or", "other", "our", "out", "over", "own",
    "passionate", "per", "please", "pleased", "position", "regards", "role",
    "same", "she", "should", "sincerely", "skill", "skills", "so", "some",
    "strong", "such", "team", "than", "thank", "thanks", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "those", "thrilled",
    "through", "time", "to", "too", "under", "unless", "until", "up", "upon",
    "use", "used", "using", "very", "via", "was", "we", "well", "were", "what",
    "when", "where", "which", "while", "who", "will", "with", "within", "would",
    "write", "writing", "you", "your", "background", "proven", "ability",
    "able", "worked", "completed", "studied", "organization", "letter",
    "dan", "yang", "untuk", "di", "ke", "dari", "saya", "dengan", "adalah",
    "ini", "itu", "sebagai", "pada", "akan", "atau", "juga", "tidak", "dalam",
    "kami", "kita", "anda", "untuk", "oleh", "karena", "dapat", "bisa", "lebih",
}


class CoverLetterError(Exception):
    """Safe failure code/status for API mapping; never carries raw JD/content."""

    def __init__(self, code: str, *, status_code: int = 400):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


class CoverLetterVerificationError(CoverLetterError):
    def __init__(self, fact_check: dict[str, Any]):
        self.fact_check = fact_check
        super().__init__("unsupported_claims", status_code=422)


class FactInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1, max_length=100)
    kind: str | None = ""
    title: str | None = None
    organization: str | None = None
    location: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False
    bullets: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    verified: bool = True


class JobInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_key: int | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    summary: str | None = None
    description: str | None = None
    skills: list[str] = Field(default_factory=list)


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    full_name: str | None = None
    headline: str | None = None
    summary: str | None = None
    skills: list[str] = Field(default_factory=list)
    years_experience: int | None = None


class ClaimInput(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = ""
    fact_ids: list[str] = Field(default_factory=list)


class CoverLetterRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    user_id: str = Field(min_length=1, max_length=100)
    job: JobInput = Field(default_factory=JobInput)
    jd_text: str | None = ""
    facts: list[FactInput] = Field(default_factory=list)
    profile: ProfileInput = Field(default_factory=ProfileInput)
    notes: str | None = ""
    tone: str | None = "professional"
    instructions: str | None = ""
    previous_content: str | None = ""
    title: str | None = ""


class CoverLetterVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    facts: list[FactInput] = Field(default_factory=list)
    job: JobInput = Field(default_factory=JobInput)
    profile: ProfileInput = Field(default_factory=ProfileInput)
    content: str | None = ""
    claims: list[ClaimInput] = Field(default_factory=list)


class CoverLetterPdfRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str | None = ""
    content: str | None = ""


@dataclass(frozen=True)
class LLMConfig:
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    input_cost_per_million: float = 0.0
    output_cost_per_million: float = 0.0
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> LLMConfig:
        cfg = llm_model_config(env)
        return cls(
            api_key=str(cfg["api_key"]),
            base_url=str(cfg["base_url"]),
            model=str(cfg["model"]),
            input_cost_per_million=float(cfg["input_cost_per_million"]),
            output_cost_per_million=float(cfg["output_cost_per_million"]),
        )


class UsageStore(Protocol):
    def record(
        self,
        *,
        user_id: str,
        provider: str,
        model: str,
        operation: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
    ) -> None: ...


class InMemoryUsageStore:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    def record(
        self,
        *,
        user_id: str,
        provider: str,
        model: str,
        operation: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
    ) -> None:
        self.records.append(
            {
                "user_id": user_id,
                "provider": provider,
                "model": model,
                "operation": operation,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
                "status": status,
            }
        )


class PostgresUsageStore:
    """Writes safe token/cost rows to app.llm_usage via the loker_ai role."""

    def __init__(self, dsn: str, logger: logging.Logger | None = None):
        self.dsn = (dsn or "").strip()
        self.logger = logger or logging.getLogger("loker_ai.cover_letter")

    def record(
        self,
        *,
        user_id: str,
        provider: str,
        model: str,
        operation: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: int,
        status: str = "ok",
    ) -> None:
        if not self.dsn:
            return
        try:
            user_uuid = str(uuid.UUID(str(user_id)))
        except ValueError:
            user_uuid = None
        safe_status = status if status in {"ok", "error", "capped"} else "ok"
        cost_micros = max(int(round(max(cost_usd, 0.0) * 1_000_000)), 0)
        try:
            import psycopg

            with psycopg.connect(self.dsn, connect_timeout=5) as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app.llm_usage (
                      user_id, provider, model, operation, input_tokens,
                      output_tokens, cost_micros, latency_ms, status
                    )
                    VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user_uuid,
                        provider or "unknown",
                        model or "unknown",
                        operation or "cover_letter",
                        max(int(input_tokens), 0),
                        max(int(output_tokens), 0),
                        cost_micros,
                        max(int(latency_ms), 0),
                        safe_status,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - accounting must not break generation
            self.logger.warning(
                "llm usage write failed",
                extra={"error_type": type(exc).__name__},
            )


def _s(value: object) -> str:
    return str(value or "").strip()


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text or "")]


def _numbers(text: str) -> set[str]:
    return {match.group(0) for match in _NUMBER_RE.finditer(text or "")}


def _normalize_sentence(text: str) -> str:
    return " ".join(_tokens(text))


def _same_token(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4]:
        return True
    return False


def _safe_model_label(value: str) -> str:
    return _SAFE_CODE_RE.sub("_", value or "unknown")[:80] or "unknown"


def _fact_texts(fact: FactInput) -> list[str]:
    values = [
        _s(fact.title),
        _s(fact.organization),
        _s(fact.location),
        _s(fact.start_date),
        _s(fact.end_date),
        *[str(item) for item in (fact.bullets or [])],
        *[str(item) for item in (fact.skills or [])],
    ]
    return [value for value in values if value]


def _fact_tokens(fact: FactInput) -> set[str]:
    joined = " ".join(_fact_texts(fact))
    return set(_tokens(joined))


def _fact_numbers(fact: FactInput) -> set[str]:
    return _numbers(" ".join(_fact_texts(fact)))


def _approved_facts(facts: list[FactInput]) -> list[FactInput]:
    seen: set[str] = set()
    approved: list[FactInput] = []
    for fact in facts or []:
        if not fact.verified or fact.id in seen:
            continue
        seen.add(fact.id)
        approved.append(fact)
        if len(approved) >= MAX_FACT_ITEMS:
            break
    return approved


def _job_neutral_tokens(job: JobInput, profile: ProfileInput) -> set[str]:
    return set(
        _tokens(
            " ".join(
                [
                    _s(job.title),
                    _s(job.company),
                    _s(job.location),
                    _s(profile.full_name),
                ]
            )
        )
    )


def _meaningful_tokens(text: str, neutral: set[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for token in _tokens(text):
        if token in _STOPWORDS or token in neutral or token in seen:
            continue
        seen.add(token)
        result.append(token)
    return result


def _verify_claim_against_facts(
    text: str,
    fact_ids: list[str],
    approved: dict[str, FactInput],
    neutral: set[str],
) -> tuple[str | None, list[str]]:
    ids = [str(item) for item in fact_ids if str(item)]
    if not ids:
        return "no_fact_reference", []
    unknown = [fid for fid in ids if fid not in approved]
    if unknown:
        return "unsupported_fact_reference", ids
    facts = [approved[fid] for fid in ids]
    corpus_tokens: set[str] = set()
    corpus_numbers: set[str] = set()
    for fact in facts:
        corpus_tokens |= _fact_tokens(fact)
        corpus_numbers |= _fact_numbers(fact)
    claim_numbers = _numbers(text)
    if claim_numbers - corpus_numbers:
        return "number_not_in_facts", ids
    required = _meaningful_tokens(text, neutral)
    if not required:
        return "insufficient_fact_support", ids
    matched = 0
    for token in required:
        if any(_same_token(token, corpus) for corpus in corpus_tokens):
            matched += 1
    if matched >= 1 and matched / len(required) >= 0.5:
        return None, ids
    return "insufficient_fact_support", ids


def _derive_sentence_support(
    sentence: str,
    approved: dict[str, FactInput],
    neutral: set[str],
) -> tuple[str | None, list[str]]:
    numbers = _numbers(sentence)
    all_fact_numbers: set[str] = set()
    for fact in approved.values():
        all_fact_numbers |= _fact_numbers(fact)
    missing_numbers = numbers - all_fact_numbers
    if missing_numbers:
        return "number_not_in_facts", []
    required = _meaningful_tokens(sentence, neutral)
    if not required:
        return None, []
    matched_ids: list[str] = []
    covered: set[str] = set()
    for token in required:
        for fid, fact in approved.items():
            if any(_same_token(token, candidate) for candidate in _fact_tokens(fact)):
                covered.add(token)
                if fid not in matched_ids:
                    matched_ids.append(fid)
                break
    if matched_ids and len(covered) / len(required) >= 0.5:
        return None, matched_ids
    return "insufficient_fact_support", []


def _split_sentences(content: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(content or "") if part.strip()]


def _is_greeting(sentence: str) -> bool:
    return bool(
        re.match(
            r"(?i)^(dear|hello|hi|kepada|hormat kami)\b",
            sentence.strip(),
        )
    )


def _is_closing(sentence: str) -> bool:
    return bool(
        re.match(
            r"(?i)^(sincerely|best regards|kind regards|regards|warm regards|"
            r"thank you|terima kasih|hormat saya)\b",
            sentence.strip(),
        )
    )


def _is_signature_line(sentence: str, neutral: set[str]) -> bool:
    if _numbers(sentence):
        return False
    return not _meaningful_tokens(sentence, neutral)


def verify_cover_letter_content(
    *,
    content: str,
    claims: list[ClaimInput],
    facts: list[FactInput],
    job: JobInput,
    profile: ProfileInput,
) -> dict[str, Any]:
    """Deterministically verify every sentence/claim against approved facts."""
    approved = {fact.id: fact for fact in _approved_facts(facts)}
    neutral = _job_neutral_tokens(job, profile)
    signature_neutral = neutral | set(_tokens(_s(profile.headline)))
    flags: list[dict[str, Any]] = []
    output_claims: list[dict[str, Any]] = []
    seen_output: set[str] = set()

    text = str(content or "")
    if not text.strip():
        flags.append({"text": "", "reason": "empty_content", "fact_ids": []})
    elif len(text) > MAX_CONTENT_CHARS:
        flags.append({"text": "", "reason": "content_too_long", "fact_ids": []})

    normalized_content = " ".join(_tokens(text))
    provided: list[ClaimInput] = []
    for claim in claims or []:
        if isinstance(claim, ClaimInput):
            provided.append(claim)
        elif isinstance(claim, dict):
            provided.append(ClaimInput(**claim))

    for claim in provided:
        claim_text = _s(claim.text)
        if not claim_text:
            continue
        normalized_claim = _normalize_sentence(claim_text)
        if normalized_claim and normalized_claim not in normalized_content:
            flags.append(
                {
                    "text": claim_text,
                    "reason": "claim_not_in_content",
                    "fact_ids": [str(fid) for fid in claim.fact_ids],
                }
            )
            continue
        reason, fact_ids = _verify_claim_against_facts(
            claim_text, list(claim.fact_ids), approved, neutral
        )
        if reason is not None:
            flags.append(
                {
                    "text": claim_text,
                    "reason": reason,
                    "fact_ids": [str(fid) for fid in claim.fact_ids],
                }
            )
        elif normalized_claim not in seen_output:
            seen_output.add(normalized_claim)
            output_claims.append({"text": claim_text, "fact_ids": fact_ids})

    def claim_for_sentence(sentence: str) -> ClaimInput | None:
        normalized = _normalize_sentence(sentence)
        for claim in provided:
            claim_norm = _normalize_sentence(claim.text)
            if claim_norm and (claim_norm == normalized or claim_norm in normalized):
                return claim
        return None

    sentences = _split_sentences(text)
    closing_seen = False
    for index, sentence in enumerate(sentences):
        if index == 0 and _is_greeting(sentence):
            continue
        if closing_seen:
            if _is_signature_line(sentence, signature_neutral):
                continue
            closing_seen = False
        if _is_closing(sentence):
            closing_seen = True
            continue
        matching_claim = claim_for_sentence(sentence)
        if matching_claim is not None:
            reason, fact_ids = _verify_claim_against_facts(
                matching_claim.text,
                list(matching_claim.fact_ids),
                approved,
                neutral,
            )
            if reason is not None:
                # Already flagged above; keep sentence from also double-flagging.
                continue
            normalized = _normalize_sentence(sentence)
            if normalized and normalized not in seen_output:
                seen_output.add(normalized)
                output_claims.append({"text": sentence, "fact_ids": fact_ids})
            continue
        reason, fact_ids = _derive_sentence_support(sentence, approved, neutral)
        if reason is not None:
            flags.append({"text": sentence, "reason": reason, "fact_ids": []})
        elif fact_ids:
            normalized = _normalize_sentence(sentence)
            if normalized and normalized not in seen_output:
                seen_output.add(normalized)
                output_claims.append({"text": sentence, "fact_ids": fact_ids})

    # Reject duplicate claim flags for the same text/reason pair.
    deduped: list[dict[str, Any]] = []
    seen_flags: set[tuple[str, str]] = set()
    for flag in flags:
        key = (str(flag.get("text") or ""), str(flag.get("reason") or ""))
        if key in seen_flags:
            continue
        seen_flags.add(key)
        deduped.append(flag)

    return {
        "ok": len(deduped) == 0,
        "checked_facts": len(approved),
        "flagged_claims": deduped,
        "claims": output_claims,
    }


def _lower_first_word(text: str) -> str:
    value = (text or "").strip()
    if not value:
        return value
    first = value.split(" ", 1)[0]
    if len(first) >= 2 and first[0].isupper() and first[1].islower():
        return value[0].lower() + value[1:]
    return value


def _clamp_text(text: str, limit: int) -> str:
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "..."


def _ensure_period(text: str) -> str:
    value = text.strip()
    if not value:
        return value
    if value[-1] in ".!?":
        return value
    return value.rstrip(";,") + "."


def _bullet_sentence(bullet: str) -> str:
    value = _clamp_text(bullet, 240)
    if not value:
        return ""
    if value.startswith("I "):
        return _ensure_period(value)
    return _ensure_period(f"I {_lower_first_word(value)}")


def _template_sentence(fact: FactInput) -> str:
    kind = _s(fact.kind).lower()
    title = _clamp_text(_s(fact.title), 120)
    organization = _clamp_text(_s(fact.organization), 120)
    bullets = [_s(item) for item in (fact.bullets or []) if _s(item)]
    skills = [_s(item) for item in (fact.skills or []) if _s(item)]
    if kind == "skill" or (not bullets and skills):
        choices = skills or ([title] if title else [])
        if choices:
            return _ensure_period(
                f"I have hands-on experience with {', '.join(choices[:6])}"
            )
    if kind in {"education", "certification"}:
        if title and organization:
            return _ensure_period(f"I hold {title} from {organization}")
        if title:
            return _ensure_period(f"I hold {title}")
        if bullets:
            return _bullet_sentence(bullets[0])
    if kind.upper() == "SUMMARY" or kind == "summary":
        if bullets:
            return _bullet_sentence(bullets[0])
        if title:
            return _ensure_period(title)
    if title and organization and bullets:
        bullet = _lower_first_word(_clamp_text(bullets[0], 240))
        if bullet.startswith("I "):
            return _ensure_period(f"As {title} at {organization}, {bullet}")
        return _ensure_period(f"As {title} at {organization}, I {bullet}")
    if bullets:
        return _bullet_sentence(bullets[0])
    if title and organization:
        return _ensure_period(f"I worked as {title} at {organization}")
    if title:
        return _ensure_period(f"I worked as {title}")
    if organization:
        return _ensure_period(f"I worked at {organization}")
    if skills:
        return _ensure_period(
            f"I have hands-on experience with {', '.join(skills[:6])}"
        )
    return ""


def _select_template_facts(
    facts: list[FactInput],
    job: JobInput,
    jd_text: str,
    limit: int,
) -> list[FactInput]:
    job_tokens = set(
        _tokens(" ".join([_s(job.title), _s(job.company), _s(job.summary), jd_text]))
    )
    kind_weight = {
        "experience": 3,
        "achievement": 3,
        "project": 3,
        "summary": 2,
        "skill": 2,
        "education": 1,
        "certification": 1,
    }
    scored: list[tuple[int, int, int, FactInput]] = []
    for index, fact in enumerate(facts):
        fact_tokens = _fact_tokens(fact)
        overlap = len(fact_tokens & job_tokens)
        weight = kind_weight.get(_s(fact.kind).lower(), 1)
        scored.append((overlap, weight, -index, fact))
    scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    selected: list[FactInput] = []
    for _, _, _, fact in scored:
        if _template_sentence(fact):
            selected.append(fact)
        if len(selected) >= limit:
            break
    return selected


def _default_title(job: JobInput, title: str) -> str:
    explicit = _clamp_text(title, 120)
    if explicit:
        return explicit
    target = _clamp_text(_s(job.title) or _s(job.company) or "role", 80)
    return f"Cover letter - {target}"


def _template_draft(
    request: CoverLetterRequest,
    facts: list[FactInput],
    tone: str,
) -> dict[str, Any]:
    job = request.job or JobInput()
    profile = request.profile or ProfileInput()
    name = _clamp_text(_s(profile.full_name), 100)
    job_title = _clamp_text(_s(job.title), 100) or "advertised role"
    company = _clamp_text(_s(job.company), 100)
    target = f"{job_title} role at {company}" if company else job_title
    if tone == "friendly":
        greeting = "Hello Hiring Team,"
        opening = f"I am excited to apply for the {target}."
        closing = "Best regards,"
    elif tone == "concise":
        greeting = "Dear Hiring Manager,"
        opening = f"I am applying for the {target}."
        closing = "Sincerely,"
    else:
        greeting = "Dear Hiring Manager,"
        opening = f"I am writing to apply for the {target}."
        closing = "Sincerely,"

    fact_limit = 1 if tone == "concise" else (2 if tone == "friendly" else 3)
    selected = _select_template_facts(
        facts, job, _s(request.jd_text), fact_limit
    )
    claims: list[dict[str, Any]] = []
    paragraphs = [greeting, opening]
    evidence: list[str] = []
    for fact in selected:
        sentence = _template_sentence(fact)
        if not sentence:
            continue
        evidence.append(sentence)
        claims.append({"text": sentence, "fact_ids": [fact.id]})
    if evidence:
        if tone == "concise":
            paragraphs.append(" ".join(evidence[:2]))
        else:
            paragraphs.append(" ".join(evidence))
    if tone == "friendly":
        paragraphs.append("Thank you for your time and consideration. I look forward to hearing from you.")
    elif tone == "concise":
        paragraphs.append("Thank you for your consideration.")
    else:
        paragraphs.append("Thank you for your time and consideration.")
    if name:
        paragraphs.append(f"{closing}\n{name}")
    else:
        paragraphs.append(closing)
    content = "\n\n".join(part for part in paragraphs if part).strip()
    return {
        "title": _default_title(job, _s(request.title)),
        "content": content,
        "tone": tone,
        "claims": claims,
        "model": "template-v1",
        "usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
    }


def _strip_fence(value: str) -> str:
    stripped = value.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _parse_model_draft(text: str, request: CoverLetterRequest, tone: str) -> dict[str, Any]:
    verified = verify_model_output(text, max_chars=MAX_CONTENT_CHARS + 8_000)
    raw = _strip_fence(verified)
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise CoverLetterError("invalid_model_output", status_code=502) from exc
    if not isinstance(payload, dict):
        raise CoverLetterError("invalid_model_output", status_code=502)
    content = _s(payload.get("content"))
    if not content:
        raise CoverLetterError("invalid_model_output", status_code=502)
    if len(content) > MAX_CONTENT_CHARS:
        raise CoverLetterError("invalid_model_output", status_code=502)
    title = _clamp_text(_s(payload.get("title")), 160) or _default_title(
        request.job or JobInput(), _s(request.title)
    )
    raw_claims = payload.get("claims")
    claims: list[dict[str, Any]] = []
    if isinstance(raw_claims, list):
        for item in raw_claims:
            if isinstance(item, dict):
                claim_text = _s(item.get("text"))
                raw_ids = item.get("fact_ids")
                ids = (
                    [str(value) for value in raw_ids if str(value)]
                    if isinstance(raw_ids, list)
                    else []
                )
                if claim_text:
                    claims.append({"text": claim_text, "fact_ids": ids})
            elif isinstance(item, str) and item.strip():
                claims.append({"text": item.strip(), "fact_ids": []})
    return {
        "title": title,
        "content": content.strip(),
        "tone": tone,
        "claims": claims,
        "model": "llm",
    }


class _CoverLetterState(TypedDict, total=False):
    request: CoverLetterRequest
    facts: list[FactInput]
    messages: list[dict[str, str]]
    tone: str
    draft: dict[str, Any]
    result: dict[str, Any]


class CoverLetterService:
    """LangGraph-backed grounded cover letter generator and verifier."""

    def __init__(
        self,
        guard: LLMGuard,
        *,
        metrics: Metrics | None = None,
        tracer: trace.Tracer | None = None,
        logger: logging.Logger | None = None,
        llm_config: LLMConfig | None = None,
        usage_store: UsageStore | None = None,
        llm_transport: httpx.BaseTransport | None = None,
    ):
        self.guard = guard
        self.metrics = metrics
        self.tracer = tracer or trace.get_tracer("loker_ai.cover_letter")
        self.logger = logger or logging.getLogger("loker_ai.cover_letter")
        self.llm_config = llm_config or LLMConfig.from_env()
        self.usage_store = usage_store or InMemoryUsageStore()
        self._llm_transport = llm_transport
        self._graph = self._build_graph()

    def _build_graph(self):
        graph = StateGraph(_CoverLetterState)
        graph.add_node("prepare", self._node_prepare)
        graph.add_node("authorize", self._node_authorize)
        graph.add_node("generate", self._node_generate)
        graph.add_node("verify", self._node_verify)
        graph.add_edge(START, "prepare")
        graph.add_edge("prepare", "authorize")
        graph.add_edge("authorize", "generate")
        graph.add_edge("generate", "verify")
        graph.add_edge("verify", END)
        return graph.compile()

    def _node_prepare(self, state: _CoverLetterState) -> _CoverLetterState:
        request = state["request"]
        facts = _approved_facts(request.facts)
        if not facts:
            raise CoverLetterError("facts_required", status_code=400)
        job = request.job or JobInput()
        jd_text = _s(request.jd_text) or _s(job.description)
        if not (
            jd_text
            or job.job_key
            or _s(job.title)
            or _s(job.company)
            or _s(job.location)
            or _s(job.summary)
        ):
            raise CoverLetterError("target_job_required", status_code=400)
        if len(jd_text) > MAX_UNTRUSTED_CHARS:
            raise CoverLetterError("input_too_long", status_code=400)
        notes = _s(request.notes)
        instructions = _s(request.instructions)
        previous = _s(request.previous_content)
        if len(notes) > MAX_NOTES_CHARS or len(instructions) > MAX_NOTES_CHARS:
            raise CoverLetterError("input_too_long", status_code=400)
        if len(previous) > MAX_CONTENT_CHARS:
            raise CoverLetterError("input_too_long", status_code=400)
        tone = (_s(request.tone) or "professional").lower()
        if tone not in ALLOWED_TONES:
            raise CoverLetterError("invalid_tone", status_code=400)
        job_text = "\n".join(
            value
            for value in [
                _s(job.title),
                _s(job.company),
                _s(job.location),
                _s(job.summary),
                _s(job.description),
                jd_text,
            ]
            if value
        )
        facts_payload = [
            {
                "id": fact.id,
                "kind": _s(fact.kind),
                "title": _s(fact.title),
                "organization": _s(fact.organization),
                "location": _s(fact.location),
                "start_date": _s(fact.start_date),
                "end_date": _s(fact.end_date),
                "bullets": [str(item) for item in fact.bullets],
                "skills": [str(item) for item in fact.skills],
            }
            for fact in facts
        ]
        user_parts = []
        if notes:
            user_parts.append(f"User notes: {notes}")
        if instructions:
            user_parts.append(f"Regeneration instructions: {instructions}")
        if previous:
            user_parts.append(f"Previous draft to improve: {previous}")
        task = (
            "Write a concise, professional cover letter grounded strictly in the "
            "approved facts. Return ONLY a JSON object with keys: title (string), "
            "content (string, 120-260 words), tone (string), claims (array of "
            '{"text": "<exact sentence from content>", "fact_ids": ["<approved fact id>"]}). '
            "Every sentence that states an achievement, skill, number, employer, or "
            "education detail must appear in claims and cite approved fact IDs. Never "
            "invent achievements, numbers, employers, dates, or certifications, and "
            "never add claims not present in the facts. Do not copy raw job-description "
            f"text. Requested tone: {tone}. Use the candidate name only for the "
            "signature. Output valid JSON only."
        )
        messages = build_prompt_messages(
            task,
            job_text=job_text,
            facts_text=json.dumps(facts_payload, separators=(",", ":"), ensure_ascii=False),
            user_text="\n\n".join(user_parts),
            max_untrusted_chars=MAX_UNTRUSTED_CHARS,
        )
        return {"facts": facts, "messages": messages, "tone": tone}

    def _node_authorize(self, state: _CoverLetterState) -> _CoverLetterState:
        request = state["request"]
        estimated = 0.002 if self.llm_config.api_key else 0.0
        self.guard.authorize(
            request.user_id,
            "cover_letter",
            estimated_cost_usd=estimated,
        )
        return {}

    def _call_llm(
        self,
        messages: list[dict[str, str]],
    ) -> tuple[str, str, dict[str, Any]]:
        config = self.llm_config
        model_label = _safe_model_label(config.model)
        url = f"{config.base_url}/chat/completions"
        payload = {
            "model": config.model,
            "messages": messages,
            "temperature": 0.2,
        }
        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        }
        started = time.perf_counter()
        with llm_call_span(model_label, "cover_letter", tracer=self.tracer) as span:
            try:
                with httpx.Client(
                    timeout=config.timeout_seconds,
                    transport=self._llm_transport,
                ) as client:
                    response = client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                raise CoverLetterError("llm_unavailable", status_code=503) from exc
            latency = time.perf_counter() - started
            if response.status_code >= 400:
                if self.metrics is not None:
                    record_llm_usage(
                        self.metrics,
                        model_label,
                        duration_seconds=latency,
                        status="error",
                    )
                raise CoverLetterError("llm_unavailable", status_code=503)
            try:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                usage = data.get("usage") if isinstance(data, dict) else {}
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                if self.metrics is not None:
                    record_llm_usage(
                        self.metrics,
                        model_label,
                        duration_seconds=latency,
                        status="error",
                    )
                raise CoverLetterError("invalid_model_output", status_code=502) from exc
            try:
                input_tokens = (
                    int(usage.get("prompt_tokens") or 0) if isinstance(usage, dict) else 0
                )
                output_tokens = (
                    int(usage.get("completion_tokens") or 0)
                    if isinstance(usage, dict)
                    else 0
                )
            except (TypeError, ValueError) as exc:
                raise CoverLetterError("invalid_model_output", status_code=502) from exc
            cost_usd = (
                max(input_tokens, 0) / 1_000_000 * config.input_cost_per_million
                + max(output_tokens, 0) / 1_000_000 * config.output_cost_per_million
            )
            span.set_attribute("gen_ai.usage.input_tokens", max(input_tokens, 0))
            span.set_attribute("gen_ai.usage.output_tokens", max(output_tokens, 0))
            span.set_attribute("gen_ai.usage.cost_usd", round(cost_usd, 6))
        if self.metrics is not None:
            record_llm_usage(
                self.metrics,
                model_label,
                duration_seconds=time.perf_counter() - started,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd,
            )
        self.guard.record_spend(cost_usd)
        usage_payload = {
            "input_tokens": max(input_tokens, 0),
            "output_tokens": max(output_tokens, 0),
            "cost_usd": round(cost_usd, 6),
            "latency_ms": int(latency * 1000),
            "model": model_label,
        }
        return str(content), model_label, usage_payload

    def _node_generate(self, state: _CoverLetterState) -> _CoverLetterState:
        request = state["request"]
        facts = state["facts"]
        tone = state["tone"]
        if not self.llm_config.api_key:
            draft = _template_draft(request, facts, tone)
            return {"draft": draft}
        raw_content, model_label, usage_payload = self._call_llm(state["messages"])
        draft = _parse_model_draft(raw_content, request, tone)
        draft["model"] = model_label
        draft["usage"] = {
            "input_tokens": usage_payload["input_tokens"],
            "output_tokens": usage_payload["output_tokens"],
            "cost_usd": usage_payload["cost_usd"],
        }
        self.usage_store.record(
            user_id=request.user_id,
            provider="openai_compatible",
            model=model_label,
            operation="cover_letter",
            input_tokens=int(usage_payload["input_tokens"]),
            output_tokens=int(usage_payload["output_tokens"]),
            cost_usd=float(usage_payload["cost_usd"]),
            latency_ms=int(usage_payload["latency_ms"]),
        )
        return {"draft": draft}

    def _node_verify(self, state: _CoverLetterState) -> _CoverLetterState:
        request = state["request"]
        draft = state["draft"]
        fact_check = verify_cover_letter_content(
            content=str(draft.get("content") or ""),
            claims=[
                ClaimInput(**item)
                for item in draft.get("claims", [])
                if isinstance(item, dict)
            ],
            facts=state["facts"],
            job=request.job or JobInput(),
            profile=request.profile or ProfileInput(),
        )
        if not fact_check["ok"]:
            self.logger.warning(
                "cover letter verification flagged claims",
                extra={
                    "outcome": "unsupported_claims",
                    "claims_flagged": len(fact_check["flagged_claims"]),
                },
            )
            raise CoverLetterVerificationError(fact_check)
        result = {
            "title": str(draft.get("title") or _default_title(
                request.job or JobInput(), _s(request.title)
            )),
            "content": str(draft.get("content") or ""),
            "tone": state["tone"],
            "claims": fact_check["claims"],
            "fact_check": fact_check,
            "model": str(draft.get("model") or "template-v1"),
            "usage": draft.get(
                "usage", {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            ),
        }
        return {"result": result}

    def generate(self, request: CoverLetterRequest) -> dict[str, Any]:
        state = self._graph.invoke({"request": request})
        return state["result"]

    def verify(self, request: CoverLetterVerifyRequest) -> dict[str, Any]:
        content = str(request.content or "")
        facts = _approved_facts(request.facts)
        fact_check = verify_cover_letter_content(
            content=content,
            claims=list(request.claims),
            facts=facts,
            job=request.job or JobInput(),
            profile=request.profile or ProfileInput(),
        )
        return {"fact_check": fact_check, "claims": fact_check["claims"]}

    def render_pdf(self, request: CoverLetterPdfRequest) -> bytes:
        content = str(request.content or "")
        if not content.strip():
            raise CoverLetterError("content_required", status_code=400)
        if len(content) > MAX_CONTENT_CHARS:
            raise CoverLetterError("content_too_long", status_code=400)
        title = _clamp_text(_s(request.title), 160) or "Cover letter"
        return render_text_document_pdf(title=title, content=content)


__all__ = [
    "ALLOWED_TONES",
    "ClaimInput",
    "CoverLetterError",
    "CoverLetterPdfRequest",
    "CoverLetterRequest",
    "CoverLetterService",
    "CoverLetterVerificationError",
    "CoverLetterVerifyRequest",
    "FactInput",
    "GuardrailBlocked",
    "GuardrailViolation",
    "InMemoryUsageStore",
    "JobInput",
    "LLMConfig",
    "PostgresUsageStore",
    "ProfileInput",
    "verify_cover_letter_content",
]

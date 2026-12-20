"""Structured JD extractor (rules + taxonomy).

Deterministic, offline extraction of skills, experience years, level, a concise
2-sentence summary, work arrangement, employment type, and source-provided salary.
Results are public-safe payloads (see ``public_payload``); raw evidence snippets stay
in the internal cache table ``silver.job_extract``.

Never invent facts: missing values stay ``None`` (or ``[]`` for skills), and salary
comes only from structured source metadata, never from description text.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any

from .config import load_cfg

EXTRACTOR_VERSION = "rules-v1"
SCHEMA_VERSION = 1
SUMMARY_MAX_CHARS = 300

LEVELS = ("internship", "entry", "junior", "mid", "senior")
WORK_ARRANGEMENTS = ("remote", "hybrid", "onsite")
EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "internship", "temporary", "freelance")

PUBLIC_FIELDS = (
    "schema_version",
    "skills",
    "min_years",
    "max_years",
    "level",
    "summary_2sent",
    "work_arrangement",
    "employment_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "confidence",
    "sources",
)


# ---------------------------------------------------------------- HTML / text helpers
class _HTMLTextParser(HTMLParser):
    BLOCK_TAGS = {
        "br", "p", "div", "li", "ul", "ol", "tr", "td", "th", "section", "article",
        "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
    }
    SKIP_TAGS = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = (tag or "").lower()
        if tag in self.SKIP_TAGS:
            self._skip += 1
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs) -> None:
        if (tag or "").lower() in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = (tag or "").lower()
        if tag in self.SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self.parts.append(data)


def clean_description(raw: Any) -> str:
    """Convert raw/HTML JD to plain text; never raises on empty or malformed HTML."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        try:
            raw = str(raw)
        except Exception:
            return ""
    if not raw.strip():
        return ""
    text = raw[:100_000]
    if "<" in text or "&" in text:
        parser = _HTMLTextParser()
        try:
            parser.feed(text)
            parser.close()
            text = "".join(parser.parts)
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
    else:
        text = html.unescape(text)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\f\v]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def _match_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub(r"\s+", " ", text).strip()


def _term_pattern(term: str) -> re.Pattern[str]:
    t = _match_text(term)
    return re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")


def _find_term(text: str, term: str) -> re.Match[str] | None:
    if not term:
        return None
    return _term_pattern(term).search(text)


_HEADING_WORDS = (
    r"job description|description|requirements?|qualifications?|responsibilities|"
    r"what you(?:'ll| will) do|who you are|about (?:the )?(?:role|position|team|us|company)|"
    r"benefits?|perks|how to apply|cara melamar|deskripsi(?: pekerjaan)?|kualifikasi|"
    r"persyaratan|tanggung jawab|keuntungan|benefit"
)
_HEADING_RE = re.compile(r"^(?:" + _HEADING_WORDS + r")\s*:?\s*$", re.I)
_HEADING_PREFIX_RE = re.compile(r"^(?:" + _HEADING_WORDS + r")\s*:\s*", re.I)
_ACTION_TERMS = (
    "we are looking", "we're looking", "seeking", "join", "will", "responsible", "build",
    "develop", "design", "analy", "maintain", "support", "help", "mencari", "bertanggung jawab",
    "bertugas", "mengembangkan", "menganalisis", "membangun", "membantu", "mengelola",
    "merancang", "melakukan",
)
_BOILERPLATE_TERMS = (
    "how to apply", "cara melamar", "send your cv", "kirim cv", "apply now", "lamar sekarang",
    "benefit", "perks", "competitive salary", "gaji kompetitif", "http://", "https://",
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _split_summary_sentences(text: str) -> list[str]:
    chunks: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        line = re.sub(r"^[•●▪◦*\-–—]\s*", "", line).strip()
        line = _HEADING_PREFIX_RE.sub("", line).strip()
        if not line or _HEADING_RE.match(line):
            continue
        for part in _SENTENCE_SPLIT_RE.split(line):
            part = re.sub(r"https?://\S+", "", part)
            part = re.sub(r"\s+", " ", part).strip(" -–—•*")
            if len(part) >= 20 and re.search(r"[A-Za-z]", part):
                chunks.append(part)
    return chunks


def _build_summary(cleaned: str) -> str | None:
    chunks = _split_summary_sentences(cleaned)
    if not chunks:
        return None
    scored = []
    for idx, chunk in enumerate(chunks):
        low = chunk.lower()
        score = 0
        if any(t in low for t in _ACTION_TERMS):
            score += 3
        if any(t in low for t in _BOILERPLATE_TERMS):
            score -= 4
        if len(chunk) >= 40:
            score += 1
        scored.append((score, idx, chunk))
    ranked = sorted(scored, key=lambda x: (-x[0], x[1]))
    picked = [x for x in ranked[:2] if x[0] >= 0]
    if not picked:
        picked = sorted(scored, key=lambda x: x[1])[:2]
    picked.sort(key=lambda x: x[1])
    summary = " ".join(x[2] for x in picked)
    summary = re.sub(r"\s+", " ", summary).strip()
    parts = [p for p in _SENTENCE_SPLIT_RE.split(summary) if p.strip()]
    if len(parts) > 2:
        summary = " ".join(parts[:2]).strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        cut = summary[:SUMMARY_MAX_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
        summary = (cut or summary[:SUMMARY_MAX_CHARS - 1]).rstrip() + "…"
    return summary if summary_is_safe(summary) else None


def summary_is_safe(summary: str | None, raw_description: Any = None) -> bool:
    """Reject summaries that could leak raw JD/HTML or exceed the public contract."""
    if summary is None:
        return True
    if not isinstance(summary, str) or not summary.strip():
        return False
    if len(summary) > SUMMARY_MAX_CHARS:
        return False
    if any(ch in summary for ch in ("\n", "\r", "\t")):
        return False
    if re.search(r"</?[A-Za-z][^>]*>", summary):
        return False
    if len(summary.split()) < 3 or not re.search(r"[A-Za-z]", summary):
        return False
    sentences = [s for s in _SENTENCE_SPLIT_RE.split(summary.strip()) if s.strip()]
    if len(sentences) > 2:
        return False
    if raw_description:
        cleaned = clean_description(raw_description)
        if cleaned and len(cleaned) > SUMMARY_MAX_CHARS and summary == cleaned:
            return False
    return True


# ---------------------------------------------------------------- skills
_SKILL_CACHE: dict[tuple, list[tuple[str, str, str, re.Pattern[str]]]] = {}


def _skill_matcher(taxonomy: dict) -> list[tuple[str, str, str, re.Pattern[str]]]:
    skills = taxonomy.get("skills") or {}
    sig = tuple(
        (str(sid), str((spec or {}).get("name") or sid), tuple((spec or {}).get("aliases") or []))
        for sid, spec in skills.items()
    )
    cached = _SKILL_CACHE.get(sig)
    if cached is not None:
        return cached
    matcher = []
    for sid, name, aliases in sig:
        for alias in aliases or (name,):
            alias_norm = _match_text(str(alias))
            if not alias_norm:
                continue
            matcher.append((name, sid, alias_norm, _term_pattern(alias_norm)))
    if len(_SKILL_CACHE) > 8:
        _SKILL_CACHE.clear()
    _SKILL_CACHE[sig] = matcher
    return matcher


def _extract_skills(title: str, description: str, taxonomy: dict) -> tuple[list[str], dict, float | None, str | None]:
    matcher = _skill_matcher(taxonomy)
    found: dict[str, dict] = {}
    fields = (("description", _match_text(description)), ("title", _match_text(title)))
    for field_name, text in fields:
        if not text:
            continue
        for name, sid, alias, pattern in matcher:
            if name in found:
                continue
            if pattern.search(text):
                conf = 0.9 if len(alias) <= 3 else 1.0
                found[name] = {
                    "alias": alias,
                    "field": field_name,
                    "confidence": conf,
                    "skill_id": sid,
                }
    skills = sorted(found)
    if not skills:
        return [], {}, None, None
    confidence = round(sum(v["confidence"] for v in found.values()) / len(found), 2)
    fields_used = {v["field"] for v in found.values()}
    if fields_used == {"title", "description"}:
        source = "title+description"
    else:
        source = next(iter(fields_used))
    evidence = {name: {k: v for k, v in info.items() if k != "skill_id"} for name, info in found.items()}
    return skills, evidence, confidence, source


# ---------------------------------------------------------------- years
_NUM_RE = re.compile(
    r"(?P<lo>\d{1,2})\s*"
    r"(?:(?:-|–|—|to|sampai|hingga)\s*(?P<hi>\d{1,2})\s*)?"
    r"(?P<plus>\+)?\s*(?:years?|yrs?|tahun)\b(?P<plus2>\s*\+)?",
    re.I,
)
_EXP_AFTER_RE = re.compile(
    r"\s*(?:of\s+)?(?:relevant\s+|professional\s+|hands-on\s+|working\s+|total\s+|"
    r"full[- ]time\s+|industry\s+|similar\s+)?(?:experience|pengalaman|bekerja|berpraktik|"
    r"di bidang|dalam bidang)",
    re.I,
)
_EXP_BEFORE_RE = re.compile(
    r"\b(?:experience|pengalaman|berpengalaman|minimal|minimum|min\.?|at\s+least|"
    r"sekurang[- ]kurangnya|paling\s+sedikit|lebih\s+dari|over|above|require[sd]?|"
    r"dibutuhkan|menguasai|having)\b",
    re.I,
)
_UPPER_ONLY_RE = re.compile(r"(?:up\s+to|maksimal|max(?:imum)?|paling\s+lama)\s*$", re.I)
_CONTRACT_AFTER_RE = re.compile(
    r"\s*(?:contract|kontrak|duration|masa\s+kerja|program|training|internship|magang|bond|perjanjian)",
    re.I,
)
_FRESH_RE = re.compile(
    r"\b(?:fresh\s+graduate[s]?|fresh\s+grad|new\s+grad|lulusan\s+baru|"
    r"no\s+(?:prior\s+|previous\s+)?experience(?:\s+(?:is\s+)?(?:required|needed|necessary))?"
    r"(?!\s+(?:requirements?|stated|mentioned))\b|tanpa\s+pengalaman|"
    r"tidak\s+(?:perlu|memiliki)\s+pengalaman|0\s+years?\s+(?:of\s+)?experience)\b",
    re.I,
)


def _parse_years(description: str) -> tuple[int | None, int | None, dict]:
    evidence: dict[str, Any] = {}
    if not description:
        return None, None, evidence
    text = re.sub(r"\s+", " ", description)
    min_candidates: list[tuple[int, int | None, str]] = []
    max_candidates: list[tuple[int, str]] = []
    for m in _NUM_RE.finditer(text):
        lo = int(m.group("lo"))
        hi = int(m.group("hi")) if m.group("hi") else None
        if lo < 0 or lo > 40 or (hi is not None and (hi < 0 or hi > 40 or hi < lo)):
            hi = None
        before = text[max(0, m.start() - 70):m.start()]
        after = text[m.end():m.end() + 70]
        near_before = before[-25:]
        plus = bool(m.group("plus") or m.group("plus2"))
        exp_after = bool(_EXP_AFTER_RE.match(after))
        exp_before = bool(_EXP_BEFORE_RE.search(before[-60:]))
        # "Usia 18-30 tahun" / "age 18-30" is an age limit, not experience.
        if re.search(r"(?:usia|umur|berusia|age)\s*(?:minimal|min\.?|maksimal|max\.?)?\s*$", near_before, re.I):
            continue
        upper_only = bool(_UPPER_ONLY_RE.search(near_before))
        if _CONTRACT_AFTER_RE.match(after) and not exp_after and not plus:
            continue
        if re.search(r"(?:contract|kontrak|durasi|masa\s+kerja)\s*$", near_before, re.I) and not exp_before:
            continue
        if not (exp_after or exp_before or plus):
            continue
        match_text = m.group(0).strip()
        if upper_only and hi is None:
            max_candidates.append((lo, match_text))
            continue
        min_candidates.append((lo, hi, match_text))
        if hi is not None:
            max_candidates.append((hi, match_text))

    min_years: int | None = None
    max_years: int | None = None
    if min_candidates:
        # Highest explicit minimum satisfies all stated minimum requirements.
        chosen = sorted(min_candidates, key=lambda x: (x[0], x[1] or x[0]), reverse=True)[0]
        min_years, chosen_hi, chosen_match = chosen
        evidence["min_years"] = {"field": "description", "match": chosen_match}
        if chosen_hi is not None:
            max_years = chosen_hi
            evidence["max_years"] = {"field": "description", "match": chosen_match}
        elif max_candidates:
            max_years = min(v for v, _ in max_candidates)
            evidence["max_years"] = {"field": "description", "match": min(
                max_candidates, key=lambda x: x[0])[1]}
    elif max_candidates:
        max_years = max(v for v, _ in max_candidates)
        evidence["max_years"] = {"field": "description", "match": max(
            max_candidates, key=lambda x: x[0])[1]}
    else:
        fresh = _FRESH_RE.search(text)
        if fresh:
            min_years = 0
            evidence["min_years"] = {"field": "description", "match": fresh.group(0)}

    if max_years is not None and min_years is not None and max_years < min_years:
        max_years = None
        evidence.pop("max_years", None)
    return min_years, max_years, evidence


# ---------------------------------------------------------------- level / arrangement / employment
def _level_from_title(title: str, taxonomy: dict) -> tuple[str | None, str | None]:
    levels = taxonomy.get("levels") or {}
    text = _match_text(title)
    if not text:
        return None, None
    priority = ("internship", "senior", "junior", "entry", "mid")
    for level in priority:
        for term in levels.get(level) or []:
            term_norm = _match_text(str(term))
            if term_norm and _term_pattern(term_norm).search(text):
                return level, str(term)
    return None, None


_DESC_LEVEL_PATTERNS: dict[str, tuple[str, ...]] = {
    "internship": ("internship program", "program magang", "program internship"),
    "entry": (
        "entry level", "entry-level", "fresh graduate", "fresh graduates", "fresh grad",
        "new grad", "lulusan baru", "no experience required", "tanpa pengalaman",
        "open to fresh graduates", "graduate program", "management trainee",
    ),
    "junior": ("junior level", "junior role", "junior position"),
    "mid": ("mid level", "mid-level", "intermediate level"),
    "senior": ("senior level", "senior-level", "senior role", "senior position"),
}


def _level_from_description(description: str) -> tuple[str | None, str | None]:
    text = _match_text(description)
    if not text:
        return None, None
    for level in ("internship", "entry", "senior", "junior", "mid"):
        for phrase in _DESC_LEVEL_PATTERNS[level]:
            if _term_pattern(phrase).search(text):
                return level, phrase
    return None, None


def _level_from_years(min_years: int | None) -> str | None:
    if min_years is None:
        return None
    if min_years <= 0:
        return "entry"
    if min_years == 1:
        return "junior"
    if min_years <= 4:
        return "mid"
    return "senior"


def _normalize_work_arrangement(value: Any) -> str | None:
    text = _match_text(str(value or ""))
    if not text:
        return None
    if "hybrid" in text or "hibrida" in text:
        return "hybrid"
    if any(x in text for x in ("remote", "wfh", "work from home", "bekerja dari rumah", "kerja dari rumah")):
        return "remote"
    if any(x in text for x in ("onsite", "on-site", "on site", "wfo", "work from office", "office")):
        return "onsite"
    return None


def _is_negated(text: str, start: int) -> bool:
    window = text[max(0, start - 25):start]
    return bool(re.search(r"(?:\bnot|\bno|\bnon[- ]?|\btidak|\bbukan)\s*$", window))


def _arrangement_from_text(text: str, taxonomy: dict) -> tuple[str | None, str | None, str | None]:
    if not text:
        return None, None, None
    match_text = _match_text(text)
    terms = taxonomy.get("work_arrangement_terms") or {}
    for arrangement in ("hybrid", "remote", "onsite"):
        for term in terms.get(arrangement) or []:
            term_norm = _match_text(str(term))
            if not term_norm:
                continue
            pat = _term_pattern(term_norm)
            for m in pat.finditer(match_text):
                if _is_negated(match_text, m.start()):
                    continue
                return arrangement, str(term), match_text[max(0, m.start() - 20):m.end() + 20]
    return None, None, None


def _normalize_employment_type(value: Any) -> str | None:
    text = _match_text(str(value or ""))
    if not text:
        return None
    if "intern" in text or "magang" in text:
        return "internship"
    if ("part" in text and "time" in text) or "paruh waktu" in text:
        return "part_time"
    if "contract" in text or "kontrak" in text or "fixed-term" in text or "fixed term" in text:
        return "contract"
    if "temporary" in text or text == "temp" or "sementara" in text:
        return "temporary"
    if "freelance" in text or "lepas" in text or "self-employed" in text:
        return "freelance"
    if ("full" in text and "time" in text) or "fulltime" in text or "permanent" in text \
            or "permanen" in text or "penuh waktu" in text or "tetap" in text:
        return "full_time"
    return None


def _employment_from_text(text: str, taxonomy: dict) -> tuple[str | None, str | None]:
    if not text:
        return None, None
    match_text = _match_text(text)
    terms = taxonomy.get("employment_type_terms") or {}
    for etype in ("internship", "part_time", "contract", "temporary", "freelance", "full_time"):
        for term in terms.get(etype) or []:
            term_norm = _match_text(str(term))
            if not term_norm:
                continue
            for m in _term_pattern(term_norm).finditer(match_text):
                if _is_negated(match_text, m.start()):
                    continue
                return etype, str(term)
    return None, None


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = int(float(value))
    except Exception:
        return None
    return n if n >= 0 else None


def _currency_or_none(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    return s or None


def _compute_confidence(sources: dict) -> dict:
    def val(key: str, default: float) -> float | None:
        return default if sources.get(key) else None
    level_conf = None
    if sources.get("level") == "title":
        level_conf = 0.95
    elif sources.get("level") == "description":
        level_conf = 0.85
    elif sources.get("level") == "years":
        level_conf = 0.8
    return {
        "skills": val("skills", 0.9),
        "min_years": val("min_years", 0.9),
        "max_years": val("max_years", 0.9),
        "level": level_conf,
        "summary_2sent": val("summary_2sent", 0.8),
        "work_arrangement": 0.95 if sources.get("work_arrangement") == "source_metadata"
        else (0.8 if sources.get("work_arrangement") == "location" else
              (0.75 if sources.get("work_arrangement") == "description" else None)),
        "employment_type": 0.95 if sources.get("employment_type") == "source_metadata"
        else (0.8 if sources.get("employment_type") == "description" else
              (0.7 if sources.get("employment_type") == "title" else None)),
        "salary": 1.0 if sources.get("salary") else None,
    }


def extract_job(rec: dict, taxonomy: dict | None = None) -> dict[str, Any]:
    """Extract structured fields from one job record.

    Returns the public-safe fields plus internal ``evidence`` (raw-ish matched snippets).
    Call ``public_payload`` before persisting to the public contract.
    """
    taxonomy = taxonomy if taxonomy is not None else load_cfg()["taxonomy"]
    title = clean_description(rec.get("title"))
    description = clean_description(rec.get("description"))

    skills, skill_evidence, skill_conf, skill_source = _extract_skills(
        title, description, taxonomy)
    min_years, max_years, year_evidence = _parse_years(description)

    level = None
    level_signal = None
    level_source = None
    level, matched = _level_from_title(title, taxonomy)
    if level:
        level_signal, level_source = matched, "title"
    else:
        level, matched = _level_from_description(description)
        if level:
            level_signal, level_source = matched, "description"
        else:
            level = _level_from_years(min_years)
            if level:
                level_signal, level_source = f"min_years={min_years}", "years"

    summary = _build_summary(description)

    arrangement = None
    arrangement_source = None
    arrangement_match = None
    raw_arr_meta = rec.get("work_arrangement")
    meta_arr = _normalize_work_arrangement(raw_arr_meta)
    if meta_arr:
        arrangement, arrangement_source, arrangement_match = meta_arr, "source_metadata", str(raw_arr_meta)
    else:
        loc_arr, loc_match, _ = _arrangement_from_text(str(rec.get("location") or ""), taxonomy)
        if loc_arr:
            arrangement, arrangement_source, arrangement_match = loc_arr, "location", loc_match
        else:
            desc_arr, desc_match, _ = _arrangement_from_text(description, taxonomy)
            if desc_arr:
                arrangement, arrangement_source, arrangement_match = desc_arr, "description", desc_match

    employment_type = None
    employment_source = None
    employment_match = None
    meta_emp = _normalize_employment_type(rec.get("employment_type"))
    if meta_emp:
        employment_type, employment_source, employment_match = meta_emp, "source_metadata", str(rec.get("employment_type"))
    else:
        desc_emp, desc_emp_match = _employment_from_text(description, taxonomy)
        if desc_emp:
            employment_type, employment_source, employment_match = desc_emp, "description", desc_emp_match
        else:
            title_emp, title_emp_match = _employment_from_text(title, taxonomy)
            if title_emp == "internship":
                employment_type, employment_source, employment_match = title_emp, "title", title_emp_match

    salary_min = _int_or_none(rec.get("salary_min"))
    salary_max = _int_or_none(rec.get("salary_max"))
    salary_currency = _currency_or_none(rec.get("salary_currency"))
    salary_present = any(v is not None for v in (salary_min, salary_max, salary_currency))

    sources = {
        "skills": skill_source,
        "min_years": "description" if min_years is not None else None,
        "max_years": "description" if max_years is not None else None,
        "level": level_source,
        "summary_2sent": "description" if summary else None,
        "work_arrangement": arrangement_source,
        "employment_type": employment_source,
        "salary": "source_metadata" if salary_present else None,
    }
    confidence = _compute_confidence(sources)

    evidence = {
        "skills": skill_evidence,
        "min_years": year_evidence.get("min_years"),
        "max_years": year_evidence.get("max_years"),
        "level": ({"field": level_source, "match": level_signal}
                  if level_source else None),
        "summary_2sent": ({"field": "description"} if summary else None),
        "work_arrangement": ({"field": arrangement_source, "match": arrangement_match}
                             if arrangement_source else None),
        "employment_type": ({"field": employment_source, "match": employment_match}
                            if employment_source else None),
        "salary": ({"field": "source_metadata"} if salary_present else None),
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "skills": skills,
        "min_years": min_years,
        "max_years": max_years,
        "level": level,
        "summary_2sent": summary,
        "work_arrangement": arrangement,
        "employment_type": employment_type,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "salary_currency": salary_currency,
        "confidence": confidence,
        "sources": sources,
        "evidence": evidence,
    }


def public_payload(result: dict) -> dict:
    """Strip internal evidence from an extraction result for silver/gold storage."""
    return {k: result.get(k) for k in PUBLIC_FIELDS}


def payload_shape_errors(payload: dict) -> list[str]:
    """Validate the public JSON shape; used by tests and callable by tooling."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["payload must be an object"]
    for key in PUBLIC_FIELDS:
        if key not in payload:
            errors.append(f"missing {key}")
    skills = payload.get("skills")
    if not isinstance(skills, list) or any(not isinstance(x, str) for x in skills):
        errors.append("skills must be a list of strings")
    for key in ("min_years", "max_years", "salary_min", "salary_max"):
        val = payload.get(key)
        if val is not None and (not isinstance(val, int) or isinstance(val, bool) or val < 0):
            errors.append(f"{key} must be non-negative int or null")
    for key, allowed in (("level", LEVELS), ("work_arrangement", WORK_ARRANGEMENTS),
                         ("employment_type", EMPLOYMENT_TYPES)):
        val = payload.get(key)
        if val is not None and val not in allowed:
            errors.append(f"{key} invalid: {val!r}")
    summary = payload.get("summary_2sent")
    if summary is not None and not summary_is_safe(summary):
        errors.append("summary_2sent unsafe")
    for key in ("confidence", "sources"):
        if not isinstance(payload.get(key), dict):
            errors.append(f"{key} must be an object")
    return errors


# ---------------------------------------------------------------- DB cache + runner
def _fallback_content_hash(row: dict) -> str:
    parts = [
        row.get("title") or "", row.get("company") or "", row.get("description") or "",
        row.get("location") or "", row.get("work_arrangement") or "",
        row.get("employment_type") or "", row.get("salary_min"), row.get("salary_max"),
        row.get("salary_currency"),
    ]
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _load_cached_hashes(conn, hashes: set[str]) -> set[str]:
    if not hashes:
        return set()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT content_hash FROM silver.job_extract WHERE content_hash = ANY(%s)",
            (list(hashes),),
        )
        return {row["content_hash"] for row in cur.fetchall()}


def run_extract(conn, limit: int | None = None, force: bool = False,
                source: str | None = None, taxonomy: dict | None = None) -> dict:
    """Extract active jobs; reuse cache keyed by content_hash unless force=True."""
    taxonomy = taxonomy if taxonomy is not None else load_cfg()["taxonomy"]
    sql = (
        "SELECT job_key, source, content_hash, title, company, description, location, "
        "work_arrangement, employment_type, salary_min, salary_max, salary_currency "
        "FROM silver.job WHERE status = 'active'"
    )
    params: list[Any] = []
    if source:
        sql += " AND source = %s"
        params.append(source)
    sql += " ORDER BY job_key"
    if limit is not None:
        sql += " LIMIT %s"
        params.append(int(limit))
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()

    jobs = []
    hashes: set[str] = set()
    with_description = 0
    for row in rows:
        h = row.get("content_hash") or _fallback_content_hash(row)
        jobs.append((row, h))
        hashes.add(h)
        if clean_description(row.get("description")):
            with_description += 1

    cached = set() if force else _load_cached_hashes(conn, hashes)
    cache_hits = extracted = failed = 0
    last_error = None
    for row, content_hash in jobs:
        if content_hash in cached:
            cache_hits += 1
            continue
        try:
            result = extract_job(row, taxonomy)
            payload = public_payload(result)
            evidence = result.get("evidence") or {}
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO silver.job_extract
                      (content_hash, extractor_version, payload, evidence, created_at, updated_at)
                    VALUES (%s, %s, %s::jsonb, %s::jsonb, now(), now())
                    ON CONFLICT (content_hash) DO UPDATE SET
                      extractor_version = EXCLUDED.extractor_version,
                      payload = EXCLUDED.payload,
                      evidence = EXCLUDED.evidence,
                      updated_at = now()
                    """,
                    (content_hash, EXTRACTOR_VERSION, json.dumps(payload, ensure_ascii=False),
                     json.dumps(evidence, ensure_ascii=False)),
                )
                # Keep silver.job enrichment columns in sync so gold.public_job
                # can read them without exposing extraction evidence/raw JD.
                cur.execute(
                    """
                    UPDATE silver.job
                    SET summary = %s,
                        skill_tags = %s,
                        level = %s
                    WHERE content_hash = %s
                    """,
                    (
                        payload.get("summary_2sent"),
                        payload.get("skills") or [],
                        payload.get("level"),
                        content_hash,
                    ),
                )
            cached.add(content_hash)
            extracted += 1
            if extracted % 100 == 0:
                conn.commit()
        except Exception as e:  # keep batch resilient; caller records error summary
            failed += 1
            last_error = f"{type(e).__name__}: {e}"[:300]
    if extracted:
        conn.commit()
    out = {
        "scanned": len(jobs),
        "cache_hits": cache_hits,
        "extracted": extracted,
        "failed": failed,
        "with_description": with_description,
        "without_description": len(jobs) - with_description,
        "extractor_version": EXTRACTOR_VERSION,
    }
    if last_error:
        out["last_error"] = last_error
    return out

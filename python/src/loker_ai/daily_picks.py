"""Daily Picks generation, hybrid ranking, reasons, TTL cleanup, and digest hook.

The worker runs once per WIB day at 08:00 (or catches up after a restart).
Ranking uses explainable keyword/preference signals and blends with local
1024-dim profile/job embeddings when available, falling back to keyword-only
scores if vectors are missing or unreadable. Picks store only safe public job
snapshot fields; dismissed jobs stay excluded across days.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, Protocol

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .email_digest import PostgresDigestRepository, enqueue_daily_picks_digest
from .go_client import GoClient

WIB = timezone(timedelta(hours=7), name="WIB")
SCHEDULE_HOUR_WIB = 8
MIN_PICKS = 5
MAX_PICKS = 8
TTL_DAYS = 7
HYBRID_SHORTLIST = 64
MAX_PER_COMPANY = 2
DISMISS_REASONS = frozenset(
    {"not_relevant", "wrong_role", "wrong_location", "wrong_level", "other"}
)

_WORD_RE = re.compile(r"[^a-z0-9+#]+")
_LEVEL_WORDS = (
    ("internship", ("intern", "internship", "magang")),
    ("entry", ("junior", "jr", "entry", "fresh graduate", "fresh grad")),
    ("senior", ("senior", "sr")),
    ("lead", ("lead", "head", "principal", "manager")),
)
_STOP_WORDS = frozenset({"and", "or", "the", "of", "in", "for", "a", "an", "to", "with"})
_SNAPSHOT_FIELDS = (
    "job_key",
    "slug",
    "cluster_key",
    "title",
    "company",
    "company_verified",
    "location",
    "work_arrangement",
    "employment_type",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_display",
    "role_family",
    "level",
    "summary",
    "skill_tags",
    "apply_url",
    "source",
    "verified",
    "posted_at",
    "last_verified_at",
)

logger = logging.getLogger("loker_ai.daily_picks")


class DailyPicksError(RuntimeError):
    """Safe classified failure for Daily Picks stages."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def wib_pick_date(now_seconds: float | None = None) -> str:
    value = time.time() if now_seconds is None else float(now_seconds)
    return datetime.fromtimestamp(value, WIB).date().isoformat()


def wib_now(now_seconds: float | None = None) -> datetime:
    value = time.time() if now_seconds is None else float(now_seconds)
    return datetime.fromtimestamp(value, WIB)


def schedule_due(now_seconds: float | None = None) -> bool:
    return wib_now(now_seconds).hour >= SCHEDULE_HOUR_WIB


def pick_expiry(now_seconds: float) -> datetime:
    return datetime.fromtimestamp(float(now_seconds), UTC) + timedelta(days=TTL_DAYS)


def _clean_text(value: object, max_length: int = 240) -> str:
    text = "".join(
        ch for ch in str(value or "") if ch not in "\r\n\x00" and ord(ch) >= 32
    ).strip()
    return text[:max_length]


def _norm(value: object) -> str:
    lowered = _clean_text(value, 2000).lower().replace("_", " ").replace("-", " ")
    return " ".join(_WORD_RE.sub(" ", lowered).split())


def _tokens(value: object) -> tuple[str, ...]:
    return tuple(tok for tok in _norm(value).split() if tok not in _STOP_WORDS)


def _unique_strings(values: Sequence[object], max_items: int = 100) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        text = _clean_text(raw, 120)
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= max_items:
            break
    return tuple(out)


def _int_or_none(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def parse_embedding(value: object) -> list[float] | None:
    """Parse pgvector text or a float array; reject invalid/non-finite vectors."""
    if value is None:
        return None
    raw: list[object]
    if isinstance(value, (list, tuple)):
        raw = list(value)
    elif isinstance(value, (str, bytes, bytearray)):
        text = value.decode("utf-8", "ignore") if isinstance(value, (bytes, bytearray)) else value
        text = text.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        elif text.startswith("{") and text.endswith("}"):
            text = text[1:-1]
        raw = [part for part in text.split(",") if part.strip()]
    else:
        return None
    if not raw:
        return None
    out: list[float] = []
    for item in raw:
        parsed = _float_or_none(item)
        if parsed is None:
            return None
        out.append(parsed)
    return out


def cosine_similarity(left: Sequence[float] | None, right: Sequence[float] | None) -> float | None:
    if not left or not right or len(left) != len(right):
        return None
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right, strict=True):
        if not (math.isfinite(a) and math.isfinite(b)):
            return None
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return None
    return max(0.0, min(1.0, dot / math.sqrt(left_norm * right_norm)))


def infer_level(title: object) -> str | None:
    text = _norm(title)
    for level, words in _LEVEL_WORDS:
        if any(word in text for word in words):
            return level
    return None


@dataclass(frozen=True)
class PickContext:
    skills: tuple[str, ...]
    target_roles: tuple[str, ...]
    role_families: tuple[str, ...]
    preferred_location: str
    work_setups: tuple[str, ...]
    preferred_level: str
    min_salary: int | None
    salary_currency: str


@dataclass(frozen=True)
class RankedPick:
    job_key: int
    score: float
    reason: str
    matched_skills: tuple[str, ...]
    why: dict[str, Any]
    job_snapshot: dict[str, Any]


@dataclass(frozen=True)
class ExcludedKeys:
    dismissed: frozenset[int] = frozenset()
    applied: frozenset[int] = frozenset()
    recent: frozenset[int] = frozenset()

    @property
    def all(self) -> frozenset[int]:
        return self.dismissed | self.applied | self.recent


def build_context(
    preferences: Mapping[str, Any] | None,
    profile: Mapping[str, Any] | None = None,
) -> PickContext:
    prefs = preferences or {}
    prof = profile or {}
    raw_skills = [
        *list(prefs.get("skills") or []),
        *list(prof.get("skills") or []),
    ]
    headline = _clean_text(prof.get("headline"), 120)
    target_roles = [x for x in (prefs.get("preferred_functions") or []) if str(x).strip()]
    if headline:
        target_roles.append(headline)
    return PickContext(
        skills=_unique_strings(raw_skills, 120),
        target_roles=_unique_strings(target_roles, 50),
        role_families=_unique_strings(
            [x for x in (prefs.get("role_families") or []) if str(x).strip()], 50
        ),
        preferred_location=_clean_text(prefs.get("preferred_location"), 120),
        work_setups=_unique_strings(
            [str(x).lower() for x in (prefs.get("work_setups") or [])], 10
        ),
        preferred_level=str(prefs.get("preferred_level") or "").strip().lower(),
        min_salary=_int_or_none(prefs.get("min_salary")),
        salary_currency=str(prefs.get("salary_currency") or "IDR").strip().upper(),
    )


def _safe_job_snapshot(job: Mapping[str, Any]) -> dict[str, Any]:
    snapshot: dict[str, Any] = {}
    for field in _SNAPSHOT_FIELDS:
        if field not in job:
            continue
        value = job.get(field)
        if field == "summary":
            snapshot[field] = _clean_text(value, 600)
        elif field == "skill_tags":
            snapshot[field] = list(_unique_strings(list(value or []), 50))
        elif isinstance(value, str):
            snapshot[field] = _clean_text(value, 300)
        elif isinstance(value, bool) or value is None:
            snapshot[field] = value
        elif isinstance(value, int):
            snapshot[field] = value
        else:
            snapshot[field] = _clean_text(value, 300)
    return snapshot


def _job_key(job: Mapping[str, Any]) -> int | None:
    value = _int_or_none(job.get("job_key"))
    return value if value is not None and value > 0 else None


def _eligible_job(job: Mapping[str, Any]) -> bool:
    if not isinstance(job, Mapping):
        return False
    if job.get("verified") is False:
        return False
    key = _job_key(job)
    slug = _clean_text(job.get("slug"), 200)
    title = _clean_text(job.get("title"), 240)
    return bool(key is not None and slug and title)


def _salary_eligible(job: Mapping[str, Any], context: PickContext) -> bool:
    if not context.min_salary or context.min_salary <= 0:
        return True
    job_currency = _clean_text(job.get("salary_currency"), 3).upper()
    if job_currency and context.salary_currency and job_currency != context.salary_currency:
        return True
    salary_max = _int_or_none(job.get("salary_max"))
    salary_min = _int_or_none(job.get("salary_min"))
    top = salary_max if salary_max is not None else salary_min
    if top is None:
        return True
    return top >= context.min_salary


def _matched_skills(job: Mapping[str, Any], context: PickContext) -> tuple[str, ...]:
    if not context.skills:
        return ()
    wanted = {skill.casefold() for skill in context.skills}
    tags = [tag for tag in _unique_strings(list(job.get("skill_tags") or []), 100)]
    matched = [tag for tag in tags if tag.casefold() in wanted]
    matched.sort(key=str.casefold)
    return tuple(matched)


def _role_match(job: Mapping[str, Any], context: PickContext) -> tuple[float, str | None]:
    targets = list(context.target_roles)
    for family in context.role_families:
        readable = family.replace("_", " ").strip()
        if readable:
            targets.append(readable)
    if not targets:
        return 0.0, None
    job_texts = [
        _norm(job.get("title")),
        _norm((job.get("role_family") or "").replace("_", " ")),
        _norm(job.get("summary")),
    ]
    combined = " ".join(text for text in job_texts if text)
    job_tokens = set(combined.split())
    best_score = 0.0
    best_label: str | None = None
    for raw_target in targets:
        target = _clean_text(raw_target, 100)
        target_norm = _norm(target.replace("_", " "))
        if not target_norm:
            continue
        if target_norm in combined:
            return 1.0, target.replace("_", " ")
        tokens = [tok for tok in _tokens(target.replace("_", " ")) if tok in job_tokens]
        all_tokens = _tokens(target.replace("_", " "))
        if not all_tokens:
            continue
        ratio = len(tokens) / len(all_tokens)
        if ratio > best_score:
            best_score = ratio
            best_label = target.replace("_", " ")
    if best_score >= 0.5:
        return best_score, best_label
    return 0.0, None


def _location_match(job: Mapping[str, Any], context: PickContext) -> tuple[float, str | None]:
    preferred = _norm(context.preferred_location)
    job_location = _clean_text(job.get("location"), 120)
    if preferred and job_location:
        normalized_job = _norm(job_location)
        if preferred in normalized_job or normalized_job in preferred:
            return 1.0, job_location
        pref_tokens = set(preferred.split())
        job_tokens = set(normalized_job.split())
        if pref_tokens and len(pref_tokens & job_tokens) / len(pref_tokens) >= 0.5:
            return 0.8, job_location
    arrangement = _clean_text(job.get("work_arrangement"), 20).lower()
    if arrangement and arrangement in set(context.work_setups):
        labels = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}
        return 1.0, labels.get(arrangement, arrangement.title())
    return 0.0, None


def _level_match(job: Mapping[str, Any], context: PickContext) -> tuple[float, str | None]:
    if not context.preferred_level:
        return 0.0, None
    job_level = _clean_text(job.get("level"), 20).lower() or infer_level(job.get("title"))
    if job_level and job_level == context.preferred_level:
        return 1.0, job_level
    return 0.0, None


def _score_job(
    job: Mapping[str, Any],
    context: PickContext,
    *,
    profile_embedding: Sequence[float] | None = None,
    job_embedding: Sequence[float] | None = None,
) -> tuple[float, str, tuple[str, ...], dict[str, Any]] | None:
    if not _salary_eligible(job, context):
        return None
    matched_skills = _matched_skills(job, context)
    tags = list(job.get("skill_tags") or [])
    if context.skills and tags:
        skill_score = min(1.0, len(matched_skills) / max(1, min(len(tags), len(context.skills))))
    else:
        skill_score = 0.0
    role_score, role_label = _role_match(job, context)
    location_score, location_label = _location_match(job, context)
    level_score, level_label = _level_match(job, context)
    keyword_score = (
        0.45 * skill_score + 0.25 * role_score + 0.15 * location_score + 0.15 * level_score
    )
    score = keyword_score
    similarity = cosine_similarity(profile_embedding, job_embedding)
    if similarity is not None:
        score = 0.6 * keyword_score + 0.4 * similarity
    score = round(max(0.0, min(1.0, score)), 4)

    why: dict[str, Any] = {"skills": list(matched_skills)}
    parts: list[str] = []
    if matched_skills:
        parts.append("Skills: " + ", ".join(matched_skills[:8]))
    if role_label:
        why["role"] = role_label
        parts.append("Role: " + role_label)
    if location_label:
        why["location"] = location_label
        parts.append("Location: " + location_label)
    if level_label:
        why["level"] = level_label
        parts.append("Level: " + level_label)
    reason = _clean_text("; ".join(parts), 240) if parts else "Active role on Loker"
    return score, reason, matched_skills, why


def _posted_timestamp(job: Mapping[str, Any]) -> float:
    raw = job.get("posted_at")
    if not isinstance(raw, str) or not raw.strip():
        return 0.0
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


@dataclass(frozen=True)
class _Scored:
    job_key: int
    score: float
    posted: float
    company: str
    cluster: str
    pick: RankedPick


def _scored_candidates(
    jobs: Sequence[Mapping[str, Any]],
    context: PickContext,
    *,
    excluded: frozenset[int],
    profile_embedding: Sequence[float] | None = None,
    job_embeddings: Mapping[int, Sequence[float]] | None = None,
) -> list[_Scored]:
    vectors = job_embeddings or {}
    seen_jobs: set[int] = set()
    scored: list[_Scored] = []
    for job in jobs:
        if not _eligible_job(job):
            continue
        key = _job_key(job)
        if key is None or key in excluded or key in seen_jobs:
            continue
        seen_jobs.add(key)
        job_vector = vectors.get(key)
        result = _score_job(
            job,
            context,
            profile_embedding=profile_embedding if job_vector else None,
            job_embedding=job_vector,
        )
        if result is None:
            continue
        score, reason, matched_skills, why = result
        company = _clean_text(job.get("company"), 120).casefold()
        cluster = _clean_text(job.get("cluster_key"), 200).casefold()
        pick = RankedPick(
            job_key=key,
            score=score,
            reason=reason,
            matched_skills=matched_skills,
            why=why,
            job_snapshot=_safe_job_snapshot(job),
        )
        scored.append(
            _Scored(
                job_key=key,
                score=score,
                posted=_posted_timestamp(job),
                company=company or f"job:{key}",
                cluster=cluster,
                pick=pick,
            )
        )
    scored.sort(key=lambda item: (-item.score, -item.posted, item.job_key))
    return scored


def _select_ranked(
    scored: Sequence[_Scored],
    *,
    limit: int,
    min_picks: int,
    max_per_company: int = MAX_PER_COMPANY,
) -> list[RankedPick]:
    limit = max(0, int(limit))
    min_picks = max(0, min(int(min_picks), limit))
    selected: list[_Scored] = []
    overflow: list[_Scored] = []
    seen_clusters: set[str] = set()
    company_counts: dict[str, int] = {}
    for candidate in scored:
        if len(selected) >= limit:
            break
        if candidate.cluster and candidate.cluster in seen_clusters:
            continue
        if max_per_company > 0 and company_counts.get(candidate.company, 0) >= max_per_company:
            overflow.append(candidate)
            continue
        selected.append(candidate)
        if candidate.cluster:
            seen_clusters.add(candidate.cluster)
        company_counts[candidate.company] = company_counts.get(candidate.company, 0) + 1
    if len(selected) < min_picks:
        for candidate in overflow:
            if len(selected) >= min_picks or len(selected) >= limit:
                break
            if candidate.cluster and candidate.cluster in seen_clusters:
                continue
            selected.append(candidate)
            if candidate.cluster:
                seen_clusters.add(candidate.cluster)
    selected.sort(key=lambda item: (-item.score, -item.posted, item.job_key))
    return [item.pick for item in selected[:limit]]


def rank_jobs(
    jobs: Sequence[Mapping[str, Any]],
    context: PickContext,
    *,
    excluded_keys: Sequence[int] | frozenset[int] = (),
    dismissed_keys: Sequence[int] | frozenset[int] = (),
    applied_keys: Sequence[int] | frozenset[int] = (),
    recent_keys: Sequence[int] | frozenset[int] = (),
    profile_embedding: Sequence[float] | None = None,
    job_embeddings: Mapping[int, Sequence[float]] | None = None,
    limit: int = MAX_PICKS,
    min_picks: int = MIN_PICKS,
    max_per_company: int = MAX_PER_COMPANY,
) -> list[RankedPick]:
    excluded_values: list[int] = []
    for raw in (*excluded_keys, *dismissed_keys, *applied_keys, *recent_keys):
        parsed = _int_or_none(raw)
        if parsed is not None:
            excluded_values.append(parsed)
    excluded = frozenset(excluded_values)
    scored = _scored_candidates(
        jobs,
        context,
        excluded=excluded,
        profile_embedding=profile_embedding,
        job_embeddings=job_embeddings,
    )
    return _select_ranked(
        scored,
        limit=limit,
        min_picks=min_picks,
        max_per_company=max_per_company,
    )


class DailyPicksRepositoryProtocol(Protocol):
    def active_user_ids(self) -> list[str]: ...

    def load_user_context(self, user_id: str) -> dict[str, Any]: ...

    def load_exclusions(self, user_id: str, pick_date: str, now: datetime) -> ExcludedKeys: ...

    def has_picks(self, user_id: str, pick_date: str) -> bool: ...

    def load_embeddings(
        self, user_id: str, job_keys: Sequence[int]
    ) -> tuple[list[float] | None, dict[int, list[float]]]: ...

    def save_picks(
        self, user_id: str, pick_date: str, picks: Sequence[RankedPick], now: datetime
    ) -> int: ...

    def cleanup_expired(self, now: datetime) -> int: ...

    def claim_run(self, run_date: str, now: datetime) -> bool: ...

    def finish_run(
        self,
        run_date: str,
        *,
        status: str,
        users_processed: int,
        picks_created: int,
        digests_enqueued: int,
        picks_expired: int,
        error_type: str | None,
    ) -> None: ...


class PostgresDailyPicksRepository:
    """Worker-scoped Daily Picks storage backed by the app Postgres database."""

    def __init__(self, dsn: str | None = None):
        import os

        self.dsn = (dsn if dsn is not None else os.getenv("QUEUE_DATABASE_URL") or "").strip()

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    def active_user_ids(self) -> list[str]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id
                FROM app.users
                WHERE status = 'active' AND deleted_at IS NULL
                ORDER BY id
                """
            )
            rows = cur.fetchall()
        return [str(row["id"]) for row in rows]

    def load_user_context(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                  coalesce(jp.preferred_functions, '{}'::text[]) AS preferred_functions,
                  coalesce(jp.role_families, '{}'::text[]) AS role_families,
                  jp.preferred_location,
                  coalesce(jp.work_setups, '{}'::text[]) AS work_setups,
                  jp.preferred_level,
                  coalesce(jp.skills, '{}'::text[]) AS skills,
                  jp.min_salary,
                  coalesce(jp.salary_currency, 'IDR') AS salary_currency,
                  coalesce(p.skills, '{}'::text[]) AS profile_skills,
                  p.headline
                FROM app.users u
                LEFT JOIN app.job_preference jp ON jp.user_id = u.id
                LEFT JOIN app.user_profile p ON p.user_id = u.id
                WHERE u.id = %s::uuid
                """,
                (user_id,),
            )
            row = cur.fetchone()
        if not row:
            return {}
        row = dict(row)
        return {
            "preferences": {
                "preferred_functions": row.get("preferred_functions"),
                "role_families": row.get("role_families"),
                "preferred_location": row.get("preferred_location"),
                "work_setups": row.get("work_setups"),
                "preferred_level": row.get("preferred_level"),
                "skills": row.get("skills"),
                "min_salary": row.get("min_salary"),
                "salary_currency": row.get("salary_currency"),
            },
            "profile": {
                "skills": row.get("profile_skills"),
                "headline": row.get("headline"),
            },
        }

    def load_exclusions(self, user_id: str, pick_date: str, now: datetime) -> ExcludedKeys:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT job_key
                FROM app.daily_pick
                WHERE user_id = %s::uuid AND status = 'dismissed'
                """,
                (user_id,),
            )
            dismissed = frozenset(int(row["job_key"]) for row in cur.fetchall())
            cur.execute(
                """
                SELECT DISTINCT job_key
                FROM app.daily_pick
                WHERE user_id = %s::uuid
                  AND status <> 'dismissed'
                  AND pick_date < %s::date
                  AND expires_at > %s
                """,
                (user_id, pick_date, now),
            )
            recent = frozenset(int(row["job_key"]) for row in cur.fetchall())
            cur.execute(
                """
                SELECT DISTINCT job_key
                FROM app.application
                WHERE user_id = %s::uuid
                """,
                (user_id,),
            )
            applied = frozenset(int(row["job_key"]) for row in cur.fetchall())
        return ExcludedKeys(dismissed=dismissed, applied=applied, recent=recent)

    def has_picks(self, user_id: str, pick_date: str) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT EXISTS(
                  SELECT 1 FROM app.daily_pick
                  WHERE user_id = %s::uuid AND pick_date = %s::date
                ) AS present
                """,
                (user_id, pick_date),
            )
            row = cur.fetchone()
        return bool(row and row.get("present"))

    def load_embeddings(
        self, user_id: str, job_keys: Sequence[int]
    ) -> tuple[list[float] | None, dict[int, list[float]]]:
        keys = sorted({int(key) for key in job_keys})
        if not keys:
            return None, {}
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT embedding FROM loker_vectors.profile_embedding WHERE user_id = %s::uuid",
                (user_id,),
            )
            row = cur.fetchone()
            profile = parse_embedding(row.get("embedding")) if row else None
            if not profile:
                return None, {}
            cur.execute(
                "SELECT job_key, embedding FROM loker_vectors.job_embedding WHERE job_key = ANY(%s)",
                (keys,),
            )
            job_vectors: dict[int, list[float]] = {}
            for item in cur.fetchall():
                vector = parse_embedding(item.get("embedding"))
                if vector and len(vector) == len(profile):
                    job_vectors[int(item["job_key"])] = vector
        return profile, job_vectors

    def save_picks(
        self, user_id: str, pick_date: str, picks: Sequence[RankedPick], now: datetime
    ) -> int:
        if not picks:
            return 0
        expires_at = now.astimezone(UTC) + timedelta(days=TTL_DAYS)
        created = 0
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(*) AS count
                FROM app.daily_pick
                WHERE user_id = %s::uuid AND pick_date = %s::date
                """,
                (user_id, pick_date),
            )
            row = cur.fetchone()
            if row and int(row.get("count") or 0) > 0:
                return 0
            for rank, pick in enumerate(picks, 1):
                cur.execute(
                    """
                    INSERT INTO app.daily_pick (
                      user_id, job_key, pick_date, rank, score, reason,
                      matched_skills, reason_details, status, job_snapshot, expires_at
                    )
                    VALUES (
                      %s::uuid, %s, %s::date, %s, %s, %s,
                      %s, %s::jsonb, 'new', %s::jsonb, %s
                    )
                    ON CONFLICT (user_id, pick_date, job_key) DO NOTHING
                    """,
                    (
                        user_id,
                        pick.job_key,
                        pick_date,
                        rank,
                        pick.score,
                        pick.reason,
                        list(pick.matched_skills),
                        json.dumps(pick.why, separators=(",", ":")),
                        json.dumps(pick.job_snapshot, separators=(",", ":"), default=str),
                        expires_at,
                    ),
                )
                created += max(cur.rowcount, 0)
        return created

    def cleanup_expired(self, now: datetime) -> int:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM app.daily_pick
                WHERE expires_at <= %s
                  AND status <> 'dismissed'
                """,
                (now,),
            )
            return max(cur.rowcount, 0)

    def claim_run(self, run_date: str, now: datetime) -> bool:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.daily_pick_run (run_date, status, started_at)
                VALUES (%s::date, 'running', %s::timestamptz)
                ON CONFLICT (run_date) DO UPDATE
                SET status = 'running',
                    started_at = EXCLUDED.started_at,
                    finished_at = NULL,
                    users_processed = 0,
                    picks_created = 0,
                    digests_enqueued = 0,
                    picks_expired = 0,
                    error_type = NULL
                WHERE app.daily_pick_run.status = 'failed'
                   OR (
                     app.daily_pick_run.status = 'running'
                     AND app.daily_pick_run.started_at < %s::timestamptz - interval '30 minutes'
                   )
                RETURNING run_date
                """,
                (run_date, now, now),
            )
            return cur.fetchone() is not None

    def finish_run(
        self,
        run_date: str,
        *,
        status: str,
        users_processed: int,
        picks_created: int,
        digests_enqueued: int,
        picks_expired: int,
        error_type: str | None,
    ) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.daily_pick_run
                SET status = %s,
                    finished_at = now(),
                    users_processed = %s,
                    picks_created = %s,
                    digests_enqueued = %s,
                    picks_expired = %s,
                    error_type = %s
                WHERE run_date = %s::date
                """,
                (
                    status,
                    users_processed,
                    picks_created,
                    digests_enqueued,
                    picks_expired,
                    _clean_text(error_type, 60) or None,
                    run_date,
                ),
            )


class GoPublicJobsClient:
    """Fetches all verified public jobs through the existing Go public API."""

    def __init__(self, client: GoClient, *, page_size: int = 100, max_pages: int = 1000):
        self.client = client
        self.page_size = max(1, min(int(page_size), 100))
        self.max_pages = max(1, int(max_pages))

    def list_public_jobs(self) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        seen: set[int] = set()
        offset = 0
        for _ in range(self.max_pages):
            try:
                payload = self.client.request_json(
                    "GET",
                    f"/v1/jobs?limit={self.page_size}&offset={offset}",
                )
            except Exception as exc:  # noqa: BLE001 - network/API outage keeps picks pending
                raise DailyPicksError("public_jobs_unavailable") from exc
            batch = payload.get("jobs") if isinstance(payload, dict) else None
            if not isinstance(batch, list):
                raise DailyPicksError("invalid_jobs_payload")
            if not batch:
                break
            for raw in batch:
                if not isinstance(raw, dict):
                    continue
                key = _int_or_none(raw.get("job_key"))
                if key is None or key <= 0 or key in seen:
                    continue
                seen.add(key)
                jobs.append(dict(raw))
            if len(batch) < self.page_size:
                break
            offset += len(batch)
        return jobs

    def close(self) -> None:
        self.client.close()


def _load_digest_enqueuer(
    dsn: str,
    outbox: Any,
    email_config: Any,
) -> Callable[[str, float], str]:
    repository = PostgresDigestRepository(dsn)

    def enqueue(user_id: str, now_seconds: float) -> str:
        return enqueue_daily_picks_digest(
            repository,
            outbox,
            email_config,
            user_id,
            now=now_seconds,
        )

    return enqueue


class DailyPicksService:
    """Runs one daily batch per WIB date and enqueues digest outbox rows."""

    def __init__(
        self,
        repository: DailyPicksRepositoryProtocol,
        jobs_client: Any,
        *,
        digest_enqueuer: Callable[[str, float], str] | None = None,
        tracer: trace.Tracer | None = None,
        log: logging.Logger | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.repository = repository
        self.jobs_client = jobs_client
        self.digest_enqueuer = digest_enqueuer
        self.tracer = tracer or trace.get_tracer("loker_ai.daily_picks")
        self.logger = log or logger
        self.clock = clock
        self._graph = self._build_graph()

    def close(self) -> None:
        close = getattr(self.jobs_client, "close", None)
        if callable(close):
            close()

    def _build_graph(self):
        from langgraph.graph import END, START, StateGraph

        graph = StateGraph(dict)
        graph.add_node("prepare", self._graph_prepare)
        graph.add_node("generate", self._graph_generate)
        graph.add_node("digest", self._graph_digest)
        graph.add_edge(START, "prepare")
        graph.add_conditional_edges(
            "prepare",
            lambda state: "generate" if state.get("needs_generate") else "digest",
            {"generate": "generate", "digest": "digest"},
        )
        graph.add_edge("generate", "digest")
        graph.add_edge("digest", END)
        return graph.compile()

    def _graph_prepare(self, state: dict[str, Any]) -> dict[str, Any]:
        user_id = str(state["user_id"])
        pick_date = str(state["run_date"])
        now_dt: datetime = state["now_dt"]
        if self.repository.has_picks(user_id, pick_date):
            return {**state, "needs_generate": False}
        loaded = self.repository.load_user_context(user_id)
        context = build_context(loaded.get("preferences"), loaded.get("profile"))
        exclusions = self.repository.load_exclusions(user_id, pick_date, now_dt)
        jobs = state.get("jobs") or []
        shortlist = rank_jobs(
            jobs,
            context,
            excluded_keys=exclusions.all,
            limit=HYBRID_SHORTLIST,
            min_picks=HYBRID_SHORTLIST,
            max_per_company=0,
        )
        profile_embedding: list[float] | None = None
        job_embeddings: dict[int, list[float]] = {}
        if shortlist:
            try:
                profile_embedding, job_embeddings = self.repository.load_embeddings(
                    user_id, [pick.job_key for pick in shortlist]
                )
            except Exception as exc:  # noqa: BLE001 - vectors are optional
                self.logger.warning(
                    "daily picks embeddings unavailable",
                    extra={"error_type": type(exc).__name__},
                )
                profile_embedding, job_embeddings = None, {}
        return {
            **state,
            "needs_generate": True,
            "context": context,
            "exclusions": exclusions,
            "profile_embedding": profile_embedding,
            "job_embeddings": job_embeddings,
        }

    def _graph_generate(self, state: dict[str, Any]) -> dict[str, Any]:
        context: PickContext = state["context"]
        exclusions: ExcludedKeys = state["exclusions"]
        picks = rank_jobs(
            state.get("jobs") or [],
            context,
            excluded_keys=exclusions.all,
            profile_embedding=state.get("profile_embedding"),
            job_embeddings=state.get("job_embeddings") or {},
            limit=MAX_PICKS,
            min_picks=MIN_PICKS,
        )
        created = self.repository.save_picks(
            str(state["user_id"]),
            str(state["run_date"]),
            picks,
            state["now_dt"],
        )
        return {**state, "picks_created": created}

    def _graph_digest(self, state: dict[str, Any]) -> dict[str, Any]:
        if self.digest_enqueuer is None:
            return {**state, "digest_status": "disabled", "digests_enqueued": 0}
        try:
            status = self.digest_enqueuer(str(state["user_id"]), float(state["now_seconds"]))
        except Exception as exc:  # noqa: BLE001 - picks stay saved; run retries digest
            self.logger.warning(
                "daily picks digest enqueue failed",
                extra={"error_type": type(exc).__name__},
            )
            return {
                **state,
                "digest_status": "failed",
                "digests_enqueued": 0,
                "digest_error": type(exc).__name__,
            }
        return {
            **state,
            "digest_status": status,
            "digests_enqueued": 1 if status == "enqueued" else 0,
        }

    def run_due(self, now_seconds: float | None = None) -> dict[str, Any]:
        now_value = self.clock() if now_seconds is None else float(now_seconds)
        run_date = wib_pick_date(now_value)
        if not schedule_due(now_value):
            return {
                "status": "before_schedule",
                "run_date": run_date,
                "users_processed": 0,
                "picks_created": 0,
                "digests_enqueued": 0,
                "picks_expired": 0,
            }
        now_dt = datetime.fromtimestamp(now_value, UTC)
        with self.tracer.start_as_current_span(
            "daily_picks.run", attributes={"loker.daily_picks.date": run_date}
        ) as span:
            if not self.repository.claim_run(run_date, now_dt):
                span.set_attribute("loker.daily_picks.status", "already_ran")
                return {
                    "status": "already_ran",
                    "run_date": run_date,
                    "users_processed": 0,
                    "picks_created": 0,
                    "digests_enqueued": 0,
                    "picks_expired": 0,
                }
            users_processed = 0
            picks_created = 0
            digests_enqueued = 0
            picks_expired = 0
            first_error: str | None = None
            try:
                jobs = self.jobs_client.list_public_jobs()
                picks_expired = self.repository.cleanup_expired(now_dt)
                for user_id in self.repository.active_user_ids():
                    users_processed += 1
                    try:
                        result = self._graph.invoke(
                            {
                                "user_id": user_id,
                                "run_date": run_date,
                                "now_seconds": now_value,
                                "now_dt": now_dt,
                                "jobs": jobs,
                            }
                        )
                        picks_created += int(result.get("picks_created") or 0)
                        digests_enqueued += int(result.get("digests_enqueued") or 0)
                        if result.get("digest_error"):
                            first_error = first_error or str(result["digest_error"])
                    except Exception as exc:  # noqa: BLE001 - isolate one user
                        first_error = first_error or type(exc).__name__
                        self.logger.error(
                            "daily picks user generation failed",
                            extra={"error_type": type(exc).__name__},
                        )
                status = "failed" if first_error else "ok"
            except DailyPicksError as exc:
                status = "failed"
                first_error = exc.code
            except Exception as exc:  # noqa: BLE001 - retry next tick
                status = "failed"
                first_error = type(exc).__name__
            self.repository.finish_run(
                run_date,
                status=status,
                users_processed=users_processed,
                picks_created=picks_created,
                digests_enqueued=digests_enqueued,
                picks_expired=picks_expired,
                error_type=first_error,
            )
            span.set_attribute("loker.daily_picks.status", status)
            span.set_attribute("loker.daily_picks.users_processed", users_processed)
            span.set_attribute("loker.daily_picks.picks_created", picks_created)
            span.set_attribute("loker.daily_picks.digests_enqueued", digests_enqueued)
            span.set_attribute("loker.daily_picks.picks_expired", picks_expired)
            if first_error:
                span.set_attribute("error.type", _clean_text(first_error, 60))
                span.set_status(Status(StatusCode.ERROR))
            self.logger.info(
                "daily picks run finished",
                extra={
                    "status": status,
                    "run_date": run_date,
                    "users_processed": users_processed,
                    "picks_created": picks_created,
                    "digests_enqueued": digests_enqueued,
                    "picks_expired": picks_expired,
                    "error_type": first_error or "none",
                },
            )
            return {
                "status": status,
                "run_date": run_date,
                "users_processed": users_processed,
                "picks_created": picks_created,
                "digests_enqueued": digests_enqueued,
                "picks_expired": picks_expired,
            }


def create_daily_picks_service(
    dsn: str,
    *,
    go_api_url: str,
    outbox: Any,
    email_config: Any,
    tracer: trace.Tracer | None = None,
    log: logging.Logger | None = None,
) -> DailyPicksService:
    """Build the production service using the Go public jobs API and digest outbox."""
    jobs_client = GoPublicJobsClient(GoClient(base_url=go_api_url, timeout=10.0))
    digest_enqueuer = _load_digest_enqueuer(dsn, outbox, email_config)
    return DailyPicksService(
        PostgresDailyPicksRepository(dsn),
        jobs_client,
        digest_enqueuer=digest_enqueuer,
        tracer=tracer,
        log=log,
    )

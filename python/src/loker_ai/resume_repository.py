"""Postgres persistence for Resume Studio usage and worker tailoring jobs."""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any

from .cv_processor import CVJobError
from .resume_llm import LLMUsageRecord

logger = logging.getLogger("loker_ai.resume_repository")
_SAFE_CODE_RE = re.compile(r"[^A-Za-z0-9_.:-]")


def _safe_code(value: str, fallback: str) -> str:
    return _SAFE_CODE_RE.sub("_", str(value or ""))[:120] or fallback


def _parse_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class PostgresUsageRepository:
    """Writes safe LLM usage metadata to app.llm_usage; never prompt text."""

    def __init__(self, dsn: str) -> None:
        self.dsn = (dsn or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    def record(self, usage: LLMUsageRecord) -> None:
        if not self.configured:
            return
        import psycopg

        queue_job_id: str | None = None
        if usage.queue_job_id:
            try:
                queue_job_id = str(uuid.UUID(str(usage.queue_job_id)))
            except ValueError:
                queue_job_id = None
        user_id: str | None = None
        if usage.user_id:
            try:
                user_id = str(uuid.UUID(str(usage.user_id)))
            except ValueError:
                user_id = None
        status = usage.status if usage.status in {"ok", "error", "capped"} else "error"
        try:
            with psycopg.connect(self.dsn, connect_timeout=5) as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app.llm_usage (
                      user_id, queue_job_id, provider, model, operation,
                      input_tokens, output_tokens, cost_micros, latency_ms, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        user_id,
                        queue_job_id,
                        usage.provider or "unknown",
                        usage.model or "unknown",
                        usage.operation or "unknown",
                        max(int(usage.input_tokens), 0),
                        max(int(usage.output_tokens), 0),
                        max(int(usage.cost_micros), 0),
                        max(int(usage.latency_ms), 0),
                        status,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - accounting failure must not break API
            logger.warning(
                "llm usage insert failed",
                extra={"error_type": type(exc).__name__, "operation": usage.operation},
            )


class ResumeRepository:
    """Worker/API repository for approved facts and tailored resume drafts."""

    def __init__(self, dsn: str) -> None:
        self.dsn = (dsn or "").strip()

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def load_verified_facts(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, kind, organization, title, location,
                       to_char(start_date, 'YYYY-MM-DD') AS start_date,
                       to_char(end_date, 'YYYY-MM-DD') AS end_date,
                       is_current, bullets, to_jsonb(skills) AS skills,
                       source_cv_id::text AS source_cv_id, source, verified,
                       metadata, created_at, updated_at
                FROM app.fact_bank_item
                WHERE user_id = %s
                  AND verified
                  AND deleted_at IS NULL
                ORDER BY created_at, id
                """,
                (user_id,),
            )
            rows = cur.fetchall()
        return [dict(row) for row in rows]

    def load_profile(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.email, p.full_name, p.headline, p.phone, p.location,
                       p.portfolio_url, p.linkedin_url, p.summary,
                       to_jsonb(COALESCE(p.skills, '{}'::text[])) AS skills,
                       p.years_experience
                FROM app.users u
                LEFT JOIN app.user_profile p ON p.user_id = u.id
                WHERE u.id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else {}

    def load_preferences(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT to_jsonb(preferred_functions) AS preferred_functions,
                       to_jsonb(role_families) AS role_families,
                       preferred_location, to_jsonb(work_setups) AS work_setups,
                       preferred_level, to_jsonb(skills) AS skills
                FROM app.job_preference
                WHERE user_id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else {}

    def load_resume(self, resume_id: str, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, user_id::text AS user_id, job_key,
                       job_snapshot, custom_jd, target_title, content, fact_check,
                       plan, status, plan_approved_at, version,
                       approved_at, share_token_hash, share_revoked_at,
                       shared_at, exported_at, discarded_at, created_at, updated_at
                FROM app.tailored_resume
                WHERE id = %s AND user_id = %s
                """,
                (resume_id, user_id),
            )
            row = cur.fetchone()
        if not row:
            return None
        result = dict(row)
        for key in ("job_snapshot", "content", "fact_check", "plan"):
            result[key] = _parse_json(result.get(key))
        return result

    def update_draft(
        self,
        *,
        resume_id: str,
        user_id: str,
        expected_version: int,
        content: dict[str, Any],
        fact_check: dict[str, Any],
    ) -> bool:
        content_json = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
        check_json = json.dumps(fact_check, separators=(",", ":"), ensure_ascii=False)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.tailored_resume
                SET content = %s::jsonb,
                    fact_check = %s::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = %s
                  AND user_id = %s
                  AND status = 'draft'
                  AND plan_approved_at IS NOT NULL
                  AND version = %s
                """,
                (content_json, check_json, resume_id, user_id, expected_version),
            )
            return cur.rowcount == 1

    def insert_usage(self, usage: LLMUsageRecord) -> None:
        PostgresUsageRepository(self.dsn).record(usage)


class ResumeJobError(CVJobError):
    """Queue failure reusing the worker's safe error classification."""

    def __init__(self, code: str, *, retryable: bool = False):
        super().__init__(_safe_code(code, "resume_job_failed"), retryable=retryable)


RESUME_TAILOR_JOB_KINDS = {"resume_tailor", "tailor_resume"}


class ResumeTailorProcessor:
    """Processes optional ``resume_tailor`` queue jobs (draft an approved plan).

    The queue payload carries only ``tailored_resume_id`` and ``user_id``;
    facts/profile/JD stay in Postgres and are never copied into queue results.
    """

    KINDS = RESUME_TAILOR_JOB_KINDS

    def __init__(self, repository: ResumeRepository, workflow, *, tracer=None):
        self.repository = repository
        self.workflow = workflow
        self.tracer = tracer

    @staticmethod
    def _ids(payload: dict[str, object]) -> tuple[str, str] | None:
        resume_raw = payload.get("tailored_resume_id") or payload.get("resume_id")
        user_raw = payload.get("user_id")
        if not isinstance(resume_raw, str) or not isinstance(user_raw, str):
            return None
        try:
            resume_id = str(uuid.UUID(resume_raw.strip()))
            user_id = str(uuid.UUID(user_raw.strip()))
        except ValueError:
            return None
        return resume_id, user_id

    def process(self, job) -> dict[str, object]:
        ids = self._ids(job.payload)
        if ids is None:
            raise ResumeJobError("invalid_payload", retryable=False)
        resume_id, user_id = ids
        try:
            resume = self.repository.load_resume(resume_id, user_id)
        except Exception as exc:  # noqa: BLE001
            raise ResumeJobError("database_unavailable", retryable=True) from exc
        if resume is None:
            raise ResumeJobError("resume_not_found", retryable=False)
        if resume.get("status") != "draft" or not resume.get("plan_approved_at"):
            raise ResumeJobError("invalid_state", retryable=False)
        try:
            facts = self.repository.load_verified_facts(user_id)
            profile = self.repository.load_profile(user_id)
            preferences = self.repository.load_preferences(user_id)
        except Exception as exc:  # noqa: BLE001
            raise ResumeJobError("database_unavailable", retryable=True) from exc
        request = {
            "job_key": resume.get("job_key"),
            "job": resume.get("job_snapshot") or {},
            "custom_jd": resume.get("custom_jd"),
            "target_title": resume.get("target_title"),
            "facts": facts,
            "profile": profile,
            "preferences": preferences,
            "plan": resume.get("plan") or {},
        }
        try:
            content, fact_check = self.workflow.draft(
                request,
                user_id=user_id,
                queue_job_id=job.id,
            )
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", "resume_workflow_failed")
            retryable = code in {"llm_timeout", "llm_unavailable", "llm_rate_limited"}
            raise ResumeJobError(str(code), retryable=retryable) from exc
        try:
            updated = self.repository.update_draft(
                resume_id=resume_id,
                user_id=user_id,
                expected_version=int(resume.get("version") or 1),
                content=content,
                fact_check=fact_check,
            )
        except Exception as exc:  # noqa: BLE001
            raise ResumeJobError("database_unavailable", retryable=True) from exc
        if not updated:
            raise ResumeJobError("version_conflict", retryable=False)
        counts = fact_check.get("counts") if isinstance(fact_check, dict) else {}
        return {
            "tailored_resume_id": resume_id,
            "fact_check_status": str(fact_check.get("status") or "unknown")
            if isinstance(fact_check, dict)
            else "unknown",
            "red_findings": int((counts or {}).get("red") or 0),
            "yellow_findings": int((counts or {}).get("yellow") or 0),
        }

    def on_terminal_failure(self, job, error_code: str) -> None:
        return None

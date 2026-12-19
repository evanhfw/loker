"""Postgres persistence for CV metadata updates and pending fact proposals."""

from __future__ import annotations

import json
import re
from datetime import date

from .cv_parser import FACT_KINDS

_SAFE_ERROR_CODE_RE = re.compile(r"[^A-Za-z0-9_.:-]")


def _safe_code(value: str, fallback: str) -> str:
    cleaned = _SAFE_ERROR_CODE_RE.sub("_", str(value or ""))[:120]
    return cleaned or fallback


def _parse_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


class CVRepository:
    """Worker-scoped DB access; never writes fact_bank_item or approved status."""

    def __init__(self, dsn: str):
        self.dsn = (dsn or "").strip()

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def get_cv_document(self, cv_id: str) -> dict[str, object] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id,
                       user_id::text AS user_id,
                       file_name,
                       mime_type,
                       size_bytes,
                       sha256,
                       r2_object_key,
                       status,
                       parse_error,
                       parse_version,
                       parsed_at,
                       raw_deleted_at,
                       deleted_at,
                       include_in_ai_memory
                FROM app.cv_document
                WHERE id = %s
                """,
                (cv_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def mark_parsing(self, cv_id: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.cv_document
                SET status = 'parsing',
                    parse_error = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND deleted_at IS NULL
                  AND status NOT IN ('parsed', 'deleted')
                """,
                (cv_id,),
            )

    def mark_parsed(self, cv_id: str, parser_version: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.cv_document
                SET status = 'parsed',
                    parse_error = NULL,
                    parsed_at = COALESCE(parsed_at, now()),
                    parse_version = %s,
                    updated_at = now()
                WHERE id = %s
                  AND deleted_at IS NULL
                  AND status <> 'deleted'
                """,
                (parser_version, cv_id),
            )

    def mark_failed(self, cv_id: str, error_code: str) -> None:
        safe_code = _safe_code(error_code, "parse_failed")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.cv_document
                SET status = 'failed',
                    parse_error = %s,
                    updated_at = now()
                WHERE id = %s
                  AND deleted_at IS NULL
                  AND status <> 'deleted'
                """,
                (safe_code, cv_id),
            )

    def clear_raw_object(self, cv_id: str) -> None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.cv_document
                SET r2_object_key = NULL,
                    raw_deleted_at = now(),
                    updated_at = now()
                WHERE id = %s
                """,
                (cv_id,),
            )

    def insert_proposals(
        self,
        *,
        user_id: str,
        source_cv_id: str,
        cv_sha256: str,
        parser_version: str,
        candidates: list[dict[str, object]],
    ) -> int:
        """Insert pending proposals only; existing rows are never overwritten."""
        inserted = 0
        with self._connect() as conn, conn.cursor() as cur:
            for candidate in candidates:
                kind = str(candidate.get("kind") or "")
                if kind not in FACT_KINDS:
                    continue
                raw_bullets = candidate.get("bullets")
                bullets = raw_bullets if isinstance(raw_bullets, list) else []
                raw_skills = candidate.get("skills")
                skills = raw_skills if isinstance(raw_skills, list) else []
                cur.execute(
                    """
                    INSERT INTO app.fact_proposal (
                      id, user_id, source_cv_id, cv_sha256, parser_version,
                      kind, organization, title, location, start_date, end_date,
                      is_current, bullets, skills, source_snippet, confidence
                    )
                    VALUES (
                      %s, %s, %s, %s, %s,
                      %s, %s, %s, %s, %s, %s,
                      %s, %s::jsonb, %s, %s, %s
                    )
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        str(candidate["id"]),
                        user_id,
                        source_cv_id,
                        cv_sha256,
                        parser_version,
                        kind,
                        candidate.get("organization"),
                        candidate.get("title"),
                        candidate.get("location"),
                        _parse_date(candidate.get("start_date")),
                        _parse_date(candidate.get("end_date")),
                        bool(candidate.get("is_current")),
                        json.dumps(bullets, separators=(",", ":")),
                        [str(skill) for skill in skills],
                        str(candidate.get("source_snippet") or "")[:500],
                        float(candidate.get("confidence") or 0.0),
                    ),
                )
                inserted += max(cur.rowcount, 0)
        return inserted

    def count_proposals_by_hash(
        self,
        *,
        user_id: str,
        cv_sha256: str,
        parser_version: str,
    ) -> int:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(*)::int AS count
                FROM app.fact_proposal
                WHERE user_id = %s
                  AND cv_sha256 = %s
                  AND parser_version = %s
                """,
                (user_id, cv_sha256, parser_version),
            )
            row = cur.fetchone()
        return int(row["count"]) if row else 0

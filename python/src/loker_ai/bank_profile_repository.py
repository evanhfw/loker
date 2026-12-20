"""Postgres persistence for Bank Profile chat threads, messages and proposals.

Uses ``QUEUE_DATABASE_URL`` (loker_ai role): SELECT on approved facts/profile,
read/write its own chat thread/messages, INSERT pending proposals and
INSERT-only llm_usage. It never writes app.fact_bank_item or approval columns.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import date, datetime
from typing import Any

from .bank_profile_guardrails import FACT_KINDS_SET, fact_fields_from_row


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def proposal_row(row: dict[str, Any]) -> dict[str, Any]:
    before = row.get("before")
    proposed = row.get("proposed")
    evidence = row.get("evidence")
    return {
        "id": str(row["id"]),
        "thread_id": str(row["thread_id"]) if row.get("thread_id") is not None else None,
        "scope": str(row.get("scope_key") or "profile"),
        "operation": str(row["operation"]),
        "target_fact_id": str(row["target_fact_id"]) if row.get("target_fact_id") else None,
        "target_fact_version": row.get("target_fact_version"),
        "kind": str(row["kind"]),
        "before": before if isinstance(before, dict) else None,
        "proposed": proposed if isinstance(proposed, dict) else {},
        "evidence": evidence if isinstance(evidence, list) else [],
        "rationale": str(row.get("rationale") or ""),
        "status": str(row["status"]),
        "fact_bank_item_id": (
            str(row["fact_bank_item_id"]) if row.get("fact_bank_item_id") else None
        ),
        "reviewed_at": _iso(row.get("reviewed_at")),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
    }


class BankProfileRepository:
    def __init__(self, dsn: str | None = None):
        self.dsn = (
            dsn
            if dsn is not None
            else (os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or "")
        ).strip()

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def get_profile_context(self, user_id: str) -> dict[str, Any]:
        if not self.configured:
            return {}
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT headline, location, summary, skills, years_experience
                FROM app.user_profile
                WHERE user_id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
        if not row:
            return {
                "headline": None,
                "location": None,
                "summary": None,
                "skills": [],
                "years_experience": None,
            }
        skills = row.get("skills")
        if isinstance(skills, str):
            try:
                skills = json.loads(skills)
            except ValueError:
                skills = []
        return {
            "headline": row.get("headline"),
            "location": row.get("location"),
            "summary": row.get("summary"),
            "skills": [str(item) for item in (skills or [])],
            "years_experience": row.get("years_experience"),
        }

    def list_approved_facts(self, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, kind, organization, title, location,
                       start_date, end_date, is_current, bullets, skills, version
                FROM app.fact_bank_item
                WHERE user_id = %s
                  AND verified = true
                  AND deleted_at IS NULL
                ORDER BY updated_at DESC, id DESC
                LIMIT %s
                """,
                (user_id, max(1, int(limit))),
            )
            rows = cur.fetchall()
        return [dict(row) for row in rows]

    def scope_exists(self, user_id: str, scope: str) -> bool:
        if not self.configured:
            return False
        with self._connect() as conn, conn.cursor() as cur:
            if scope == "profile":
                cur.execute(
                    """
                    SELECT 1 FROM app.users
                    WHERE id = %s AND status = 'active' AND deleted_at IS NULL
                    """,
                    (user_id,),
                )
            else:
                cur.execute(
                    """
                    SELECT 1 FROM app.cv_document
                    WHERE id = %s
                      AND user_id = %s
                      AND deleted_at IS NULL
                      AND status <> 'deleted'
                    """,
                    (scope, user_id),
                )
            return cur.fetchone() is not None

    def get_or_create_thread(self, user_id: str, scope: str) -> dict[str, Any]:
        with self._connect() as conn:
            return self._get_or_create_thread(conn, user_id, scope)

    def get_thread_by_scope(self, user_id: str, scope: str) -> dict[str, Any] | None:
        if not self.configured:
            return None
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, user_id::text AS user_id,
                       scope_key, run_id::text AS run_id, status,
                       created_at, updated_at
                FROM app.bank_profile_chat_thread
                WHERE user_id = %s AND scope_key = %s
                """,
                (user_id, scope),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def _get_or_create_thread(self, conn, user_id: str, scope: str) -> dict[str, Any]:  # noqa: ANN001
        with conn.cursor() as cur:
            for _ in range(2):
                cur.execute(
                    """
                    INSERT INTO app.bank_profile_chat_thread (
                      id, user_id, scope_key, run_id, status
                    ) VALUES (%s, %s, %s, %s, 'idle')
                    ON CONFLICT (user_id, scope_key) DO NOTHING
                    """,
                    (str(uuid.uuid4()), user_id, scope, str(uuid.uuid4())),
                )
                cur.execute(
                    """
                    SELECT id::text AS id, user_id::text AS user_id,
                           scope_key, run_id::text AS run_id, status,
                           created_at, updated_at
                    FROM app.bank_profile_chat_thread
                    WHERE user_id = %s AND scope_key = %s
                    """,
                    (user_id, scope),
                )
                row = cur.fetchone()
                if row is not None:
                    return dict(row)
        raise RuntimeError("thread_unavailable")

    def update_thread(
        self,
        thread_id: str,
        *,
        status: str,
        rotate_run: bool = False,
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.bank_profile_chat_thread
                SET status = %s,
                    run_id = CASE WHEN %s THEN gen_random_uuid() ELSE run_id END,
                    updated_at = now()
                WHERE id = %s
                RETURNING id::text AS id, user_id::text AS user_id,
                          scope_key, run_id::text AS run_id, status,
                          created_at, updated_at
                """,
                (status, rotate_run, thread_id),
            )
            row = cur.fetchone()
        if row is None:
            raise RuntimeError("thread_not_found")
        return dict(row)

    def list_messages(
        self,
        thread_id: str,
        user_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, role, kind, content, created_at
                FROM (
                  SELECT id, sort_order, role, kind, content, created_at
                  FROM app.bank_profile_chat_message
                  WHERE thread_id = %s AND user_id = %s
                  ORDER BY sort_order DESC
                  LIMIT %s
                ) recent
                ORDER BY sort_order ASC
                """,
                (thread_id, user_id, max(1, int(limit))),
            )
            rows = cur.fetchall()
        return [
            {
                "id": str(row["id"]),
                "role": str(row["role"]),
                "kind": str(row["kind"]),
                "content": str(row["content"]),
                "created_at": _iso(row.get("created_at")),
            }
            for row in rows
        ]

    def append_messages(
        self,
        thread_id: str,
        user_id: str,
        messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        stored: list[dict[str, Any]] = []
        if not messages:
            return stored
        with self._connect() as conn, conn.cursor() as cur:
            for message in messages:
                role = str(message.get("role") or "")
                kind = str(message.get("kind") or "message")
                content = str(message.get("content") or "")[:8000]
                if role not in {"user", "assistant"} or not content:
                    continue
                if kind not in {"message", "question", "guardrail", "error"}:
                    kind = "message"
                cur.execute(
                    """
                    INSERT INTO app.bank_profile_chat_message (
                      id, thread_id, user_id, role, kind, content
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id::text AS id, role, kind, content, created_at
                    """,
                    (str(uuid.uuid4()), thread_id, user_id, role, kind, content),
                )
                row = cur.fetchone()
                if row:
                    stored.append(
                        {
                            "id": str(row["id"]),
                            "role": str(row["role"]),
                            "kind": str(row["kind"]),
                            "content": str(row["content"]),
                            "created_at": _iso(row.get("created_at")),
                        }
                    )
        return stored

    def insert_pending_proposals(
        self,
        *,
        user_id: str,
        thread_id: str,
        scope: str,
        drafts: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not drafts:
            return []
        ids: list[str] = []
        with self._connect() as conn, conn.cursor() as cur:
            for draft in drafts:
                kind = str(draft.get("kind") or "")
                if kind not in FACT_KINDS_SET:
                    continue
                proposal_id = str(draft["id"])
                ids.append(proposal_id)
                before = draft.get("before")
                proposed = draft.get("proposed")
                evidence = draft.get("evidence")
                cur.execute(
                    """
                    INSERT INTO app.bank_profile_proposal (
                      id, user_id, thread_id, scope_key, operation,
                      target_fact_id, target_fact_version, kind,
                      before, proposed, evidence, rationale
                    ) VALUES (
                      %s, %s, %s, %s, %s,
                      %s, %s, %s,
                      %s::jsonb, %s::jsonb, %s::jsonb, %s
                    )
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        proposal_id,
                        user_id,
                        thread_id,
                        scope,
                        draft["operation"],
                        draft.get("target_fact_id"),
                        draft.get("target_fact_version"),
                        kind,
                        json.dumps(before, separators=(",", ":")) if before is not None else None,
                        json.dumps(proposed, separators=(",", ":")),
                        json.dumps(evidence or [], separators=(",", ":")),
                        str(draft.get("rationale") or "")[:500],
                    ),
                )
            if not ids:
                return []
            cur.execute(
                """
                SELECT id::text AS id, thread_id::text AS thread_id, scope_key,
                       operation, target_fact_id::text AS target_fact_id,
                       target_fact_version, kind, before, proposed, evidence,
                       rationale, status, fact_bank_item_id::text AS fact_bank_item_id,
                       reviewed_at, created_at, updated_at
                FROM app.bank_profile_proposal
                WHERE id = ANY(%s::uuid[]) AND user_id = %s
                """,
                (ids, user_id),
            )
            rows = {str(row["id"]): proposal_row(dict(row)) for row in cur.fetchall()}
        return [rows[proposal_id] for proposal_id in ids if proposal_id in rows]

    def daily_spend_micros(self) -> int:
        if not self.configured:
            return 0
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT COALESCE(sum(cost_micros), 0)::bigint AS total
                FROM app.llm_usage
                WHERE created_at >= (date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc')
                """
            )
            row = cur.fetchone()
        return int(row["total"] or 0) if row else 0

    def record_llm_usage(
        self,
        *,
        user_id: str | None,
        provider: str,
        model: str,
        operation: str,
        input_tokens: int,
        output_tokens: int,
        cost_micros: int,
        latency_ms: int,
        status: str,
    ) -> None:
        if not self.configured:
            return
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.llm_usage (
                  user_id, provider, model, operation, input_tokens,
                  output_tokens, cost_micros, latency_ms, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    provider,
                    model or "unknown",
                    operation,
                    max(int(input_tokens), 0),
                    max(int(output_tokens), 0),
                    max(int(cost_micros), 0),
                    max(int(latency_ms), 0),
                    status if status in {"ok", "error", "capped"} else "error",
                ),
            )

    # Used as the default chat-history limit helper by callers/tests.
    @staticmethod
    def normalize_fact(row: dict[str, Any]) -> dict[str, Any]:
        normalized = fact_fields_from_row(row)
        return {**row, "fields": normalized}

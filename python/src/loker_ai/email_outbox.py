"""Postgres email outbox consumer and delivery processor."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .email_provider import (
    EmailMessage,
    EmailSendError,
    EmailSender,
    FixedWindowRateLimiter,
    safe_error_code,
)
from .metrics import Metrics

_SAFE_CODE_RE = re.compile(r"[^A-Za-z0-9_.:-]")


@dataclass(frozen=True)
class ClaimedEmail:
    id: str
    user_id: str | None
    to_email: str
    template: str
    subject: str
    payload: dict[str, object]
    attempts: int
    max_attempts: int
    idempotency_key: str
    created_at: datetime | None = None


@dataclass(frozen=True)
class EmailFailResult:
    status: str
    attempts: int
    max_attempts: int


class EmailOutboxStore:
    """Worker-scoped app.email_outbox access backed by Postgres."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        lease_seconds: float = 300.0,
        retry_base_seconds: float = 30.0,
        retry_max_seconds: float = 3600.0,
    ):
        self.dsn = (
            dsn
            if dsn is not None
            else (_env("QUEUE_DATABASE_URL") or _env("DATABASE_URL") or "")
        ).strip()
        self.lease_seconds = max(float(lease_seconds), 1.0)
        self.retry_base_seconds = max(float(retry_base_seconds), 0.0)
        self.retry_max_seconds = max(float(retry_max_seconds), 0.0)

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def recover_expired(self) -> list[dict[str, object]]:
        if not self.configured:
            return []
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                WITH expired AS (
                  SELECT id, attempts, max_attempts
                  FROM app.email_outbox
                  WHERE status = 'sending'
                    AND lease_expires_at IS NOT NULL
                    AND lease_expires_at < now()
                  FOR UPDATE SKIP LOCKED
                )
                UPDATE app.email_outbox o
                SET status = CASE
                      WHEN expired.attempts >= expired.max_attempts THEN 'failed'
                      ELSE 'pending'
                    END,
                    scheduled_at = CASE
                      WHEN expired.attempts >= expired.max_attempts THEN o.scheduled_at
                      ELSE now()
                    END,
                    last_error = COALESCE(o.last_error, 'lease_expired'),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                FROM expired
                WHERE o.id = expired.id
                RETURNING o.id::text AS id,
                          o.template,
                          o.attempts,
                          o.max_attempts,
                          o.status
                """
            )
            return [dict(row) for row in cur.fetchall()]

    def claim(self, worker_id: str) -> ClaimedEmail | None:
        if not self.configured:
            return None
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                WITH next_email AS (
                  SELECT id
                  FROM app.email_outbox
                  WHERE status = 'pending'
                    AND scheduled_at <= now()
                  ORDER BY scheduled_at ASC, created_at ASC
                  FOR UPDATE SKIP LOCKED
                  LIMIT 1
                )
                UPDATE app.email_outbox o
                SET status = 'sending',
                    attempts = o.attempts + 1,
                    locked_by = %s,
                    locked_at = now(),
                    lease_expires_at = now() + make_interval(secs => %s::double precision),
                    updated_at = now()
                FROM next_email n
                WHERE o.id = n.id
                RETURNING o.id::text AS id,
                          o.user_id::text AS user_id,
                          o.to_email,
                          o.template,
                          o.subject,
                          o.payload,
                          o.attempts,
                          o.max_attempts,
                          COALESCE(o.idempotency_key, 'email:' || o.id::text) AS idempotency_key,
                          o.created_at
                """,
                (worker_id, self.lease_seconds),
            )
            row = cur.fetchone()
        if row is None:
            return None
        payload = row.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        return ClaimedEmail(
            id=str(row["id"]),
            user_id=str(row["user_id"]) if row.get("user_id") is not None else None,
            to_email=str(row.get("to_email") or ""),
            template=str(row.get("template") or ""),
            subject=str(row.get("subject") or ""),
            payload=payload,
            attempts=int(row.get("attempts") or 0),
            max_attempts=int(row.get("max_attempts") or 1),
            idempotency_key=str(row.get("idempotency_key") or ""),
            created_at=row.get("created_at"),
        )

    def suppression_reason(self, email_address: str) -> str | None:
        if not self.configured or not email_address:
            return None
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT reason FROM app.email_suppression WHERE email = lower(btrim(%s))",
                (email_address,),
            )
            row = cur.fetchone()
        if not row:
            return None
        return str(row.get("reason") or "") or None

    def finish(self, email_id: str, worker_id: str, provider_message_id: str) -> bool:
        if not self.configured:
            return False
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.email_outbox
                SET status = 'sent',
                    provider_message_id = %s,
                    sent_at = now(),
                    last_error = NULL,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'sending'
                  AND locked_by = %s
                """,
                (provider_message_id, email_id, worker_id),
            )
            return cur.rowcount == 1

    def cancel(self, email_id: str, worker_id: str, reason: str) -> bool:
        if not self.configured:
            return False
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.email_outbox
                SET status = 'canceled',
                    last_error = %s,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'sending'
                  AND locked_by = %s
                """,
                (safe_error_code(reason, "skipped"), email_id, worker_id),
            )
            return cur.rowcount == 1

    def fail(
        self,
        email_id: str,
        worker_id: str,
        error_code: str,
        *,
        retryable: bool = True,
    ) -> EmailFailResult | None:
        if not self.configured:
            return None
        code = safe_error_code(error_code)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.email_outbox
                SET status = CASE
                      WHEN (NOT %s) OR attempts >= max_attempts THEN 'failed'
                      ELSE 'pending'
                    END,
                    scheduled_at = CASE
                      WHEN (NOT %s) OR attempts >= max_attempts THEN scheduled_at
                      ELSE now() + make_interval(
                        secs => LEAST(
                          %s::double precision * power(2, GREATEST(attempts - 1, 0)),
                          %s::double precision
                        )
                      )
                    END,
                    last_error = %s,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'sending'
                  AND locked_by = %s
                RETURNING status, attempts, max_attempts
                """,
                (
                    retryable,
                    retryable,
                    self.retry_base_seconds,
                    self.retry_max_seconds,
                    code,
                    email_id,
                    worker_id,
                ),
            )
            row = cur.fetchone()
        if not row:
            return None
        return EmailFailResult(
            status=str(row["status"]),
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
        )

    def enqueue(
        self,
        *,
        user_id: str | None,
        to_email: str,
        template: str,
        subject: str,
        payload: dict[str, object],
        idempotency_key: str,
        scheduled_at: str | None = None,
    ) -> bool:
        """Insert one outbox row; returns False when the key already exists."""
        if not self.configured:
            return False
        payload_json = json.dumps(payload, separators=(",", ":"), default=str)
        schedule_sql = "now()" if scheduled_at is None else "%s::timestamptz"
        params: list[object] = [
            user_id,
            to_email.strip().lower(),
            template,
            subject,
            payload_json,
            idempotency_key,
        ]
        if scheduled_at is not None:
            params.append(scheduled_at)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO app.email_outbox (
                  user_id, to_email, template, subject, payload,
                  idempotency_key, status, scheduled_at
                )
                VALUES (
                  %s::uuid, %s, %s, %s, %s::jsonb,
                  %s, 'pending', {schedule_sql}
                )
                ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL
                DO NOTHING
                RETURNING id
                """,
                tuple(params),
            )
            return cur.fetchone() is not None


def _env(name: str) -> str:
    import os

    return os.getenv(name) or ""


def _safe_log_code(value: object) -> str:
    return _SAFE_CODE_RE.sub("_", str(value or ""))[:120] or "unknown"


class EmailOutboxProcessor:
    """Claims due outbox rows and sends them with retries and suppression checks."""

    def __init__(
        self,
        store: EmailOutboxStore,
        sender: EmailSender,
        *,
        metrics: Metrics,
        tracer: trace.Tracer | None = None,
        logger: logging.Logger | None = None,
        limiter: FixedWindowRateLimiter | None = None,
        max_per_tick: int = 10,
        worker_id: str | None = None,
        clock=time.time,
    ):
        self.store = store
        self.sender = sender
        self.metrics = metrics
        self.tracer = tracer or trace.get_tracer("loker_ai.email")
        self.logger = logger or logging.getLogger("loker_ai.email")
        self.limiter = limiter or FixedWindowRateLimiter(60)
        self.max_per_tick = max(int(max_per_tick), 1)
        self.worker_id = worker_id or f"email-worker:{id(self)}"
        self.clock = clock

    def close(self) -> None:
        self.sender.close()

    def _build_message(self, email: ClaimedEmail) -> EmailMessage:
        payload = email.payload
        from_address = payload.get("from")
        to_address = payload.get("to") or email.to_email
        text = payload.get("text")
        html = payload.get("html")
        headers_raw = payload.get("headers")
        headers: dict[str, str] = {}
        if isinstance(headers_raw, dict):
            for key, value in headers_raw.items():
                if isinstance(key, str) and isinstance(value, str):
                    headers[key] = value
        if not isinstance(from_address, str) or not isinstance(to_address, str):
            raise EmailSendError("invalid_payload", retryable=False)
        if not isinstance(text, str) or not isinstance(html, str):
            raise EmailSendError("invalid_payload", retryable=False)
        return EmailMessage(
            outbox_id=email.id,
            to=to_address,
            from_address=from_address,
            subject=email.subject or str(payload.get("subject") or ""),
            text=text,
            html=html,
            template=email.template or "transactional",
            idempotency_key=email.idempotency_key or f"email:{email.id}",
            headers=headers,
            attempt=email.attempts,
        )

    def _record(
        self,
        template: str,
        status: str,
        duration: float | None = None,
    ) -> None:
        self.metrics.record_email_send(
            self.sender.provider_name,
            template or "unknown",
            status,
            duration,
        )

    def _handle_failure(
        self,
        email: ClaimedEmail,
        error: EmailSendError,
        duration: float,
    ) -> None:
        template = email.template or "unknown"
        try:
            result = self.store.fail(
                email.id,
                self.worker_id,
                error.code,
                retryable=error.retryable,
            )
        except Exception as exc:  # noqa: BLE001 - lease expiry recovers the row
            self.logger.warning(
                "email fail update failed",
                extra={
                    "template": template,
                    "job_id": email.id,
                    "error_type": type(exc).__name__,
                },
            )
            self._record(template, "failed", duration)
            return
        status = result.status if result is not None else "unknown"
        outcome = "failed" if status == "failed" else "retry"
        self._record(template, outcome, duration)
        self.logger.warning(
            "email send failed",
            extra={
                "template": template,
                "job_id": email.id,
                "attempts": result.attempts if result is not None else email.attempts,
                "error_type": error.code,
                "outcome": outcome,
            },
        )

    def _process(self, email: ClaimedEmail) -> None:
        started = time.perf_counter()
        template = email.template or "unknown"
        with self.tracer.start_as_current_span(
            "email.send",
            attributes={
                "loker.email.template": template,
                "loker.email.attempt": email.attempts,
            },
        ) as span:
            try:
                suppression = self.store.suppression_reason(email.to_email)
            except Exception as exc:  # noqa: BLE001 - retry DB outage
                self._handle_failure(
                    email,
                    EmailSendError("suppression_lookup_failed", retryable=True),
                    time.perf_counter() - started,
                )
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                return
            if suppression is not None:
                # Unsubscribe blocks marketing-style mail (digests and application
                # reminders); sign-in and security notices still deliver.
                if suppression == "unsubscribe" and template in {
                    "magic_link",
                    "account_security",
                }:
                    suppression = None
            if suppression is not None:
                try:
                    self.store.cancel(email.id, self.worker_id, f"suppressed_{suppression}")
                except Exception as exc:  # noqa: BLE001 - lease expiry recovers
                    self.logger.warning(
                        "email cancel update failed",
                        extra={"template": template, "job_id": email.id, "error_type": type(exc).__name__},
                    )
                self._record(template, "suppressed")
                span.set_attribute("loker.email.status", "suppressed")
                self.logger.info(
                    "email suppressed",
                    extra={
                        "template": template,
                        "job_id": email.id,
                        "outcome": "suppressed",
                        "error_type": _safe_log_code(suppression),
                    },
                )
                return
            try:
                message = self._build_message(email)
                provider_message_id = self.sender.send(message)
            except EmailSendError as exc:
                span.set_attribute("error.type", exc.code)
                span.set_status(Status(StatusCode.ERROR))
                self._handle_failure(email, exc, time.perf_counter() - started)
                return
            except Exception as exc:  # noqa: BLE001 - isolate one message
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                self._handle_failure(
                    email,
                    EmailSendError("internal_error", retryable=True),
                    time.perf_counter() - started,
                )
                return

            duration = time.perf_counter() - started
            try:
                finished = self.store.finish(email.id, self.worker_id, provider_message_id)
            except Exception as exc:  # noqa: BLE001 - lease expiry recovers/retries
                self.logger.warning(
                    "email finish update failed",
                    extra={"template": template, "job_id": email.id, "error_type": type(exc).__name__},
                )
                self._record(template, "failed", duration)
                return
            if not finished:
                self.logger.warning(
                    "email lease lost",
                    extra={"template": template, "job_id": email.id, "outcome": "lease_lost"},
                )
                return
            self._record(template, "sent", duration)
            span.set_attribute("loker.email.status", "sent")
            self.logger.info(
                "email sent",
                extra={
                    "template": template,
                    "job_id": email.id,
                    "attempts": email.attempts,
                    "outcome": "sent",
                    "provider": self.sender.provider_name,
                },
            )

    def process_available(self) -> int:
        if not self.store.configured:
            return 0
        try:
            recovered = self.store.recover_expired()
        except Exception as exc:  # noqa: BLE001 - DB outage must not crash worker
            self.logger.warning("email recovery failed", extra={"error_type": type(exc).__name__})
            recovered = []
        for row in recovered:
            if str(row.get("status")) == "failed":
                self._record(str(row.get("template") or "unknown"), "failed")
                self.logger.warning(
                    "email lease expired",
                    extra={
                        "template": str(row.get("template") or "unknown"),
                        "job_id": str(row.get("id") or ""),
                        "outcome": "failed",
                        "error_type": "lease_expired",
                    },
                )
        processed = 0
        for _ in range(self.max_per_tick):
            if not self.limiter.has_capacity():
                self._record("rate_limit", "rate_limited")
                break
            try:
                email = self.store.claim(self.worker_id)
            except Exception as exc:  # noqa: BLE001 - DB outage must not crash worker
                self.logger.warning("email claim failed", extra={"error_type": type(exc).__name__})
                break
            if email is None:
                break
            if not self.limiter.allow():
                self._record("rate_limit", "rate_limited")
                break
            self._process(email)
            processed += 1
        return processed

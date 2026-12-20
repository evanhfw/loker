"""Postgres queue contract, probes, and job spans (no payloads/PII in logs/spans)."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .metrics import Metrics

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class QueueProbe:
    """Reads queue depth/age from the Postgres job queue for Prometheus."""

    def __init__(self, dsn: str | None = None, table: str | None = None):
        self.dsn = (dsn if dsn is not None else (os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or "")).strip()
        self.table = (table or os.getenv("QUEUE_TABLE") or "app.queue_job").strip()
        if not _IDENTIFIER_RE.match(self.table):
            raise ValueError("invalid QUEUE_TABLE identifier")

    @property
    def configured(self) -> bool:
        return bool(self.dsn)

    def poll(
        self,
        metrics: Metrics,
        *,
        tracer: trace.Tracer | None = None,
        logger: logging.Logger | None = None,
    ) -> bool:
        if not self.configured:
            return False
        active_tracer = tracer or trace.get_tracer("loker_ai.queue")
        with active_tracer.start_as_current_span(
            "queue.probe", attributes={"queue.name": self.table}
        ) as span:
            try:
                import psycopg

                with (
                    psycopg.connect(self.dsn, connect_timeout=2) as conn,
                    conn.cursor() as cur,
                ):
                    cur.execute(
                        f"""
                        SELECT
                          COALESCE(SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END), 0),
                          COALESCE(SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END), 0),
                          COALESCE(SUM(CASE WHEN status = 'dead' THEN 1 ELSE 0 END), 0),
                          COALESCE(
                            MAX(EXTRACT(EPOCH FROM (NOW() - created_at)))
                              FILTER (WHERE status = 'queued'),
                            0
                          )
                        FROM {self.table}
                        """
                    )
                    row = cur.fetchone()
                pending = int(row[0] or 0) if row else 0
                processing = int(row[1] or 0) if row else 0
                dead = int(row[2] or 0) if row else 0
                oldest_age = float(row[3] or 0) if row else 0.0
                metrics.set_queue_depth(self.table, "pending", pending)
                metrics.set_queue_depth(self.table, "processing", processing)
                metrics.set_queue_depth(self.table, "dead", dead)
                metrics.set_queue_oldest_age(self.table, oldest_age)
                span.set_attribute("loker.queue.pending", pending)
                span.set_attribute("loker.queue.processing", processing)
                span.set_attribute("loker.queue.dead", dead)
                span.set_attribute("loker.queue.oldest_age_seconds", oldest_age)
                return True
            except Exception as exc:  # noqa: BLE001 - metric probe must not crash worker
                span.set_attribute("error.type", type(exc).__name__)
                span.set_status(Status(StatusCode.ERROR))
                if logger is not None:
                    logger.warning("queue probe failed", extra={"error_type": type(exc).__name__})
                return False


@contextmanager
def job_span(
    job_id: str,
    kind: str,
    *,
    queue: str = "default",
    tracer: trace.Tracer | None = None,
) -> Iterator[trace.Span]:
    """Wrap one queue job in a span using safe identifiers only."""
    active_tracer = tracer or trace.get_tracer("loker_ai.worker")
    started = time.perf_counter()
    with active_tracer.start_as_current_span(
        "job.process",
        attributes={
            "messaging.system": "postgres",
            "messaging.operation.name": "process",
            "messaging.destination.name": queue,
            "loker.job.kind": kind,
            "loker.job.id": job_id,
        },
    ) as span:
        try:
            yield span
        except Exception as exc:
            span.set_attribute("error.type", type(exc).__name__)
            span.set_status(Status(StatusCode.ERROR))
            raise
        finally:
            span.set_attribute("loker.job.duration_seconds", time.perf_counter() - started)


def record_job_result(metrics: Metrics, kind: str, status: str, duration_seconds: float) -> None:
    metrics.record_worker_job(kind, status, duration_seconds)


@dataclass(frozen=True)
class ClaimedJob:
    id: str
    kind: str
    payload: dict[str, object]
    attempts: int
    max_attempts: int
    user_id: str | None = None
    created_at: datetime | None = None
    queue_wait_seconds: float = 0.0


@dataclass(frozen=True)
class JobFailResult:
    status: str
    attempts: int
    max_attempts: int


def retry_backoff_seconds(attempt: int, base_seconds: float, max_seconds: float) -> float:
    """Deterministic exponential backoff for a failed attempt count."""
    base = max(float(base_seconds), 0.0)
    cap = max(float(max_seconds), 0.0)
    if base == 0.0:
        return 0.0
    exponent = max(int(attempt) - 1, 0)
    if exponent > 30:
        delay = cap
    else:
        delay = base * (2**exponent)
    return min(delay, cap) if cap > 0 else delay


class QueueStore:
    """Postgres queue consumer using FOR UPDATE SKIP LOCKED and leased claims.

    Status lifecycle: queued -> running -> done, or failed retry (queued with
    backoff) until max_attempts then dead. Expired running leases are recovered
    on worker restart/poll so crashes do not strand jobs.
    """

    def __init__(
        self,
        dsn: str | None = None,
        table: str | None = None,
        *,
        lease_seconds: float = 300.0,
        retry_base_seconds: float = 30.0,
        retry_max_seconds: float = 3600.0,
    ):
        self.dsn = (
            dsn
            if dsn is not None
            else (os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or "")
        ).strip()
        self.table = (table or os.getenv("QUEUE_TABLE") or "app.queue_job").strip()
        if not _IDENTIFIER_RE.match(self.table):
            raise ValueError("invalid QUEUE_TABLE identifier")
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
        """Requeue or dead-letter running jobs whose worker lease expired."""
        if not self.configured:
            return []
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                WITH expired AS (
                  SELECT id, attempts, max_attempts
                  FROM {self.table}
                  WHERE status = 'running'
                    AND lease_expires_at IS NOT NULL
                    AND lease_expires_at < now()
                  FOR UPDATE SKIP LOCKED
                )
                UPDATE {self.table} q
                SET status = CASE
                      WHEN expired.attempts >= expired.max_attempts THEN 'dead'
                      ELSE 'queued'
                    END,
                    available_at = now(),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    finished_at = CASE
                      WHEN expired.attempts >= expired.max_attempts THEN now()
                      ELSE NULL
                    END,
                    last_error = COALESCE(q.last_error, 'lease_expired'),
                    updated_at = now()
                FROM expired
                WHERE q.id = expired.id
                RETURNING q.id::text AS id,
                          q.kind,
                          q.payload,
                          q.attempts,
                          q.max_attempts,
                          q.user_id::text AS user_id,
                          q.created_at,
                          q.status
                """
            )
            return [dict(row) for row in cur.fetchall()]

    def claim(self, worker_id: str) -> ClaimedJob | None:
        """Atomically claim the next due queued job via FOR UPDATE SKIP LOCKED."""
        if not self.configured:
            return None
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                WITH next_job AS (
                  SELECT id
                  FROM {self.table}
                  WHERE status = 'queued'
                    AND available_at <= now()
                  ORDER BY priority DESC, available_at ASC, created_at ASC
                  FOR UPDATE SKIP LOCKED
                  LIMIT 1
                )
                UPDATE {self.table} q
                SET status = 'running',
                    attempts = q.attempts + 1,
                    locked_by = %s,
                    locked_at = now(),
                    lease_expires_at = now() + make_interval(secs => %s::double precision),
                    last_error = NULL,
                    updated_at = now()
                FROM next_job n
                WHERE q.id = n.id
                RETURNING q.id::text AS id,
                          q.kind,
                          q.payload,
                          q.attempts,
                          q.max_attempts,
                          q.user_id::text AS user_id,
                          q.created_at,
                          EXTRACT(EPOCH FROM (now() - q.created_at))::float8
                            AS queue_wait_seconds
                """,
                (worker_id, self.lease_seconds),
            )
            row = cur.fetchone()
        if row is None:
            return None
        payload = row.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        return ClaimedJob(
            id=str(row["id"]),
            kind=str(row["kind"]),
            payload=payload,
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            user_id=str(row["user_id"]) if row.get("user_id") is not None else None,
            created_at=row.get("created_at"),
            queue_wait_seconds=float(row.get("queue_wait_seconds") or 0.0),
        )

    def finish(self, job_id: str, worker_id: str, result: dict[str, object]) -> bool:
        """Mark a job done only if this worker still owns the running lease."""
        if not self.configured:
            return False
        result_json = json.dumps(result, separators=(",", ":"), default=str)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE {self.table}
                SET status = 'done',
                    result = %s::jsonb,
                    last_error = NULL,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND locked_by = %s
                """,
                (result_json, job_id, worker_id),
            )
            return cur.rowcount == 1

    def fail(
        self,
        job_id: str,
        worker_id: str,
        error_code: str,
        *,
        retryable: bool = True,
    ) -> JobFailResult | None:
        """Retry with exponential backoff or dead-letter when attempts exhausted."""
        if not self.configured:
            return None
        safe_code = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(error_code or "job_failed"))[:120]
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE {self.table}
                SET status = CASE
                      WHEN (NOT %s) OR attempts >= max_attempts THEN 'dead'
                      ELSE 'queued'
                    END,
                    available_at = CASE
                      WHEN (NOT %s) OR attempts >= max_attempts THEN available_at
                      ELSE now() + make_interval(
                        secs => LEAST(
                          %s::double precision * power(2, GREATEST(attempts - 1, 0)),
                          %s::double precision
                        )
                      )
                    END,
                    last_error = %s,
                    finished_at = CASE
                      WHEN (NOT %s) OR attempts >= max_attempts THEN now()
                      ELSE NULL
                    END,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND locked_by = %s
                RETURNING status, attempts, max_attempts
                """,
                (
                    retryable,
                    retryable,
                    self.retry_base_seconds,
                    self.retry_max_seconds,
                    safe_code,
                    retryable,
                    job_id,
                    worker_id,
                ),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return JobFailResult(
            status=str(row["status"]),
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
        )

    def enqueue(
        self,
        kind: str,
        payload: dict[str, object],
        *,
        user_id: str | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int = 3,
    ) -> str | None:
        """Insert a queued job; partially deduped by unique dedupe_key."""
        if not self.configured:
            return None
        payload_json = json.dumps(payload, separators=(",", ":"), default=str)
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO {self.table}
                  (user_id, kind, dedupe_key, payload, status, priority, max_attempts)
                VALUES (%s, %s, %s, %s::jsonb, 'queued', %s, %s)
                ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING
                RETURNING id::text AS id
                """,
                (user_id, kind, dedupe_key, payload_json, priority, max_attempts),
            )
            row = cur.fetchone()
        return str(row["id"]) if row else None

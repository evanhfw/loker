"""Postgres queue probes and job spans (no job payloads or PII)."""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from .metrics import Metrics

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


class QueueProbe:
    """Reads queue depth/age from the Postgres job queue for Prometheus."""

    def __init__(self, dsn: str | None = None, table: str | None = None):
        self.dsn = (dsn if dsn is not None else (os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or "")).strip()
        self.table = (table or os.getenv("QUEUE_TABLE") or "job_queue").strip()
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
                          COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0),
                          COALESCE(SUM(CASE WHEN status = 'processing' THEN 1 ELSE 0 END), 0),
                          COALESCE(
                            MAX(EXTRACT(EPOCH FROM (NOW() - created_at)))
                              FILTER (WHERE status = 'pending'),
                            0
                          )
                        FROM {self.table}
                        """
                    )
                    row = cur.fetchone()
                pending = int(row[0] or 0) if row else 0
                processing = int(row[1] or 0) if row else 0
                oldest_age = float(row[2] or 0) if row else 0.0
                metrics.set_queue_depth(self.table, "pending", pending)
                metrics.set_queue_depth(self.table, "processing", processing)
                metrics.set_queue_oldest_age(self.table, oldest_age)
                span.set_attribute("loker.queue.pending", pending)
                span.set_attribute("loker.queue.processing", processing)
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


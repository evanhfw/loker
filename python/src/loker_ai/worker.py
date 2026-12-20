"""Loker AI background worker: heartbeat, queue metrics, CV parse jobs, OTel spans."""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import threading
import time
import uuid
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import (
    llm_spend_cap_usd,
    worker_lease_seconds,
    worker_max_jobs_per_tick,
    worker_retry_base_seconds,
    worker_retry_max_seconds,
)
from .cv_alerts import DeadLetterAlerter
from .cv_processor import CVJobError, CVParseProcessor, CVProcessorConfig, CV_PARSE_JOB_KINDS
from .cv_repository import CVRepository
from .cv_storage import ObjectStorage, open_object_storage
from .config import load_email_config
from .daily_picks import DailyPicksService, create_daily_picks_service
from .email_outbox import EmailOutboxProcessor, EmailOutboxStore
from .email_provider import FixedWindowRateLimiter, build_sender
from .metrics import Metrics
from .queue import ClaimedJob, JobFailResult, QueueProbe, QueueStore, job_span
from .resume_llm import build_llm_provider
from .resume_repository import (
    RESUME_TAILOR_JOB_KINDS,
    PostgresUsageRepository,
    ResumeRepository,
    ResumeTailorProcessor,
)
from .resume_workflow import ResumeTailorWorkflow
from .telemetry import TelemetryState, setup_telemetry

logger = logging.getLogger("loker_ai.worker")


class WorkerMetricsServer:
    """Exposes worker /metrics and /healthz on its own port."""

    def __init__(self, metrics: Metrics, service: str, host: str = "0.0.0.0", port: int = 9100):
        self.metrics = metrics
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/metrics":
                    body = outer.metrics.render()
                    self.send_response(200)
                    self.send_header("Content-Type", outer.metrics.content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/healthz":
                    body = json.dumps({"status": "ok", "service": service}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        self._server = ThreadingHTTPServer((host, port), Handler)
        self._server.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> WorkerMetricsServer:
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="loker-worker-metrics",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2)


class Worker:
    def __init__(
        self,
        state: TelemetryState,
        metrics: Metrics,
        queue_probe: QueueProbe | None = None,
        *,
        interval_seconds: float = 30.0,
        log: logging.Logger | None = None,
        queue_store: QueueStore | None = None,
        job_processor: CVParseProcessor | None = None,
        resume_processor: object | None = None,
        alerter: Callable[..., None] | None = None,
        max_jobs_per_tick: int = 10,
        worker_id: str | None = None,
        email_processor: EmailOutboxProcessor | None = None,
        daily_picks_service: DailyPicksService | None = None,
    ):
        self.state = state
        self.metrics = metrics
        self.queue_probe = queue_probe if queue_probe and queue_probe.configured else None
        self.interval = max(interval_seconds, 0.1)
        self.logger = log or logger
        self.queue_store = queue_store if queue_store and queue_store.configured else None
        self.job_processor = job_processor
        self.resume_processor = resume_processor
        self.alerter = alerter
        self.max_jobs_per_tick = max(int(max_jobs_per_tick), 1)
        self.worker_id = worker_id or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        )
        self.email_processor = email_processor
        self.daily_picks_service = daily_picks_service
        self.last_processed = 0
        self.last_emails_processed = 0
        self.last_daily_picks_status = "disabled"

    def _alert_dead(self, *, job_id: str, job_kind: str, attempts: int, error_code: str) -> None:
        self.metrics.record_dead_letter(job_kind)
        self.logger.error(
            "job dead-lettered",
            extra={
                "job_kind": job_kind or "unknown",
                "job_id": job_id,
                "attempts": attempts,
                "error_type": error_code,
            },
        )
        if self.alerter is not None:
            try:
                self.alerter(
                    job_id=job_id,
                    job_kind=job_kind,
                    attempts=attempts,
                    error_code=error_code,
                )
            except Exception as exc:  # noqa: BLE001 - alert failure must not crash worker
                self.logger.warning(
                    "dead-letter alert failed",
                    extra={
                        "job_kind": job_kind or "unknown",
                        "job_id": job_id,
                        "error_type": type(exc).__name__,
                    },
                )

    def _recover_expired(self) -> None:
        if self.queue_store is None:
            return
        try:
            rows = self.queue_store.recover_expired()
        except Exception as exc:  # noqa: BLE001 - queue probe/recovery must not crash worker
            self.logger.warning(
                "queue recovery failed", extra={"error_type": type(exc).__name__}
            )
            return
        for row in rows:
            if str(row.get("status")) != "dead":
                continue
            job_id = str(row.get("id") or "")
            kind = str(row.get("kind") or "unknown")
            attempts = int(row.get("attempts") or 0)
            payload = row.get("payload")
            if not isinstance(payload, dict):
                payload = {}
            max_attempts = int(row.get("max_attempts") or attempts)
            dead_job = ClaimedJob(
                id=job_id,
                kind=kind,
                payload=payload,
                attempts=attempts,
                max_attempts=max_attempts,
            )
            terminal_processor = None
            if kind in RESUME_TAILOR_JOB_KINDS:
                terminal_processor = self.resume_processor
            else:
                terminal_processor = self.job_processor
            if terminal_processor is not None:
                try:
                    terminal_processor.on_terminal_failure(dead_job, "lease_expired")
                except Exception:  # noqa: BLE001
                    pass
            self._alert_dead(
                job_id=job_id,
                job_kind=kind,
                attempts=attempts,
                error_code="lease_expired",
            )

    def _record_outcome(self, kind: str, outcome: str, duration: float) -> None:
        self.metrics.record_worker_job(kind, outcome, duration)
        if kind in CV_PARSE_JOB_KINDS:
            if outcome in {"success", "duplicate"}:
                self.metrics.record_cv_parse(outcome, duration)
            else:
                self.metrics.record_cv_parse("failure", duration)

    def _processors_for(self, job: ClaimedJob) -> object | None:
        if job.kind in CV_PARSE_JOB_KINDS and self.job_processor is not None:
            return self.job_processor
        if job.kind in RESUME_TAILOR_JOB_KINDS and self.resume_processor is not None:
            return self.resume_processor
        return None

    def _handle_failure(
        self,
        job: ClaimedJob,
        error: CVJobError,
        duration: float,
        processor: object | None = None,
    ) -> None:
        store = self.queue_store
        if store is None:
            return
        try:
            fail_result: JobFailResult | None = store.fail(
                job.id,
                self.worker_id,
                error.code,
                retryable=error.retryable,
            )
        except Exception as exc:  # noqa: BLE001 - lease expiry will recover the job
            self.logger.warning(
                "queue fail update failed",
                extra={
                    "job_kind": job.kind,
                    "job_id": job.id,
                    "error_type": type(exc).__name__,
                },
            )
            return
        status = fail_result.status if fail_result is not None else "unknown"
        attempts = fail_result.attempts if fail_result is not None else job.attempts
        outcome = "dead" if status == "dead" else "retry"
        self._record_outcome(job.kind, outcome, duration)
        self.logger.warning(
            "job failed",
            extra={
                "job_kind": job.kind,
                "job_id": job.id,
                "attempts": attempts,
                "error_type": error.code,
                "outcome": outcome,
            },
        )
        if status == "dead":
            terminal_processor = processor or self.job_processor
            if terminal_processor is not None:
                try:
                    terminal_processor.on_terminal_failure(job, error.code)
                except Exception:  # noqa: BLE001
                    pass
            self._alert_dead(
                job_id=job.id,
                job_kind=job.kind,
                attempts=attempts,
                error_code=error.code,
            )

    def _process_job(self, job: ClaimedJob) -> None:
        started = time.perf_counter()
        self.metrics.observe_queue_wait(job.kind, job.queue_wait_seconds)
        try:
            with job_span(job.id, job.kind, tracer=self.state.tracer) as span:
                span.set_attribute("loker.job.attempts", job.attempts)
                processor = self._processors_for(job)
                if processor is None:
                    raise CVJobError("unsupported_job_kind", retryable=False)
                try:
                    result = processor.process(job)
                except CVJobError as exc:
                    span.set_attribute("loker.job.error_code", exc.code)
                    raise
                duplicate = bool(result.get("duplicate"))
                span.set_attribute("loker.job.status", "duplicate" if duplicate else "success")
                span.set_attribute("loker.job.duplicate", duplicate)
                span.set_attribute(
                    "loker.cv.proposals_created",
                    int(result.get("proposals_created") or 0),
                )
        except CVJobError as exc:
            self._handle_failure(
                job,
                exc,
                time.perf_counter() - started,
                processor=self._processors_for(job),
            )
            return
        except Exception as exc:  # noqa: BLE001 - isolate one bad job
            self._handle_failure(
                job,
                CVJobError("internal_error", retryable=True),
                time.perf_counter() - started,
                processor=self._processors_for(job),
            )
            self.logger.warning(
                "job internal error",
                extra={
                    "job_kind": job.kind,
                    "job_id": job.id,
                    "error_type": type(exc).__name__,
                },
            )
            return

        duration = time.perf_counter() - started
        store = self.queue_store
        if store is None:
            return
        try:
            finished = store.finish(job.id, self.worker_id, result)
        except Exception as exc:  # noqa: BLE001 - lease expiry will recover/retry
            self.logger.warning(
                "queue finish update failed",
                extra={
                    "job_kind": job.kind,
                    "job_id": job.id,
                    "error_type": type(exc).__name__,
                },
            )
            return
        outcome = "duplicate" if duplicate else "success"
        if not finished:
            self.logger.warning(
                "job lease lost",
                extra={"job_kind": job.kind, "job_id": job.id, "outcome": outcome},
            )
            return
        self._record_outcome(job.kind, outcome, duration)
        self.logger.info(
            "job processed",
            extra={
                "job_kind": job.kind,
                "job_id": job.id,
                "proposal_count": int(result.get("proposals_created") or 0),
                "outcome": outcome,
            },
        )

    def _drain_queue(self) -> None:
        if self.queue_store is None or (
            self.job_processor is None and self.resume_processor is None
        ):
            return
        self._recover_expired()
        processed = 0
        for _ in range(self.max_jobs_per_tick):
            try:
                job = self.queue_store.claim(self.worker_id)
            except Exception as exc:  # noqa: BLE001 - DB outage should not crash worker
                self.logger.warning(
                    "queue claim failed", extra={"error_type": type(exc).__name__}
                )
                break
            if job is None:
                break
            self._process_job(job)
            processed += 1
        self.last_processed = processed

    def _drain_email(self) -> None:
        self.last_emails_processed = 0
        if self.email_processor is None:
            return
        try:
            self.last_emails_processed = self.email_processor.process_available()
        except Exception as exc:  # noqa: BLE001 - email outage must not crash worker
            self.logger.warning(
                "email outbox drain failed", extra={"error_type": type(exc).__name__}
            )

    def _run_daily_picks(self) -> None:
        self.last_daily_picks_status = "disabled"
        if self.daily_picks_service is None:
            return
        try:
            result = self.daily_picks_service.run_due()
        except Exception as exc:  # noqa: BLE001 - Daily Picks outage must not crash worker
            self.last_daily_picks_status = "failed"
            self.metrics.record_daily_picks_run("failed")
            self.logger.warning(
                "daily picks run failed", extra={"error_type": type(exc).__name__}
            )
            return
        status = str(result.get("status") or "unknown")
        self.last_daily_picks_status = status
        if status in {"ok", "failed"}:
            self.metrics.record_daily_picks_run(status)

    def tick(self) -> None:
        self.metrics.set_worker_heartbeat(time.time())
        with self.state.tracer.start_as_current_span("worker.poll") as span:
            span.set_attribute("loker.worker.interval_seconds", self.interval)
            probe_ok = False
            if self.queue_probe is not None:
                probe_ok = self.queue_probe.poll(
                    self.metrics,
                    tracer=self.state.tracer,
                    logger=self.logger,
                )
            span.set_attribute("loker.queue.probe_ok", probe_ok)
            self._drain_queue()
            self._run_daily_picks()
            self._drain_email()
            span.set_attribute("loker.worker.jobs_processed", self.last_processed)
            span.set_attribute("loker.worker.emails_processed", self.last_emails_processed)
            span.set_attribute("loker.worker.daily_picks_status", self.last_daily_picks_status)
            self.logger.info("worker heartbeat", extra={"worker_status": "alive"})

    def run(self, stop_event: threading.Event) -> None:
        while not stop_event.is_set():
            self.tick()
            delay = min(self.interval, 1.0) if self.last_processed else self.interval
            stop_event.wait(delay)


def main() -> None:
    state = setup_telemetry("loker-worker")
    metrics = Metrics(state.config.service, state.config.env, state.config.version)
    metrics.set_llm_spend_cap(llm_spend_cap_usd())

    host = os.getenv("WORKER_METRICS_HOST", "0.0.0.0")
    port = int(os.getenv("WORKER_METRICS_PORT", "9100"))
    server = WorkerMetricsServer(metrics, state.config.service, host, port).start()
    try:
        interval = float(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "30"))
    except ValueError:
        interval = 30.0

    queue_dsn = (
        os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
    ).strip()
    queue_store: QueueStore | None = None
    processor: CVParseProcessor | None = None
    resume_processor: ResumeTailorProcessor | None = None
    storage: ObjectStorage | None = None
    alerter: DeadLetterAlerter | None = None
    email_processor: EmailOutboxProcessor | None = None
    daily_picks_service: DailyPicksService | None = None
    if queue_dsn:
        try:
            queue_store = QueueStore(
                queue_dsn,
                lease_seconds=worker_lease_seconds(),
                retry_base_seconds=worker_retry_base_seconds(),
                retry_max_seconds=worker_retry_max_seconds(),
            )
            storage = open_object_storage(os.environ, metrics=metrics)
            processor = CVParseProcessor(
                CVRepository(queue_dsn),
                storage,
                tracer=state.tracer,
                config=CVProcessorConfig.from_env(),
            )
            resume_workflow = ResumeTailorWorkflow(
                build_llm_provider(),
                usage_sink=PostgresUsageRepository(queue_dsn),
                tracer=state.tracer,
            )
            resume_processor = ResumeTailorProcessor(
                ResumeRepository(queue_dsn),
                resume_workflow,
                tracer=state.tracer,
            )
            alerter = DeadLetterAlerter(
                logger,
                service=state.config.service,
                env=state.config.env,
                webhook_url=os.getenv("WORKER_ALERT_WEBHOOK_URL"),
            )
            email_config = load_email_config()
            email_sender = build_sender(email_config, logger=logger)
            email_store = EmailOutboxStore(
                queue_dsn,
                lease_seconds=worker_lease_seconds(),
                retry_base_seconds=email_config.retry_base_seconds,
                retry_max_seconds=email_config.retry_max_seconds,
            )
            email_processor = EmailOutboxProcessor(
                email_store,
                email_sender,
                metrics=metrics,
                tracer=state.tracer,
                logger=logger,
                limiter=FixedWindowRateLimiter(email_config.rate_limit_per_minute),
                max_per_tick=email_config.max_per_tick,
                worker_id=f"{socket.gethostname()}:{os.getpid()}",
            )
            go_api_url = (os.getenv("GO_API_URL") or "").strip()
            if go_api_url:
                daily_picks_service = create_daily_picks_service(
                    queue_dsn,
                    go_api_url=go_api_url,
                    outbox=email_store,
                    email_config=email_config,
                    tracer=state.tracer,
                    log=logger,
                )
            else:
                logger.info("daily picks disabled; GO_API_URL not set")
        except Exception as exc:  # noqa: BLE001 - malformed config should be visible
            logger.error("cv worker configuration invalid", extra={"error_type": type(exc).__name__})
            server.stop()
            state.shutdown()
            raise SystemExit(1) from exc

    worker = Worker(
        state,
        metrics,
        QueueProbe(),
        interval_seconds=interval,
        log=logger,
        queue_store=queue_store,
        job_processor=processor,
        resume_processor=resume_processor,
        alerter=alerter,
        max_jobs_per_tick=worker_max_jobs_per_tick(),
        worker_id=f"{socket.gethostname()}:{os.getpid()}",
        email_processor=email_processor,
        daily_picks_service=daily_picks_service,
    )
    stop = threading.Event()

    def handle_signal(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    logger.info(
        "loker-ai worker started",
        extra={"worker_status": "started" if queue_dsn else "heartbeat_only"},
    )
    try:
        worker.run(stop)
    finally:
        if alerter is not None:
            alerter.close()
        if email_processor is not None:
            email_processor.close()
        if daily_picks_service is not None:
            daily_picks_service.close()
        if storage is not None:
            storage.close()
        server.stop()
        state.shutdown()
        logger.info("loker-ai worker stopped", extra={"worker_status": "stopped"})


if __name__ == "__main__":
    main()

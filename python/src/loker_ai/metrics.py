"""Prometheus metrics shared by the Loker AI API and worker."""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
LLM_BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
JOB_BUCKETS = (0.1, 0.5, 1, 5, 15, 30, 60, 300)


class Metrics:
    """Process-local metrics with service/env labels on every series."""

    def __init__(self, service: str, env: str, version: str = "dev", registry: CollectorRegistry | None = None):
        self.service = service
        self.env = env
        self.version = version
        self.registry = registry or CollectorRegistry()

        self.http_requests = Counter(
            "loker_http_requests_total",
            "Total HTTP requests handled by Loker services.",
            ["service", "env", "method", "route", "status"],
            registry=self.registry,
        )
        self.http_duration = Histogram(
            "loker_http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ["service", "env", "method", "route"],
            buckets=HTTP_BUCKETS,
            registry=self.registry,
        )
        self.queue_depth = Gauge(
            "loker_queue_depth",
            "Current queue jobs by state.",
            ["service", "env", "queue", "state"],
            registry=self.registry,
        )
        self.queue_oldest_age = Gauge(
            "loker_queue_oldest_age_seconds",
            "Age in seconds of the oldest pending queue job.",
            ["service", "env", "queue"],
            registry=self.registry,
        )
        self.worker_heartbeat = Gauge(
            "loker_worker_heartbeat_timestamp_seconds",
            "Unix timestamp of the most recent worker heartbeat.",
            ["service", "env"],
            registry=self.registry,
        )
        self.worker_jobs = Counter(
            "loker_worker_jobs_total",
            "Total worker jobs processed by kind and status.",
            ["service", "env", "job_kind", "status"],
            registry=self.registry,
        )
        self.worker_job_duration = Histogram(
            "loker_worker_job_duration_seconds",
            "Worker job processing duration in seconds.",
            ["service", "env", "job_kind"],
            buckets=JOB_BUCKETS,
            registry=self.registry,
        )
        self.worker_dead_letters = Counter(
            "loker_worker_dead_letters_total",
            "Total dead-lettered worker jobs by kind.",
            ["service", "env", "job_kind"],
            registry=self.registry,
        )
        self.worker_queue_wait = Histogram(
            "loker_worker_queue_wait_seconds",
            "Time from queue creation to job claim in seconds.",
            ["service", "env", "job_kind"],
            buckets=JOB_BUCKETS,
            registry=self.registry,
        )
        self.cv_parse = Counter(
            "loker_cv_parse_total",
            "Total CV parse outcomes by status.",
            ["service", "env", "status"],
            registry=self.registry,
        )
        self.cv_parse_duration = Histogram(
            "loker_cv_parse_duration_seconds",
            "CV parse job duration in seconds.",
            ["service", "env"],
            buckets=JOB_BUCKETS,
            registry=self.registry,
        )
        self.storage_errors = Counter(
            "loker_storage_errors_total",
            "Object storage operation errors by operation and safe error code.",
            ["service", "env", "operation", "code"],
            registry=self.registry,
        )
        self.llm_calls = Counter(
            "loker_llm_calls_total",
            "Total LLM calls by model and status.",
            ["service", "env", "model", "status"],
            registry=self.registry,
        )
        self.llm_tokens = Counter(
            "loker_llm_tokens_total",
            "Total LLM tokens by model and type.",
            ["service", "env", "model", "token_type"],
            registry=self.registry,
        )
        self.llm_call_duration = Histogram(
            "loker_llm_call_duration_seconds",
            "LLM call latency in seconds.",
            ["service", "env", "model"],
            buckets=LLM_BUCKETS,
            registry=self.registry,
        )
        self.llm_cost = Counter(
            "loker_llm_cost_usd_total",
            "Cumulative LLM cost in USD by model.",
            ["service", "env", "model"],
            registry=self.registry,
        )
        self.llm_spend_cap = Gauge(
            "loker_llm_spend_cap_usd",
            "Configured LLM spend cap in USD (0 means unconfigured).",
            ["service", "env"],
            registry=self.registry,
        )
        self.abuse_events = Counter(
            "loker_abuse_events_total",
            "Abuse guardrail triggers by safe guardrail and outcome labels.",
            ["service", "env", "guardrail", "outcome"],
            registry=self.registry,
        )
        self.llm_spend_cap.labels(service=self.service, env=self.env).set(0)
        self.guardrails = Counter(
            "loker_ai_guardrails_total",
            "Bank Profile AI guardrail events by check and outcome.",
            ["service", "env", "guardrail", "outcome"],
            registry=self.registry,
        )
        self.chat_turns = Counter(
            "loker_bank_profile_chat_turns_total",
            "Bank Profile chat turn outcomes.",
            ["service", "env", "status"],
            registry=self.registry,
        )
        self.email_sends = Counter(
            "loker_email_sends_total",
            "Total transactional email delivery outcomes.",
            ["service", "env", "provider", "template", "status"],
            registry=self.registry,
        )
        self.email_send_duration = Histogram(
            "loker_email_send_duration_seconds",
            "Transactional email provider send duration in seconds.",
            ["service", "env", "provider", "template"],
            buckets=JOB_BUCKETS,
            registry=self.registry,
        )
        self.daily_picks_runs = Counter(
            "loker_daily_picks_runs_total",
            "Total Daily Picks generation runs by status.",
            ["service", "env", "status"],
            registry=self.registry,
        )

    def observe_http(self, method: str, route: str, status: int, duration_seconds: float) -> None:
        labels = {"service": self.service, "env": self.env, "method": method, "route": route or "unmatched"}
        self.http_requests.labels(**labels, status=str(status)).inc()
        self.http_duration.labels(**labels).observe(duration_seconds)

    def set_queue_depth(self, queue: str, state: str, count: float) -> None:
        self.queue_depth.labels(service=self.service, env=self.env, queue=queue, state=state).set(count)

    def set_queue_oldest_age(self, queue: str, seconds: float) -> None:
        self.queue_oldest_age.labels(service=self.service, env=self.env, queue=queue).set(seconds)

    def set_worker_heartbeat(self, timestamp: float) -> None:
        self.worker_heartbeat.labels(service=self.service, env=self.env).set(timestamp)

    def record_worker_job(self, job_kind: str, status: str, duration_seconds: float) -> None:
        labels = {"service": self.service, "env": self.env, "job_kind": job_kind or "unknown"}
        self.worker_jobs.labels(**labels, status=status).inc()
        self.worker_job_duration.labels(**labels).observe(duration_seconds)

    def record_email_send(
        self,
        provider: str,
        template: str,
        status: str,
        duration_seconds: float | None = None,
    ) -> None:
        labels = {
            "service": self.service,
            "env": self.env,
            "provider": provider or "unknown",
            "template": template or "unknown",
        }
        self.email_sends.labels(**labels, status=status or "unknown").inc()
        if duration_seconds is not None:
            self.email_send_duration.labels(**labels).observe(max(duration_seconds, 0.0))

    def record_cv_parse(self, status: str, duration_seconds: float) -> None:
        labels = {"service": self.service, "env": self.env}
        self.cv_parse.labels(**labels, status=status).inc()
        self.cv_parse_duration.labels(**labels).observe(max(duration_seconds, 0.0))

    def record_storage_error(self, operation: str, code: str) -> None:
        self.storage_errors.labels(
            service=self.service,
            env=self.env,
            operation=operation or "unknown",
            code=code or "storage_error",
        ).inc()

    def record_daily_picks_run(self, status: str) -> None:
        self.daily_picks_runs.labels(
            service=self.service, env=self.env, status=status or "unknown"
        ).inc()

    def record_dead_letter(self, job_kind: str) -> None:
        self.worker_dead_letters.labels(
            service=self.service,
            env=self.env,
            job_kind=job_kind or "unknown",
        ).inc()

    def observe_queue_wait(self, job_kind: str, seconds: float) -> None:
        self.worker_queue_wait.labels(
            service=self.service,
            env=self.env,
            job_kind=job_kind or "unknown",
        ).observe(max(seconds, 0.0))

    def set_llm_spend_cap(self, cap_usd: float) -> None:
        self.llm_spend_cap.labels(service=self.service, env=self.env).set(max(cap_usd, 0.0))

    def record_abuse(self, guardrail: str, outcome: str) -> None:
        self.abuse_events.labels(
            service=self.service,
            env=self.env,
            guardrail=guardrail or "unknown",
            outcome=outcome or "blocked",
        ).inc()

    def record_guardrail(self, guardrail: str, outcome: str) -> None:
        self.guardrails.labels(
            service=self.service,
            env=self.env,
            guardrail=guardrail or "unknown",
            outcome=outcome or "blocked",
        ).inc()

    def record_bank_profile_chat(self, status: str) -> None:
        self.chat_turns.labels(
            service=self.service, env=self.env, status=status or "unknown"
        ).inc()

    def record_llm_call(
        self,
        model: str,
        *,
        status: str = "ok",
        duration_seconds: float = 0.0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        model_label = model or "unknown"
        base = {"service": self.service, "env": self.env, "model": model_label}
        self.llm_calls.labels(**base, status=status).inc()
        self.llm_call_duration.labels(**base).observe(max(duration_seconds, 0.0))
        self.llm_tokens.labels(**base, token_type="input").inc(max(input_tokens, 0))
        self.llm_tokens.labels(**base, token_type="output").inc(max(output_tokens, 0))
        self.llm_cost.labels(**base).inc(max(cost_usd, 0.0))

    @property
    def content_type(self) -> str:
        return CONTENT_TYPE_LATEST

    def render(self) -> bytes:
        return generate_latest(self.registry)

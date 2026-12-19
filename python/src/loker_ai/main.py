"""Loker AI service (API + worker) foundation."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response

from .config import llm_spend_cap_usd
from .guardrails import GuardConfig, LLMGuard
from .metrics import Metrics
from .middleware import RequestMetricsMiddleware
from .telemetry import TelemetryState, sanitize_server_span, setup_telemetry

logger = logging.getLogger("loker_ai.http")


def instrument_app(app: FastAPI, state: TelemetryState) -> None:
    """Attach OpenTelemetry instrumentation only when tracing is enabled."""
    if not state.enabled or state.provider is None:
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor

        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=state.provider,
            excluded_urls="/metrics",
            server_request_hook=sanitize_server_span,
        )
        if not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry:
            HTTPXClientInstrumentor().instrument(tracer_provider=state.provider)
        if not PsycopgInstrumentor().is_instrumented_by_opentelemetry:
            PsycopgInstrumentor().instrument(tracer_provider=state.provider)
    except ImportError:  # pragma: no cover - dependencies are declared
        logger.warning("opentelemetry instrumentation unavailable")


def create_app(
    telemetry_state: TelemetryState | None = None,
    metrics: Metrics | None = None,
) -> FastAPI:
    state = telemetry_state or setup_telemetry("loker-ai")
    app_metrics = metrics or Metrics(state.config.service, state.config.env, state.config.version)
    app_metrics.set_llm_spend_cap(llm_spend_cap_usd())

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        state.shutdown()

    app = FastAPI(title="Loker AI", version=state.config.version, lifespan=lifespan)
    app.state.telemetry = state
    app.state.metrics = app_metrics
    app.state.llm_guard = LLMGuard(
        GuardConfig.from_env(),
        metrics=app_metrics,
        logger=logger,
    )

    # Added before OTel instrumentation so the tracing middleware wraps requests
    # and active-span trace IDs are available to request logs.
    app.add_middleware(
        RequestMetricsMiddleware,
        metrics=app_metrics,
        logger=logger,
    )
    instrument_app(app, state)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {
            "status": "ok",
            "service": state.config.service,
            "version": state.config.version,
        }

    @app.get("/api/v1/ai/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok", "service": state.config.service}

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(content=app_metrics.render(), media_type=app_metrics.content_type)

    return app


app = create_app()

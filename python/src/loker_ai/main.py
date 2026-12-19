"""Loker AI service (API + worker) foundation."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .bank_profile_service import BankProfileChatService, BankProfileError
from .config import llm_spend_cap_usd
from .guardrails import GuardConfig, LLMGuard
from .metrics import Metrics
from .middleware import RequestMetricsMiddleware
from .resume_api import router as resume_router
from .resume_api import workflow_error_response
from .resume_llm import MemoryUsageSink, build_llm_provider
from .resume_repository import PostgresUsageRepository
from .resume_workflow import ResumeTailorWorkflow, ResumeWorkflowError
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


class BankProfileChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=64)
    scope: str = Field(default="profile", min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=20_000)
    retry: bool = False


class BankProfileScopeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=64)
    scope: str = Field(default="profile", min_length=1, max_length=64)


def _bank_error(exc: BankProfileError) -> JSONResponse:
    headers = {"Retry-After": "60"} if exc.status_code == 429 else None
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.code, "message": exc.message},
        headers=headers,
    )


def _unexpected_chat_error(exc: Exception) -> JSONResponse:
    logger.error("bank profile endpoint failed", extra={"error_type": type(exc).__name__})
    return JSONResponse(
        status_code=503,
        content={
            "error": "chat_unavailable",
            "message": "AI assistant is temporarily unavailable.",
        },
    )


def build_resume_workflow(tracer=None) -> ResumeTailorWorkflow:
    dsn = (os.getenv("QUEUE_DATABASE_URL") or os.getenv("DATABASE_URL") or "").strip()
    usage_sink = PostgresUsageRepository(dsn) if dsn else MemoryUsageSink()
    return ResumeTailorWorkflow(
        build_llm_provider(),
        usage_sink=usage_sink,
        tracer=tracer,
    )


def create_app(
    telemetry_state: TelemetryState | None = None,
    metrics: Metrics | None = None,
    resume_workflow: ResumeTailorWorkflow | None = None,
    *,
    bank_profile_service: BankProfileChatService | None = None,
) -> FastAPI:
    state = telemetry_state or setup_telemetry("loker-ai")
    app_metrics = metrics or Metrics(state.config.service, state.config.env, state.config.version)
    app_metrics.set_llm_spend_cap(llm_spend_cap_usd())
    owns_chat_service = bank_profile_service is None
    chat_service = bank_profile_service or BankProfileChatService(
        config=None,
        metrics=app_metrics,
        tracer=state.tracer,
        logger_=logger,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if owns_chat_service:
            close = getattr(chat_service, "close", None)
            if callable(close):
                close()
        state.shutdown()

    app = FastAPI(title="Loker AI", version=state.config.version, lifespan=lifespan)
    app.state.telemetry = state
    app.state.metrics = app_metrics
    app.state.llm_guard = LLMGuard(
        GuardConfig.from_env(),
        metrics=app_metrics,
        logger=logger,
    )
    app.state.bank_profile_chat = chat_service
    app.state.resume_workflow = resume_workflow or build_resume_workflow(state.tracer)
    app.add_exception_handler(
        ResumeWorkflowError,
        lambda _request, exc: workflow_error_response(exc),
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

    @app.post("/api/v1/ai/bank-profile/chat")
    def bank_profile_chat(body: BankProfileChatRequest):
        try:
            return chat_service.chat(
                user_id=body.user_id,
                scope=body.scope,
                message=body.message,
                retry=body.retry,
            )
        except BankProfileError as exc:
            return _bank_error(exc)
        except Exception as exc:  # noqa: BLE001 - safe error response, no PII
            return _unexpected_chat_error(exc)

    @app.post("/api/v1/ai/bank-profile/cancel")
    def bank_profile_cancel(body: BankProfileScopeRequest):
        try:
            return chat_service.cancel(user_id=body.user_id, scope=body.scope)
        except BankProfileError as exc:
            return _bank_error(exc)
        except Exception as exc:  # noqa: BLE001
            return _unexpected_chat_error(exc)

    @app.get("/api/v1/ai/bank-profile/history")
    def bank_profile_history(
        user_id: str = Query(min_length=1, max_length=64),
        scope: str = Query(default="profile", max_length=64),
    ):
        try:
            return chat_service.history(user_id=user_id, scope=scope)
        except BankProfileError as exc:
            return _bank_error(exc)
        except Exception as exc:  # noqa: BLE001
            return _unexpected_chat_error(exc)

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(content=app_metrics.render(), media_type=app_metrics.content_type)

    app.include_router(resume_router)
    return app


app = create_app()

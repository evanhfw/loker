"""LLM telemetry helpers: spans and usage metrics without prompt content."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from opentelemetry import trace

from .metrics import Metrics


@contextmanager
def llm_call_span(
    model: str,
    operation: str = "chat",
    *,
    tracer: trace.Tracer | None = None,
) -> Iterator[trace.Span]:
    """Start an LLM span with safe metadata only (never prompts or responses)."""
    active_tracer = tracer or trace.get_tracer("loker_ai.llm")
    with active_tracer.start_as_current_span(
        "llm.call",
        attributes={
            "gen_ai.system": "loker",
            "gen_ai.operation.name": operation,
            "gen_ai.request.model": model or "unknown",
        },
    ) as span:
        yield span


def record_llm_usage(
    metrics: Metrics,
    model: str,
    *,
    duration_seconds: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    status: str = "ok",
) -> None:
    """Record one completed LLM call; callers pass usage numbers, never content."""
    metrics.record_llm_call(
        model,
        status=status,
        duration_seconds=duration_seconds,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )


def timed_llm_metrics(
    metrics: Metrics,
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
) -> Callable[[], None]:
    """Return a callable that records duration and usage for one LLM call."""
    start = time.perf_counter()

    def finish(status: str = "ok") -> None:
        record_llm_usage(
            metrics,
            model,
            duration_seconds=time.perf_counter() - start,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            status=status,
        )

    return finish

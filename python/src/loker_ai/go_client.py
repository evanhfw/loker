"""Traced HTTP client for calls from Loker AI to the Go API."""

from __future__ import annotations

import os
from typing import Any

import httpx
from opentelemetry import propagate
from opentelemetry.sdk.trace import TracerProvider

try:
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
except ImportError:  # pragma: no cover - dependency declared in pyproject
    HTTPXClientInstrumentor = None  # type: ignore[assignment]


def inject_trace_headers(headers: dict[str, str] | None = None) -> dict[str, str]:
    """Return headers with W3C traceparent/tracestate for the active span."""
    carrier = dict(headers or {})
    propagate.inject(carrier)
    return carrier


class GoClient:
    """Small client that always propagates W3C trace context to the Go API."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float = 3.0,
        transport: httpx.BaseTransport | None = None,
        tracer_provider: TracerProvider | None = None,
    ):
        configured = (base_url or os.getenv("GO_API_URL") or "http://127.0.0.1:8080").strip()
        self.base_url = configured.rstrip("/")
        self._client = httpx.Client(timeout=timeout, transport=transport)
        if tracer_provider is not None and HTTPXClientInstrumentor is not None:
            HTTPXClientInstrumentor().instrument_client(self._client, tracer_provider=tracer_provider)

    def close(self) -> None:
        self._client.close()

    def request_json(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = inject_trace_headers(kwargs.pop("headers", None))
        url = path if path.startswith(("http://", "https://")) else f"{self.base_url}{path}"
        response = self._client.request(method, url, headers=headers, **kwargs)
        response.raise_for_status()
        return response.json()

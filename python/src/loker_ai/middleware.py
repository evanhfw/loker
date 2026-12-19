"""HTTP metrics and structured request logging middleware."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from .metrics import Metrics

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
_NUM_RE = re.compile(r"^\d+$")


def normalize_route(path: str) -> str:
    if not path or path == "/":
        return "/"
    parts = [part for part in path.split("/") if part]
    normalized: list[str] = []
    for part in parts[:6]:
        if _NUM_RE.match(part) or _UUID_RE.match(part):
            normalized.append(":id")
        else:
            normalized.append(part)
    return "/" + "/".join(normalized)


def _route_label(request: Request) -> str:
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return normalize_route(request.url.path)


class RequestMetricsMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        *,
        metrics: Metrics,
        logger: logging.Logger,
        excluded_paths: tuple[str, ...] = ("/metrics",),
    ):
        super().__init__(app)
        self.metrics = metrics
        self.logger = logger
        self.excluded_paths = excluded_paths

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in self.excluded_paths:
            return await call_next(request)

        start = time.perf_counter()
        status = 500
        error_type: str | None = None
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            duration = time.perf_counter() - start
            route = _route_label(request)
            method = request.method
            self.metrics.observe_http(method, route, status, duration)
            fields: dict[str, object] = {
                "method": method,
                "route": route,
                "status": status,
                "duration_ms": round(duration * 1000, 3),
            }
            if error_type or status >= 500:
                fields["error_type"] = error_type or "ServerError"
                self.logger.error("http request", extra=fields)
            else:
                self.logger.info("http request", extra=fields)

"""Dead-letter alerting with safe metadata only (never CV payloads or PII)."""

from __future__ import annotations

import logging

import httpx


class DeadLetterAlerter:
    """Optionally POSTs a safe JSON dead-letter alert to a configured webhook."""

    def __init__(
        self,
        logger: logging.Logger | None = None,
        *,
        service: str = "loker-worker",
        env: str = "development",
        webhook_url: str | None = None,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 5.0,
    ):
        self.logger = logger or logging.getLogger("loker_ai.worker")
        self.service = service
        self.env = env
        self.webhook_url = (webhook_url or "").strip()
        self._client = client or (
            httpx.Client(timeout=timeout_seconds, follow_redirects=False, transport=transport)
            if self.webhook_url
            else None
        )
        self._owns_client = client is None and self._client is not None

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def __call__(
        self,
        *,
        job_id: str,
        job_kind: str,
        attempts: int,
        error_code: str,
    ) -> None:
        if not self.webhook_url or self._client is None:
            return
        payload = {
            "event": "dead_letter",
            "service": self.service,
            "env": self.env,
            "job_id": job_id,
            "job_kind": job_kind or "unknown",
            "attempts": int(attempts),
            "error_code": error_code,
        }
        try:
            response = self._client.post(self.webhook_url, json=payload)
            if response.status_code >= 400:
                self.logger.warning(
                    "dead-letter alert failed",
                    extra={"job_kind": job_kind or "unknown", "job_id": job_id},
                )
        except Exception as exc:  # noqa: BLE001 - alerting must not crash worker
            self.logger.warning(
                "dead-letter alert failed",
                extra={
                    "job_kind": job_kind or "unknown",
                    "job_id": job_id,
                    "error_type": type(exc).__name__,
                },
            )

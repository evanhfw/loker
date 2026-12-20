"""Transactional email provider adapters with staging-safe capture mode."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from .config import EmailConfig

_SAFE_CODE_RE = re.compile(r"[^A-Za-z0-9_.:-]")


def safe_error_code(value: str, fallback: str = "send_failed") -> str:
    cleaned = _SAFE_CODE_RE.sub("_", str(value or ""))[:120]
    return cleaned or fallback


class EmailSendError(Exception):
    """Classified provider error with a safe code and retryability."""

    def __init__(self, code: str, *, retryable: bool = False):
        self.code = safe_error_code(code)
        self.retryable = retryable
        super().__init__(self.code)


@dataclass(frozen=True)
class EmailMessage:
    outbox_id: str
    to: str
    from_address: str
    subject: str
    text: str
    html: str
    template: str
    idempotency_key: str
    headers: dict[str, str]
    attempt: int = 1


def _has_header_control(value: str) -> bool:
    return any(ch in value for ch in ("\r", "\n", "\x00"))


def validate_message(message: EmailMessage) -> None:
    for value in (
        message.to,
        message.from_address,
        message.subject,
        message.idempotency_key,
    ):
        if not isinstance(value, str) or not value.strip() or _has_header_control(value):
            raise EmailSendError("invalid_message", retryable=False)
    if "@" not in message.to or "@" not in message.from_address:
        raise EmailSendError("invalid_message", retryable=False)
    for key, value in message.headers.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, str)
            or not key.strip()
            or _has_header_control(key)
            or _has_header_control(value)
        ):
            raise EmailSendError("invalid_headers", retryable=False)


class EmailSender:
    provider_name = "unknown"

    def send(self, message: EmailMessage) -> str:
        raise NotImplementedError

    def close(self) -> None:
        return


class NoopSender(EmailSender):
    provider_name = "noop"

    def send(self, message: EmailMessage) -> str:
        validate_message(message)
        return f"noop-{message.outbox_id}"


class CaptureSender(EmailSender):
    """Writes emails to a local directory as a test mailbox (no network)."""

    provider_name = "capture"

    def __init__(self, capture_dir: str):
        self.capture_dir = Path(capture_dir or "/tmp/loker-email-capture")

    def send(self, message: EmailMessage) -> str:
        validate_message(message)
        self.capture_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        message_id = f"capture-{uuid.uuid4().hex}"
        now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        payload = {
            "id": message_id,
            "created_at": now,
            "outbox_id": message.outbox_id,
            "to": message.to,
            "from": message.from_address,
            "subject": message.subject,
            "text": message.text,
            "html": message.html,
            "template": message.template,
            "headers": message.headers,
        }
        target = self.capture_dir / f"{message_id}.json"
        tmp = self.capture_dir / f".{message_id}.tmp"
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        os.replace(tmp, target)
        return message_id


class ResendSender(EmailSender):
    """Resend HTTP API adapter. Never sends to non-test recipients outside production."""

    provider_name = "resend"

    def __init__(
        self,
        *,
        api_key: str,
        from_address: str,
        api_base_url: str,
        app_env: str,
        live_send: bool,
        test_recipient: str = "",
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ):
        self.api_key = (api_key or "").strip()
        self.from_address = (from_address or "").strip()
        self.api_base_url = (api_base_url or "https://api.resend.com").rstrip("/")
        self.app_env = (app_env or "development").strip().lower()
        self.live_send = bool(live_send)
        self.test_recipient = (test_recipient or "").strip().lower()
        self._client = client or httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def send(self, message: EmailMessage) -> str:
        validate_message(message)
        if not self.live_send or not self.api_key or not self.from_address:
            raise EmailSendError("provider_not_live", retryable=False)
        if self.app_env != "production":
            recipient = message.to.strip().lower()
            if not self.test_recipient or recipient != self.test_recipient:
                raise EmailSendError("staging_recipient_blocked", retryable=False)
        body: dict[str, object] = {
            "from": message.from_address or self.from_address,
            "to": [message.to],
            "subject": message.subject,
            "text": message.text,
        }
        if message.html:
            body["html"] = message.html
        if message.headers:
            body["headers"] = dict(message.headers)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Idempotency-Key": message.idempotency_key,
        }
        try:
            response = self._client.post(
                f"{self.api_base_url}/emails",
                json=body,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise EmailSendError("timeout", retryable=True) from exc
        except httpx.RequestError as exc:
            raise EmailSendError("network_error", retryable=True) from exc
        if response.status_code == 429 or response.status_code == 408:
            raise EmailSendError(f"http_{response.status_code}", retryable=True)
        if response.status_code >= 500:
            raise EmailSendError(f"http_{response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise EmailSendError(f"http_{response.status_code}", retryable=False)
        try:
            payload = response.json()
        except ValueError as exc:
            raise EmailSendError("invalid_provider_response", retryable=True) from exc
        message_id = payload.get("id") if isinstance(payload, dict) else None
        if not isinstance(message_id, str) or not message_id.strip():
            raise EmailSendError("invalid_provider_response", retryable=True)
        return message_id.strip()


class FixedWindowRateLimiter:
    """In-process 60-second window limit.

    shortcut: per-process limiter; move to a shared store before running
    multiple email workers.
    """

    def __init__(self, limit_per_minute: int, *, clock=time.monotonic):
        self.limit = max(int(limit_per_minute), 1)
        self.clock = clock
        self._window_start = clock()
        self._count = 0

    def has_capacity(self) -> bool:
        now = self.clock()
        if now - self._window_start >= 60.0:
            self._window_start = now
            self._count = 0
        return self._count < self.limit

    def allow(self) -> bool:
        if not self.has_capacity():
            return False
        self._count += 1
        return True


def build_sender(
    config: EmailConfig,
    *,
    logger: logging.Logger | None = None,
    transport: httpx.BaseTransport | None = None,
) -> EmailSender:
    log = logger or logging.getLogger("loker_ai.email")
    if config.provider == "noop":
        return NoopSender()
    if config.provider == "resend":
        if config.live_ready:
            return ResendSender(
                api_key=config.api_key,
                from_address=config.from_address,
                api_base_url=config.api_base_url,
                app_env=config.app_env,
                live_send=config.live_send,
                test_recipient=config.test_recipient,
                transport=transport,
            )
        log.warning(
            "email provider not live; capture mode enabled",
            extra={
                "error_type": "email_provider_not_configured",
                "outcome": "capture_mode",
            },
        )
        return CaptureSender(config.capture_dir)
    if config.requested_provider != "test":
        log.warning(
            "unknown email provider; capture mode enabled",
            extra={"error_type": "unknown_email_provider", "outcome": "capture_mode"},
        )
    return CaptureSender(config.capture_dir)

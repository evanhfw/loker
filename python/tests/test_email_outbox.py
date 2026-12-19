import io
import json
import stat

from loker_ai.email_outbox import (
    ClaimedEmail,
    EmailFailResult,
    EmailOutboxProcessor,
)
from loker_ai.email_provider import (
    CaptureSender,
    EmailMessage,
    EmailSendError,
    EmailSender,
    FixedWindowRateLimiter,
)
from loker_ai.metrics import Metrics
from loker_ai.telemetry import JsonLogFormatter


def _payload(**overrides):
    data = {
        "from": "noreply@loker.example.com",
        "to": "user@example.com",
        "text": "Sign in to Loker: https://app.loker.example.com/?token=secret-token",
        "html": '<p><a href="https://app.loker.example.com/?token=secret-token">Sign in</a></p>',
        "headers": {},
    }
    data.update(overrides)
    return data


def _email(
    email_id="email-1",
    template="magic_link",
    max_attempts=3,
    payload=None,
    to_email="user@example.com",
):
    return ClaimedEmail(
        id=email_id,
        user_id="11111111-1111-4111-8111-111111111111",
        to_email=to_email,
        template=template,
        subject="Your Loker sign-in link",
        payload=_payload() if payload is None else payload,
        attempts=1,
        max_attempts=max_attempts,
        idempotency_key=f"key:{email_id}",
    )


class FakeStore:
    configured = True

    def __init__(self, rows=None, suppressions=None):
        self.rows = list(rows or [])
        self.suppressions = dict(suppressions or {})
        self.sent = {}
        self.canceled = {}
        self.failed = {}
        self.finish_calls = 0
        self.recover_rows = []

    def recover_expired(self):
        rows = list(self.recover_rows)
        self.recover_rows = []
        return rows

    def claim(self, worker_id):
        if not self.rows:
            return None
        return self.rows.pop(0)

    def suppression_reason(self, email_address):
        return self.suppressions.get(email_address)

    def finish(self, email_id, worker_id, provider_message_id):
        self.finish_calls += 1
        self.sent[email_id] = provider_message_id
        return True

    def cancel(self, email_id, worker_id, reason):
        self.canceled[email_id] = reason
        return True

    def fail(self, email_id, worker_id, error_code, *, retryable=True):
        status = "pending" if retryable and error_code != "terminal" else "failed"
        self.failed[email_id] = (error_code, retryable, status)
        return EmailFailResult(status=status, attempts=1, max_attempts=3)


class FakeSender(EmailSender):
    provider_name = "fake"

    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.messages: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> str:
        self.messages.append(message)
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
        return f"provider-{len(self.messages)}"


def _logger(buffer: io.StringIO):
    import logging

    logger = logging.getLogger(f"test.email.{id(buffer)}")
    logger.handlers.clear()
    logger.propagate = False
    logger.setLevel(logging.INFO)
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(JsonLogFormatter("loker-worker", "staging", "test"))
    logger.addHandler(handler)
    return logger


def _metric(metrics, status, template="magic_link", provider="fake"):
    return metrics.registry.get_sample_value(
        "loker_email_sends_total",
        {
            "service": "loker-worker",
            "env": "staging",
            "provider": provider,
            "template": template,
            "status": status,
        },
    )


def test_processor_captures_email_locally_and_logs_without_tokens_or_recipient(tmp_path):
    buffer = io.StringIO()
    metrics = Metrics("loker-worker", "staging", "test")
    store = FakeStore([_email()])
    sender = CaptureSender(str(tmp_path))
    processor = EmailOutboxProcessor(
        store,
        sender,
        metrics=metrics,
        logger=_logger(buffer),
        limiter=FixedWindowRateLimiter(60),
        worker_id="test-worker",
    )
    assert processor.process_available() == 1
    assert store.sent == {"email-1": store.sent["email-1"]}
    assert store.sent["email-1"].startswith("capture-")
    files = list(tmp_path.glob("capture-*.json"))
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    captured = json.loads(files[0].read_text(encoding="utf-8"))
    assert captured["to"] == "user@example.com"
    assert captured["subject"] == "Your Loker sign-in link"
    assert "secret-token" in captured["text"]
    assert _metric(metrics, "sent", provider="capture") == 1.0
    logs = buffer.getvalue()
    assert "email sent" in logs
    for forbidden in ("user@example.com", "secret-token", "noreply@loker.example.com"):
        assert forbidden not in logs


def test_processor_retry_and_permanent_failure_visible(tmp_path):
    buffer = io.StringIO()
    metrics = Metrics("loker-worker", "staging", "test")
    retry_store = FakeStore([_email("email-retry")])
    permanent_store = FakeStore([_email("email-fail")])
    assert (
        EmailOutboxProcessor(
            retry_store,
            FakeSender([EmailSendError("http_503", retryable=True)]),
            metrics=metrics,
            logger=_logger(buffer),
            worker_id="w",
        ).process_available()
        == 1
    )
    assert retry_store.failed["email-retry"] == ("http_503", True, "pending")
    assert _metric(metrics, "retry") == 1.0

    assert (
        EmailOutboxProcessor(
            permanent_store,
            FakeSender([EmailSendError("http_422", retryable=False)]),
            metrics=metrics,
            logger=_logger(buffer),
            worker_id="w",
        ).process_available()
        == 1
    )
    assert permanent_store.failed["email-fail"] == ("http_422", False, "failed")
    assert _metric(metrics, "failed") == 1.0
    logs = buffer.getvalue()
    assert "email send failed" in logs
    assert "http_503" in logs and "http_422" in logs
    for forbidden in ("user@example.com", "secret-token"):
        assert forbidden not in logs


def test_processor_checks_suppression_scope_and_cancels(tmp_path):
    metrics = Metrics("loker-worker", "staging", "test")
    sender = FakeSender()
    store = FakeStore(
        [
            _email("email-bounce", "magic_link", to_email="bounced@example.com"),
        ],
        suppressions={"bounced@example.com": "bounce"},
    )
    # Bounce suppression blocks transactional mail too.
    EmailOutboxProcessor(
        store, sender, metrics=metrics, logger=_logger(io.StringIO()), worker_id="w"
    ).process_available()
    assert "email-bounce" in store.canceled
    assert sender.messages == []
    assert _metric(metrics, "suppressed") == 1.0

    # Unsubscribe blocks marketing mail (digest, application reminders), not
    # sign-in or account/security mail.
    store2 = FakeStore(
        [
            _email("email-unsub-transactional", "magic_link"),
            _email("email-unsub-reminder", "application_reminder"),
            _email("email-unsub-digest", "daily_picks_digest"),
            _email("email-unsub-security", "account_security"),
        ],
        suppressions={"user@example.com": "unsubscribe"},
    )
    sender2 = FakeSender()
    EmailOutboxProcessor(
        store2, sender2, metrics=metrics, logger=_logger(io.StringIO()), worker_id="w"
    ).process_available()
    assert [m.outbox_id for m in sender2.messages] == [
        "email-unsub-transactional",
        "email-unsub-security",
    ]
    assert "email-unsub-digest" in store2.canceled
    assert "email-unsub-reminder" in store2.canceled


def test_processor_preserves_idempotency_key_and_handles_invalid_payload(tmp_path):
    metrics = Metrics("loker-worker", "staging", "test")
    store = FakeStore([_email("email-1")])
    sender = FakeSender()
    EmailOutboxProcessor(
        store, sender, metrics=metrics, logger=_logger(io.StringIO()), worker_id="w"
    ).process_available()
    assert sender.messages[0].idempotency_key == "key:email-1"
    assert sender.messages[0].to == "user@example.com"

    bad_store = FakeStore([_email("email-bad", payload={"from": "x", "to": "user@example.com"})])
    sender2 = FakeSender()
    EmailOutboxProcessor(
        bad_store, sender2, metrics=metrics, logger=_logger(io.StringIO()), worker_id="w"
    ).process_available()
    assert bad_store.failed["email-bad"][0] == "invalid_payload"
    assert sender2.messages == []


def test_processor_rate_limit_and_max_per_tick():
    metrics = Metrics("loker-worker", "staging", "test")
    now = [100.0]
    limiter = FixedWindowRateLimiter(1, clock=lambda: now[0])
    store = FakeStore([_email("email-1"), _email("email-2"), _email("email-3")])
    sender = FakeSender()
    processor = EmailOutboxProcessor(
        store,
        sender,
        metrics=metrics,
        logger=_logger(io.StringIO()),
        limiter=limiter,
        max_per_tick=10,
        worker_id="w",
    )
    assert processor.process_available() == 1
    assert len(sender.messages) == 1
    assert len(store.rows) == 2
    assert _metric(metrics, "rate_limited", template="rate_limit") == 1.0
    now[0] += 61
    assert processor.process_available() == 1
    assert len(sender.messages) == 2
    now[0] += 61
    assert processor.process_available() == 1
    assert len(sender.messages) == 3


def test_processor_reports_expired_lease_failures():
    metrics = Metrics("loker-worker", "staging", "test")
    buffer = io.StringIO()
    store = FakeStore()
    store.recover_rows = [
        {"id": "email-dead", "template": "magic_link", "status": "failed", "attempts": 5}
    ]
    processor = EmailOutboxProcessor(
        store,
        FakeSender(),
        metrics=metrics,
        logger=_logger(buffer),
        worker_id="w",
    )
    assert processor.process_available() == 0
    assert _metric(metrics, "failed") == 1.0
    logs = buffer.getvalue()
    assert "email lease expired" in logs
    assert "lease_expired" in logs
    assert "user@example.com" not in logs


def test_processor_does_not_crash_when_store_unavailable():
    class BrokenStore(FakeStore):
        configured = True

        def recover_expired(self):
            raise RuntimeError("db down")

        def claim(self, worker_id):
            raise RuntimeError("db down")

    metrics = Metrics("loker-worker", "staging", "test")
    buffer = io.StringIO()
    processor = EmailOutboxProcessor(
        BrokenStore(),
        FakeSender(),
        metrics=metrics,
        logger=_logger(buffer),
        worker_id="w",
    )
    assert processor.process_available() == 0
    assert "email recovery failed" in buffer.getvalue()

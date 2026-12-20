import json
import logging
import stat

import httpx
import pytest

from loker_ai.config import load_email_config
from loker_ai.email_provider import (
    CaptureSender,
    EmailMessage,
    EmailSendError,
    FixedWindowRateLimiter,
    NoopSender,
    ResendSender,
    build_sender,
    validate_message,
)


def _message(**overrides) -> EmailMessage:
    data = {
        "outbox_id": "email-1",
        "to": "user@example.com",
        "from_address": "noreply@loker.example.com",
        "subject": "Your Loker sign-in link",
        "text": "Sign in: https://app.loker.example.com/?token=abc",
        "html": "<p>Sign in</p>",
        "template": "magic_link",
        "idempotency_key": "magic_link:hash",
        "headers": {},
    }
    data.update(overrides)
    return EmailMessage(**data)


def test_email_config_defaults_and_fail_closed_unknown_provider():
    cfg = load_email_config({})
    assert cfg.provider == "test"
    assert cfg.requested_provider == "test"
    assert cfg.live_send is False
    assert cfg.rate_limit_per_minute == 60
    assert cfg.max_per_tick == 10
    assert cfg.capture_dir == "/tmp/loker-email-capture"

    unknown = load_email_config({"EMAIL_PROVIDER": "smtp-evil", "APP_ENV": "staging"})
    assert unknown.provider == "test"
    assert unknown.requested_provider == "smtp-evil"
    assert unknown.app_env == "staging"

    resend = load_email_config(
        {
            "EMAIL_PROVIDER": "resend",
            "EMAIL_LIVE_SEND": "true",
            "EMAIL_FROM": "noreply@loker.example.com",
            "EMAIL_PROVIDER_API_KEY": "testkey",
            "EMAIL_TEST_RECIPIENT": "Test@Example.INVALID",
            "EMAIL_RATE_LIMIT_PER_MINUTE": "5",
            "EMAIL_MAX_PER_TICK": "2",
        }
    )
    assert resend.provider == "resend"
    assert resend.live_ready is True
    assert resend.test_recipient == "test@example.invalid"
    assert resend.rate_limit_per_minute == 5
    assert resend.max_per_tick == 2

    missing_key = load_email_config(
        {
            "EMAIL_PROVIDER": "resend",
            "EMAIL_LIVE_SEND": "true",
            "EMAIL_FROM": "noreply@loker.example.com",
        }
    )
    assert missing_key.live_ready is False


def test_build_sender_capture_noop_and_resend_fallback(tmp_path, caplog):
    capture_cfg = load_email_config(
        {"EMAIL_PROVIDER": "test", "EMAIL_CAPTURE_DIR": str(tmp_path / "capture")}
    )
    sender = build_sender(capture_cfg)
    assert isinstance(sender, CaptureSender)

    noop_cfg = load_email_config({"EMAIL_PROVIDER": "noop"})
    assert isinstance(build_sender(noop_cfg), NoopSender)

    resend_not_live = load_email_config(
        {
            "EMAIL_PROVIDER": "resend",
            "EMAIL_FROM": "noreply@loker.example.com",
            "EMAIL_CAPTURE_DIR": str(tmp_path / "capture2"),
        }
    )
    with caplog.at_level(logging.WARNING):
        sender = build_sender(resend_not_live)
    assert isinstance(sender, CaptureSender)
    assert "capture mode enabled" in caplog.text

    unknown_cfg = load_email_config(
        {"EMAIL_PROVIDER": "mailgun", "EMAIL_CAPTURE_DIR": str(tmp_path / "capture3")}
    )
    assert isinstance(build_sender(unknown_cfg), CaptureSender)


def test_capture_sender_writes_local_test_mailbox_file(tmp_path):
    sender = CaptureSender(str(tmp_path))
    message = _message(headers={"List-Unsubscribe": "<https://api.example.com/unsubscribe>"})
    first = sender.send(message)
    second = sender.send(_message(outbox_id="email-2"))
    assert first != second
    files = sorted(tmp_path.glob("capture-*.json"))
    assert len(files) == 2
    first_file = next(path for path in files if path.name == f"{first}.json")
    assert stat.S_IMODE(first_file.stat().st_mode) == 0o600
    captured = json.loads(first_file.read_text(encoding="utf-8"))
    assert captured["id"] == first
    assert captured["to"] == "user@example.com"
    assert captured["from"] == "noreply@loker.example.com"
    assert captured["subject"] == "Your Loker sign-in link"
    assert captured["headers"]["List-Unsubscribe"] == "<https://api.example.com/unsubscribe>"
    assert "token=abc" in captured["text"]
    assert captured["template"] == "magic_link"


def test_resend_sender_posts_idempotent_request_without_leaking_key():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "em_123"})

    sender = ResendSender(
        api_key="re_test_secret_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="production",
        live_send=True,
        transport=httpx.MockTransport(handler),
    )
    message_id = sender.send(
        _message(
            headers={
                "List-Unsubscribe": "<https://api.loker.example.com/v1/email/unsubscribe?token=t>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }
        )
    )
    assert message_id == "em_123"
    assert len(seen) == 1
    request = seen[0]
    assert str(request.url) == "https://api.resend.test/emails"
    assert request.headers["Authorization"] == "Bearer re_test_secret_key"
    assert request.headers["Idempotency-Key"] == "magic_link:hash"
    body = json.loads(request.content)
    assert body["from"] == "noreply@loker.example.com"
    assert body["to"] == ["user@example.com"]
    assert body["subject"] == "Your Loker sign-in link"
    assert body["text"] == _message().text
    assert body["html"] == "<p>Sign in</p>"
    assert body["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_resend_staging_recipient_guard_and_live_flag():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "em_1"})

    sender = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="staging",
        live_send=True,
        test_recipient="test-mailbox@example.invalid",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(EmailSendError) as exc:
        sender.send(_message(to="real-user@example.com"))
    assert exc.value.code == "staging_recipient_blocked"
    assert exc.value.retryable is False
    assert seen == []
    assert "real-user@example.com" not in str(exc.value)
    assert "re_test_key" not in str(exc.value)

    assert sender.send(_message(to=" Test-Mailbox@Example.Invalid ")) == "em_1"
    assert len(seen) == 1

    no_test_recipient = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="staging",
        live_send=True,
        test_recipient="",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(EmailSendError) as exc:
        no_test_recipient.send(_message(to="test-mailbox@example.invalid"))
    assert exc.value.code == "staging_recipient_blocked"

    disabled = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="production",
        live_send=False,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(EmailSendError) as exc:
        disabled.send(_message())
    assert exc.value.code == "provider_not_live" and exc.value.retryable is False
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("status_code", "retryable", "code"),
    [
        (429, True, "http_429"),
        (503, True, "http_503"),
        (408, True, "http_408"),
        (422, False, "http_422"),
        (401, False, "http_401"),
    ],
)
def test_resend_status_mapping_never_includes_response_body(
    status_code, retryable, code
):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"message": "recipient@example.com leaked"})

    sender = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="production",
        live_send=True,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(EmailSendError) as exc:
        sender.send(_message())
    assert exc.value.code == code
    assert exc.value.retryable is retryable
    assert "recipient@example.com" not in str(exc.value)
    assert "re_test_key" not in str(exc.value)


def test_resend_network_timeout_and_invalid_response_are_retryable():
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    sender = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="production",
        live_send=True,
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(EmailSendError) as exc:
        sender.send(_message())
    assert exc.value.code == "timeout" and exc.value.retryable is True

    def invalid_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    invalid = ResendSender(
        api_key="re_test_key",
        from_address="noreply@loker.example.com",
        api_base_url="https://api.resend.test",
        app_env="production",
        live_send=True,
        transport=httpx.MockTransport(invalid_handler),
    )
    with pytest.raises(EmailSendError) as exc:
        invalid.send(_message())
    assert exc.value.code == "invalid_provider_response" and exc.value.retryable is True


def test_message_validation_rejects_header_injection():
    with pytest.raises(EmailSendError) as exc:
        validate_message(_message(subject="hello\r\nBcc: attacker@example.com"))
    assert exc.value.code == "invalid_message"
    with pytest.raises(EmailSendError) as exc:
        validate_message(_message(headers={"List-Unsubscribe": "value\nBcc: x"}))
    assert exc.value.code == "invalid_headers"
    with pytest.raises(EmailSendError) as exc:
        validate_message(_message(to="not-an-email"))
    assert exc.value.code == "invalid_message"


def test_fixed_window_rate_limiter_resets():
    now = [100.0]
    limiter = FixedWindowRateLimiter(2, clock=lambda: now[0])
    assert limiter.allow() is True
    assert limiter.allow() is True
    assert limiter.allow() is False
    now[0] += 30
    assert limiter.allow() is False
    now[0] += 31
    assert limiter.allow() is True

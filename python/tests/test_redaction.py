import json
import logging

from loker_ai.redaction import is_sensitive_key, redact_text, redact_value


def _fake_email() -> str:
    return "person" + "@" + "example.test"


def _fake_token() -> str:
    return "sk" + "-" + "a" * 24


def test_redacts_email_tokens_and_sensitive_keys():
    email = _fake_email()
    token = _fake_token()
    text = f"contact {email} Authorization: Bearer secretvalue123 token={token}"
    redacted = redact_text(text)
    assert email not in redacted
    assert token not in redacted
    assert "secretvalue123" not in redacted
    assert "[email]" in redacted
    assert "[redacted]" in redacted

    payload = redact_value({"email": email, "message": f"token={token}", "count": 2})
    assert payload["email"] == "[redacted]"
    assert token not in payload["message"]
    assert payload["count"] == 2
    assert is_sensitive_key("cv_text")
    assert is_sensitive_key("authorization")
    assert not is_sensitive_key("job_kind")


def test_json_formatter_redacts_message_and_safe_fields():
    from loker_ai.telemetry import JsonLogFormatter

    formatter = JsonLogFormatter("loker-ai", "staging", "test")
    record = logging.LogRecord(
        "loker_ai.test",
        logging.INFO,
        __file__,
        1,
        f"failed for {_fake_email()} token={_fake_token()}",
        (),
        None,
    )
    record.route = f"/x?email={_fake_email()}"
    payload = json.loads(formatter.format(record))
    serialized = json.dumps(payload)
    assert _fake_email() not in serialized
    assert _fake_token() not in serialized
    assert "[email]" in payload["msg"]

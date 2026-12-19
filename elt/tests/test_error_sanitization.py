from __future__ import annotations

from loker_pipeline.fetcher import sanitize_error


def test_sanitize_error_redacts_bearer_and_key_values_and_bounds_length(monkeypatch):
    monkeypatch.setenv("TIA_ALGOLIA_API_KEY", "dummy-env-value")
    raw = (
        "request failed " + "Authorization: " + "Bearer " + "dummy-bearer-value "
        + "api_" + "key" + "=" + "dummy-url-value "
        + "token" + ": " + "dummy-token-value "
        + "pass" + "word" + "=" + "dummy-pass-value "
        + "leak dummy-env-value " + "x" * 500
    )
    out = sanitize_error(raw)
    for marker in (
        "dummy-bearer-value", "dummy-url-value", "dummy-token-value",
        "dummy-pass-value", "dummy-env-value",
    ):
        assert marker not in out
    assert "Authorization: Bearer [redacted]" in out
    assert "api_key=[redacted]" in out
    assert len(out) == 300

    assert sanitize_error("plain adapter error", 20) == "plain adapter error"
    assert sanitize_error("plain adapter error that is long", 10) == "plain adap"

"""Log/trace redaction helper (mirrors Go telemetry and web/app telemetry).

Never logs emails, bearer/API tokens, cookies, CV text, prompts, or raw bodies.
"""

from __future__ import annotations

import re

REDACTED = "[redacted]"
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_AUTH_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_TOKEN_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}"
    r"|sk-[A-Za-z0-9_-]{10,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KV_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|cookie)=([^&\s]+)"
)

SENSITIVE_KEYS = (
    "email",
    "phone",
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "prompt",
    "cv_text",
    "cv_content",
    "resume_text",
    "payload",
    "body",
    "dsn",
    "object_key",
    "file_name",
    "snippet",
    "response",
)


def redact_text(value: str) -> str:
    if not value:
        return value
    out = _EMAIL_RE.sub("[email]", value)
    out = _AUTH_RE.sub(r"\1 " + REDACTED, out)
    out = _TOKEN_RE.sub(REDACTED, out)
    out = _JWT_RE.sub(REDACTED, out)
    out = _KV_RE.sub(r"\1=" + REDACTED, out)
    return out


def redact_value(value: object) -> object:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            key: (REDACTED if is_sensitive_key(str(key)) else redact_value(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    return value


def is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    return any(part in lowered for part in SENSITIVE_KEYS)

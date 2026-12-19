"""Daily Picks digest construction, renderer, and signed unsubscribe links."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import logging
import time
import uuid
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from .config import EmailConfig

DIGEST_TEMPLATE = "daily_picks_digest"
DIGEST_MIN_PICKS = 3
DIGEST_MAX_PICKS = 5
UNSUBSCRIBE_SCOPE = "daily_picks"

logger = logging.getLogger("loker_ai.email_digest")


class DigestRenderError(ValueError):
    """Raised when digest content cannot be rendered safely."""


def sign_unsubscribe_token(
    secret: str,
    user_id: str,
    expires_at: int,
    *,
    scope: str = UNSUBSCRIBE_SCOPE,
) -> str:
    """Create the HMAC token verified by the Go API (byte-identical contract)."""
    if not (secret or "").strip():
        raise ValueError("unsubscribe secret is not configured")
    if not (user_id or "").strip() or not (scope or "").strip():
        raise ValueError("unsubscribe token requires user and scope")
    payload = json.dumps(
        {"v": 1, "uid": user_id, "scope": scope, "exp": int(expires_at)},
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    signature = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"


def _safe_url(url: str) -> str:
    value = (url or "").strip()
    if not value or any(ch in value for ch in ("\r", "\n", "\x00")):
        raise DigestRenderError("invalid url")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise DigestRenderError("invalid url scheme")
    return value


def _clean_text(value: object, max_length: int) -> str:
    cleaned = "".join(
        ch for ch in str(value or "") if ch not in "\r\n\x00" and ord(ch) >= 32
    ).strip()
    return cleaned[:max_length]


@dataclass(frozen=True)
class DigestPick:
    title: str
    company: str
    location: str
    url: str
    reason: str = ""


@dataclass(frozen=True)
class RenderedDigest:
    subject: str
    text: str
    html: str
    headers: dict[str, str]


def render_daily_picks_digest(
    *,
    display_name: str,
    picks: list[DigestPick],
    unsubscribe_url: str,
    preferences_url: str,
    max_picks: int = DIGEST_MAX_PICKS,
) -> RenderedDigest:
    """Render an injection-safe digest with top 3-5 picks and no tracking pixels."""
    cap = max(min(int(max_picks), DIGEST_MAX_PICKS), DIGEST_MIN_PICKS)
    selected = list(picks[:cap])
    if len(selected) < DIGEST_MIN_PICKS:
        raise DigestRenderError("digest requires at least 3 picks")
    safe_unsubscribe = _safe_url(unsubscribe_url)
    safe_preferences = _safe_url(preferences_url)
    greeting_name = _clean_text(display_name, 80) or "there"

    normalized: list[DigestPick] = []
    for pick in selected:
        title = _clean_text(pick.title, 160)
        company = _clean_text(pick.company, 120)
        location = _clean_text(pick.location, 120)
        reason = _clean_text(pick.reason, 240)
        url = _safe_url(pick.url)
        if not title:
            raise DigestRenderError("pick title is required")
        normalized.append(
            DigestPick(
                title=title,
                company=company,
                location=location,
                url=url,
                reason=reason,
            )
        )

    subject = "Your Loker Daily Picks"
    text_lines = [f"Hi {greeting_name},", "", "Here are your top picks on Loker:", ""]
    html_items: list[str] = []
    for index, pick in enumerate(normalized, 1):
        meta = " · ".join(part for part in (pick.company, pick.location) if part)
        text_lines.append(f"{index}. {pick.title}")
        if meta:
            text_lines.append(f"   {meta}")
        if pick.reason:
            text_lines.append(f"   {pick.reason}")
        text_lines.append(f"   {pick.url}")
        text_lines.append("")

        escaped_title = html.escape(pick.title, quote=True)
        escaped_url = html.escape(pick.url, quote=True)
        meta_html = (
            f'<p style="margin:4px 0 0;color:#64748b;">{html.escape(meta, quote=True)}</p>'
            if meta
            else ""
        )
        reason_html = (
            f'<p style="margin:4px 0 0;color:#475569;">{html.escape(pick.reason, quote=True)}</p>'
            if pick.reason
            else ""
        )
        html_items.append(
            '<li style="margin:0 0 16px;">'
            f'<a href="{escaped_url}" style="font-weight:600;color:#4f46e5;">{escaped_title}</a>'
            f"{meta_html}{reason_html}</li>"
        )
    text_lines.extend(
        [
            f"Unsubscribe from Daily Picks: {safe_unsubscribe}",
            f"Manage email preferences: {safe_preferences}",
            "",
            "You received this email because Daily Picks email is enabled in your Loker settings.",
            "",
        ]
    )
    escaped_unsubscribe = html.escape(safe_unsubscribe, quote=True)
    escaped_preferences = html.escape(safe_preferences, quote=True)
    greeting_html = html.escape(greeting_name, quote=True)
    html_body = (
        '<!doctype html><html lang="en"><body style="margin:0;padding:24px;background:#f8fafc;'
        'font-family:system-ui,-apple-system,Segoe UI,sans-serif;color:#0f172a;">'
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:12px;padding:24px;">'
        f"<p>Hi {greeting_html},</p>"
        "<p>Here are your top picks on Loker:</p>"
        f"<ol style=\"padding-left:20px;\">{''.join(html_items)}</ol>"
        '<hr style="border:none;border-top:1px solid #e2e8f0;margin:24px 0;">'
        f'<p style="font-size:12px;color:#64748b;">'
        f'<a href="{escaped_unsubscribe}" style="color:#4f46e5;">Unsubscribe from Daily Picks</a>'
        " · "
        f'<a href="{escaped_preferences}" style="color:#4f46e5;">Manage email preferences</a>'
        "</p>"
        '<p style="font-size:12px;color:#94a3b8;">You received this email because Daily Picks '
        "email is enabled in your Loker settings.</p>"
        "</div></body></html>"
    )
    headers = {
        "List-Unsubscribe": f"<{safe_unsubscribe}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }
    return RenderedDigest(
        subject=subject,
        text="\n".join(text_lines),
        html=html_body,
        headers=headers,
    )


class PostgresDigestRepository:
    """Reads digest inputs from the app database (worker role)."""

    def __init__(self, dsn: str):
        self.dsn = (dsn or "").strip()

    def _connect(self):  # noqa: ANN202 - psycopg connection kept lazy
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def load_user(self, user_id: str) -> dict[str, object] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id::text AS id, email, display_name, status, deleted_at
                FROM app.users
                WHERE id = %s
                """,
                (user_id,),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def load_cadence(self, user_id: str) -> str | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT daily_picks_cadence FROM app.job_preference WHERE user_id = %s",
                (user_id,),
            )
            row = cur.fetchone()
        if not row:
            return "daily"
        return str(row.get("daily_picks_cadence") or "daily")

    def suppression_reason(self, email_address: str) -> str | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT reason FROM app.email_suppression WHERE email = lower(btrim(%s))",
                (email_address,),
            )
            row = cur.fetchone()
        if not row:
            return None
        return str(row.get("reason") or "") or None

    def load_latest_picks(self, user_id: str) -> tuple[str | None, list[dict[str, object]]]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                WITH latest AS (
                  SELECT max(dp.pick_date) AS pick_date
                  FROM app.daily_pick dp
                  WHERE dp.user_id = %s
                    AND dp.status IN ('new', 'viewed', 'saved')
                    AND dp.expires_at > now()
                )
                SELECT dp.pick_date::text AS pick_date,
                       dp.rank,
                       dp.job_key,
                       dp.reason,
                       dp.job_snapshot
                FROM app.daily_pick dp
                JOIN latest ON dp.pick_date = latest.pick_date
                WHERE dp.user_id = %s
                  AND dp.status IN ('new', 'viewed', 'saved')
                  AND dp.expires_at > now()
                ORDER BY dp.rank ASC, dp.job_key ASC
                LIMIT 5
                """,
                (user_id, user_id),
            )
            rows = cur.fetchall()
        if not rows:
            return None, []
        pick_date = str(rows[0].get("pick_date") or "") or None
        return pick_date, [dict(row) for row in rows]


class DigestOutbox:
    def enqueue(self, **kwargs) -> bool:  # pragma: no cover - interface method
        raise NotImplementedError


def _snapshot(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _build_picks(rows: list[dict[str, object]], web_origin: str) -> list[DigestPick]:
    picks: list[DigestPick] = []
    seen: set[str] = set()
    for row in rows:
        snapshot = _snapshot(row.get("job_snapshot"))
        title = str(snapshot.get("title") or "").strip()
        slug_raw = str(snapshot.get("slug") or "").strip()
        if not title or not slug_raw:
            continue
        slug = quote(slug_raw, safe="")
        url = f"{web_origin}/jobs/{slug}"
        if url in seen:
            continue
        seen.add(url)
        picks.append(
            DigestPick(
                title=title,
                company=str(snapshot.get("company") or "").strip(),
                location=str(snapshot.get("location") or "").strip(),
                url=url,
                reason=str(row.get("reason") or "").strip(),
            )
        )
        if len(picks) >= DIGEST_MAX_PICKS:
            break
    return picks


def enqueue_daily_picks_digest(
    repository: PostgresDigestRepository,
    outbox: DigestOutbox,
    config: EmailConfig,
    user_id: str,
    *,
    now: float | None = None,
) -> str:
    """Build and enqueue one user's digest. Returns a safe status code."""
    try:
        normalized_user = str(uuid.UUID(str(user_id)))
    except ValueError:
        return "skipped_invalid_user"
    now_seconds = time.time() if now is None else float(now)
    user = repository.load_user(normalized_user)
    if not user:
        return "skipped_missing_user"
    if str(user.get("status") or "") != "active" or user.get("deleted_at") is not None:
        return "skipped_inactive"
    email_address = str(user.get("email") or "").strip().lower()
    if not email_address:
        return "skipped_missing_email"
    cadence = repository.load_cadence(normalized_user)
    if (cadence or "daily") == "off":
        return "skipped_disabled"
    if repository.suppression_reason(email_address):
        return "skipped_suppressed"
    if (
        not config.from_address
        or not config.unsubscribe_secret
        or not config.public_api_origin
        or not config.public_web_origin
        or not config.app_base_url
    ):
        logger.error(
            "digest email configuration incomplete",
            extra={"template": DIGEST_TEMPLATE, "error_type": "email_config_incomplete"},
        )
        return "skipped_missing_config"
    pick_date, rows = repository.load_latest_picks(normalized_user)
    if not pick_date:
        return "skipped_no_picks"
    picks = _build_picks(rows, config.public_web_origin.rstrip("/"))
    if len(picks) < DIGEST_MIN_PICKS:
        return "skipped_insufficient_picks"
    expires_at = int(now_seconds) + config.unsubscribe_ttl_days * 86400
    token = sign_unsubscribe_token(config.unsubscribe_secret, normalized_user, expires_at)
    unsubscribe_url = (
        f"{config.public_api_origin.rstrip('/')}/v1/email/unsubscribe?token={token}"
    )
    preferences_url = f"{config.app_base_url.rstrip('/')}/settings#email"
    try:
        rendered = render_daily_picks_digest(
            display_name=str(user.get("display_name") or ""),
            picks=picks,
            unsubscribe_url=unsubscribe_url,
            preferences_url=preferences_url,
        )
    except DigestRenderError as exc:
        logger.warning(
            "digest email render rejected",
            extra={"template": DIGEST_TEMPLATE, "error_type": type(exc).__name__},
        )
        return "skipped_render_error"
    idempotency_key = f"digest:{normalized_user}:{pick_date}"
    payload: dict[str, object] = {
        "from": config.from_address,
        "to": email_address,
        "text": rendered.text,
        "html": rendered.html,
        "headers": rendered.headers,
    }
    inserted = outbox.enqueue(
        user_id=normalized_user,
        to_email=email_address,
        template=DIGEST_TEMPLATE,
        subject=rendered.subject,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if not inserted:
        return "already_enqueued"
    logger.info(
        "daily picks digest enqueued",
        extra={"template": DIGEST_TEMPLATE, "outcome": "enqueued"},
    )
    return "enqueued"

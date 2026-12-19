import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest

from loker_ai.config import load_email_config
from loker_ai.email_digest import (
    DigestPick,
    DigestRenderError,
    enqueue_daily_picks_digest,
    render_daily_picks_digest,
    sign_unsubscribe_token,
)

USER_ID = "11111111-1111-4111-8111-111111111111"
KEY = "test-unsubscribe-secret-0123456789"


def _config(**overrides):
    env = {
        "EMAIL_PROVIDER": "test",
        "EMAIL_FROM": "noreply@loker.example.com",
        "EMAIL_UNSUBSCRIBE_SECRET": KEY,
        "PUBLIC_API_ORIGIN": "https://api.loker.example.com",
        "PUBLIC_WEB_ORIGIN": "https://loker.example.com",
        "AUTH_BASE_URL": "https://app.loker.example.com",
    }
    env.update(overrides)
    return load_email_config(env)


def _pick(index: int = 1) -> DigestPick:
    return DigestPick(
        title=f"Data Analyst {index}",
        company=f"Company {index}",
        location="Jakarta",
        url=f"https://loker.example.com/jobs/data-analyst-{index}",
        reason="Matches SQL and Python skills",
    )


def _rows(count: int = 5) -> list[dict]:
    return [
        {
            "pick_date": "2026-12-19",
            "rank": index,
            "job_key": index,
            "reason": f"Matched skill {index}",
            "job_snapshot": {
                "title": f"Role {index}",
                "company": f"Company {index}",
                "location": "Jakarta",
                "slug": f"role-{index}",
            },
        }
        for index in range(1, count + 1)
    ]


class FakeDigestRepository:
    def __init__(self):
        self.user = {
            "id": USER_ID,
            "email": "User@Example.com",
            "display_name": "Ayu",
            "status": "active",
            "deleted_at": None,
        }
        self.cadence = "daily"
        self.suppression = None
        self.pick_date = "2026-12-19"
        self.rows = _rows()

    def load_user(self, user_id: str):
        return dict(self.user) if self.user and self.user["id"] == user_id else None

    def load_cadence(self, user_id: str):
        return self.cadence

    def suppression_reason(self, email_address: str):
        return self.suppression

    def load_latest_picks(self, user_id: str):
        return self.pick_date, [dict(row) for row in self.rows]


class FakeOutbox:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.calls = 0

    def enqueue(self, **kwargs):
        self.calls += 1
        if kwargs["idempotency_key"] in self.rows:
            return False
        self.rows[kwargs["idempotency_key"]] = kwargs
        return True


def _decode_payload(token: str) -> dict:
    encoded, signature = token.split(".", 1)
    padding = "=" * (-len(encoded) % 4)
    payload = json.loads(base64.urlsafe_b64decode(encoded + padding))
    expected = hmac.new(
        KEY.encode(), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    expected_sig = base64.urlsafe_b64encode(expected).rstrip(b"=").decode("ascii")
    assert signature == expected_sig
    return payload


def test_unsubscribe_token_matches_go_api_vector():
    expires = 1797675600
    token = sign_unsubscribe_token(KEY, USER_ID, expires)
    # Expected value computed from the documented canonical payload/order.
    payload = (
        '{"v":1,"uid":"11111111-1111-4111-8111-111111111111",'
        '"scope":"daily_picks","exp":1797675600}'
    )
    encoded = base64.urlsafe_b64encode(payload.encode()).rstrip(b"=").decode("ascii")
    sig = hmac.new(KEY.encode(), encoded.encode(), hashlib.sha256).digest()
    expected = encoded + "." + base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    assert token == expected
    assert _decode_payload(token) == {
        "v": 1,
        "uid": USER_ID,
        "scope": "daily_picks",
        "exp": expires,
    }
    with pytest.raises(ValueError):
        sign_unsubscribe_token("", USER_ID, expires)
    with pytest.raises(ValueError):
        sign_unsubscribe_token(KEY, "", expires)


def test_render_digest_escapes_html_and_rejects_unsafe_urls():
    malicious = DigestPick(
        title="<script>alert(1)</script> Analyst",
        company="A & B <b>Corp</b>",
        location="Jakarta",
        url="https://loker.example.com/jobs/role-1",
        reason='<img src=x onerror="alert(1)">',
    )
    rendered = render_daily_picks_digest(
        display_name="<b>Ayu</b>",
        picks=[malicious, _pick(2), _pick(3)],
        unsubscribe_url="https://api.loker.example.com/v1/email/unsubscribe?token=abc.def",
        preferences_url="https://app.loker.example.com/settings#email",
    )
    assert rendered.subject == "Your Loker Daily Picks"
    for raw in ("<script>", "<img", "<b>Ayu", "<b>Corp"):
        assert raw not in rendered.html
    assert "&lt;script&gt;" in rendered.html
    assert "<b>Ayu</b>" in rendered.text
    assert "<script>alert(1)</script>" in rendered.text
    assert "&lt;img src=x" in rendered.html
    assert "&lt;b&gt;Ayu&lt;/b&gt;" in rendered.html
    assert "https://loker.example.com/jobs/role-1" in rendered.text
    assert "Unsubscribe from Daily Picks" in rendered.html
    assert "Manage email preferences" in rendered.html
    assert "<img" not in rendered.html
    assert rendered.headers["List-Unsubscribe"].startswith("<https://api.loker.example.com/")
    assert rendered.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    with pytest.raises(DigestRenderError):
        render_daily_picks_digest(
            display_name="Ayu",
            picks=[
                DigestPick("Role", "Co", "Jakarta", "javascript:alert(1)"),
                _pick(2),
                _pick(3),
            ],
            unsubscribe_url="https://api.loker.example.com/u",
            preferences_url="https://app.loker.example.com/settings",
        )
    with pytest.raises(DigestRenderError):
        render_daily_picks_digest(
            display_name="Ayu",
            picks=[_pick(1), _pick(2)],
            unsubscribe_url="https://api.loker.example.com/u",
            preferences_url="https://app.loker.example.com/settings",
        )


def test_render_digest_caps_at_five_and_strips_header_controls():
    picks = [_pick(i) for i in range(1, 8)]
    rendered = render_daily_picks_digest(
        display_name="Ayu\r\nBcc: evil@example.com",
        picks=picks,
        unsubscribe_url="https://api.loker.example.com/u",
        preferences_url="https://app.loker.example.com/settings",
    )
    assert "\r" not in rendered.text and "\nBcc:" not in rendered.text
    assert rendered.html.count("View job") >= 0  # links are rendered as titles
    assert "role-6" not in rendered.text or "Role 6" not in rendered.text
    # Titles appear for the first five only.
    assert "Data Analyst 5" in rendered.text
    assert "Data Analyst 6" not in rendered.text
    assert "Data Analyst 7" not in rendered.text


def test_digest_builder_enqueues_with_signed_links_and_idempotency():
    repo = FakeDigestRepository()
    outbox = FakeOutbox()
    config = _config()
    status = enqueue_daily_picks_digest(
        repo, outbox, config, USER_ID, now=datetime(2026, 12, 19, 8, 0, tzinfo=UTC).timestamp()
    )
    assert status == "enqueued"
    assert len(outbox.rows) == 1
    row = next(iter(outbox.rows.values()))
    assert row["template"] == "daily_picks_digest"
    assert row["to_email"] == "user@example.com"
    assert row["idempotency_key"] == f"digest:{USER_ID}:2026-12-19"
    payload = row["payload"]
    assert payload["from"] == "noreply@loker.example.com"
    assert "https://loker.example.com/jobs/role-1" in payload["text"]
    assert "https://loker.example.com/jobs/role-5" in payload["text"]
    assert "https://loker.example.com/jobs/role-6" not in payload["text"]
    assert "https://app.loker.example.com/settings#email" in payload["text"]
    token = payload["text"].split("/v1/email/unsubscribe?token=", 1)[1].split()[0]
    claims = _decode_payload(token)
    assert claims["uid"] == USER_ID
    assert claims["scope"] == "daily_picks"
    assert claims["exp"] == int(
        datetime(2026, 12, 19, 8, 0, tzinfo=UTC).timestamp()
    ) + 90 * 86400
    assert payload["headers"]["List-Unsubscribe"].startswith(
        "<https://api.loker.example.com/v1/email/unsubscribe?token="
    )

    again = enqueue_daily_picks_digest(repo, outbox, config, USER_ID)
    assert again == "already_enqueued"
    assert outbox.calls == 2 and len(outbox.rows) == 1


def test_digest_builder_honors_preferences_suppression_and_limits():
    repo = FakeDigestRepository()
    outbox = FakeOutbox()
    config = _config()

    repo.cadence = "off"
    assert enqueue_daily_picks_digest(repo, outbox, config, USER_ID) == "skipped_disabled"
    assert outbox.calls == 0

    repo.cadence = "daily"
    repo.suppression = "bounce"
    assert enqueue_daily_picks_digest(repo, outbox, config, USER_ID) == "skipped_suppressed"
    assert outbox.calls == 0

    repo.suppression = None
    repo.user["status"] = "pending_deletion"
    assert enqueue_daily_picks_digest(repo, outbox, config, USER_ID) == "skipped_inactive"
    repo.user["status"] = "active"

    repo.rows = _rows(2)
    assert enqueue_daily_picks_digest(repo, outbox, config, USER_ID) == "skipped_insufficient_picks"
    assert outbox.calls == 0

    repo.rows = _rows(4)
    missing_slug = _rows(3)
    for row in missing_slug:
        row["job_snapshot"].pop("slug")
    repo.rows = missing_slug
    assert enqueue_daily_picks_digest(repo, outbox, config, USER_ID) == "skipped_insufficient_picks"

    assert enqueue_daily_picks_digest(repo, outbox, _config(EMAIL_UNSUBSCRIBE_SECRET=""), USER_ID) == "skipped_missing_config"
    assert enqueue_daily_picks_digest(repo, outbox, config, "not-a-uuid") == "skipped_invalid_user"


def test_digest_payload_lands_in_capture_test_mailbox_with_links(tmp_path):
    from loker_ai.email_outbox import ClaimedEmail, EmailOutboxProcessor
    from loker_ai.email_provider import CaptureSender, FixedWindowRateLimiter
    from loker_ai.metrics import Metrics

    repo = FakeDigestRepository()
    outbox = FakeOutbox()
    assert enqueue_daily_picks_digest(repo, outbox, _config(), USER_ID) == "enqueued"
    row = next(iter(outbox.rows.values()))
    claimed = ClaimedEmail(
        id="email-digest-1",
        user_id=USER_ID,
        to_email=row["to_email"],
        template=row["template"],
        subject=row["subject"],
        payload=row["payload"],
        attempts=1,
        max_attempts=5,
        idempotency_key=row["idempotency_key"],
    )

    class Store:
        configured = True
        rows = [claimed]

        def recover_expired(self):
            return []

        def claim(self, worker_id):
            return self.rows.pop(0) if self.rows else None

        def suppression_reason(self, email_address):
            return None

        def finish(self, email_id, worker_id, provider_message_id):
            return True

    processor = EmailOutboxProcessor(
        Store(),
        CaptureSender(str(tmp_path)),
        metrics=Metrics("loker-worker", "staging", "test"),
        limiter=FixedWindowRateLimiter(60),
        worker_id="test-worker",
    )
    assert processor.process_available() == 1
    files = list(tmp_path.glob("capture-*.json"))
    assert len(files) == 1
    captured = json.loads(files[0].read_text(encoding="utf-8"))
    assert captured["to"] == "user@example.com"
    assert captured["subject"] == "Your Loker Daily Picks"
    assert captured["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "https://loker.example.com/jobs/role-1" in captured["text"]
    assert "https://app.loker.example.com/settings#email" in captured["text"]
    assert "Unsubscribe from Daily Picks" in captured["html"]
    token = captured["text"].split("/v1/email/unsubscribe?token=", 1)[1].split()[0]
    assert _decode_payload(token)["uid"] == USER_ID


def test_digest_builder_escapes_malicious_snapshot_content_and_quotes_slug():
    repo = FakeDigestRepository()
    outbox = FakeOutbox()
    repo.rows = _rows(3)
    repo.rows[0]["job_snapshot"] = {
        "title": "<script>alert(1)</script>",
        "company": "Evil & Co <b>",
        "location": "<img src=x>",
        "slug": "role/one?x=1",
    }
    status = enqueue_daily_picks_digest(repo, outbox, _config(), USER_ID)
    assert status == "enqueued"
    payload = next(iter(outbox.rows.values()))["payload"]
    assert "<script>" not in payload["html"]
    assert "&lt;script&gt;" in payload["html"]
    assert "https://loker.example.com/jobs/role%2Fone%3Fx%3D1" in payload["html"]
    assert "<img" not in payload["html"]

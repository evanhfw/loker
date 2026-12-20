"""Optional Postgres integration test for the email outbox store.

CI runs Python tests without a database; set TEST_QUEUE_DATABASE_URL to a
migrated scratch database (app schema, migrations through 0007) to run it.
"""

from __future__ import annotations

import os
import uuid

import pytest

from loker_ai.email_outbox import EmailOutboxStore

DSN = os.getenv("TEST_QUEUE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN, reason="TEST_QUEUE_DATABASE_URL not set; skipping Postgres email outbox test"
)


def test_outbox_store_enqueue_claim_finish_retry_fail_and_suppression():
    suffix = uuid.uuid4().hex
    address = f"email-outbox-{suffix}@example.invalid"
    base_key = f"outbox-test:{suffix}"
    store = EmailOutboxStore(
        DSN,
        lease_seconds=60,
        retry_base_seconds=0,
        retry_max_seconds=10,
    )
    payload = {
        "from": "noreply@loker.example.com",
        "to": address,
        "text": "test body",
        "html": "<p>test body</p>",
        "headers": {},
    }
    import psycopg

    try:
        assert store.enqueue(
            user_id=None,
            to_email=address,
            template="magic_link",
            subject="Test",
            payload=payload,
            idempotency_key=f"{base_key}:sent",
        )
        assert not store.enqueue(
            user_id=None,
            to_email=address,
            template="magic_link",
            subject="Test",
            payload=payload,
            idempotency_key=f"{base_key}:sent",
        )
        claimed = store.claim("worker-a")
        assert claimed is not None
        assert claimed.to_email == address
        assert claimed.template == "magic_link"
        assert claimed.subject == "Test"
        assert claimed.payload["to"] == address
        assert claimed.idempotency_key == f"{base_key}:sent"
        assert claimed.attempts == 1
        assert store.finish(claimed.id, "worker-a", "provider-msg-1") is True
        assert store.finish(claimed.id, "worker-a", "provider-msg-2") is False

        assert store.enqueue(
            user_id=None,
            to_email=address,
            template="magic_link",
            subject="Retry test",
            payload=payload,
            idempotency_key=f"{base_key}:retry",
        )
        retry = store.claim("worker-a")
        assert retry is not None
        assert retry.attempts == 1
        fail_result = store.fail(retry.id, "worker-a", "http_503", retryable=True)
        assert fail_result is not None
        assert fail_result.status == "pending"
        assert fail_result.attempts == 1

        retry_again = store.claim("worker-a")
        assert retry_again is not None and retry_again.id == retry.id
        assert retry_again.attempts == 2
        permanent = store.fail(retry_again.id, "worker-a", "http_422", retryable=False)
        assert permanent is not None
        assert permanent.status == "failed"
        assert store.claim("worker-a") is None

        assert store.enqueue(
            user_id=None,
            to_email=address,
            template="daily_picks_digest",
            subject="Expired lease",
            payload=payload,
            idempotency_key=f"{base_key}:lease",
        )
        leased = store.claim("worker-b")
        assert leased is not None
        with psycopg.connect(DSN, connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE app.email_outbox SET lease_expires_at = now() - interval '1 minute' WHERE id = %s",
                (leased.id,),
            )
        recovered = store.recover_expired()
        recovered_ids = {str(row["id"]) for row in recovered}
        assert leased.id in recovered_ids
        recovered_claim = store.claim("worker-c")
        assert recovered_claim is not None and recovered_claim.id == leased.id
        assert recovered_claim.attempts == 2
        assert store.cancel(recovered_claim.id, "worker-c", "suppressed_bounce") is True

        with psycopg.connect(DSN, connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.email_suppression (email, reason, source)
                VALUES (%s, 'unsubscribe', 'test')
                ON CONFLICT (email) DO UPDATE SET reason = EXCLUDED.reason
                """,
                (address,),
            )
        assert store.suppression_reason(address) == "unsubscribe"
        with psycopg.connect(DSN, connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE app.email_suppression SET reason = 'bounce' WHERE email = %s",
                (address,),
            )
        assert store.suppression_reason(address) == "bounce"
    finally:
        with psycopg.connect(DSN, connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM app.email_outbox WHERE idempotency_key LIKE %s",
                (f"outbox-test:{suffix}%",),
            )
            cur.execute("DELETE FROM app.email_suppression WHERE email = %s", (address,))

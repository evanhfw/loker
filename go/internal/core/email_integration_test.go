package core

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/evanhfw/loker/go/internal/email"
)

func TestEmailOutboxSenderDedupesAndPersistsPayload(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice-email@example.test")
	ctx := context.Background()
	sender := email.NewOutboxSender(env.db, "noreply@loker.example.com")
	msg := email.Message{
		To:             "alice-email@example.test",
		Subject:        "Your Loker sign-in link",
		Text:           "Sign in to Loker: https://app.loker.example.com/?token=abc",
		HTML:           `<p><a href="https://app.loker.example.com/?token=abc">Sign in</a></p>`,
		Template:       email.TemplateMagicLink,
		UserID:         alice.ID,
		IdempotencyKey: "magic_link:test-hash-1",
	}
	if err := sender.Send(ctx, msg); err != nil {
		t.Fatalf("Send: %v", err)
	}
	if err := sender.Send(ctx, msg); err != nil {
		t.Fatalf("duplicate Send: %v", err)
	}
	var (
		count    int
		to       string
		template string
		subject  string
		payload  string
		status   string
	)
	if err := env.db.QueryRowContext(ctx, `
		SELECT count(*) OVER (), to_email, template, subject, payload::text, status
		FROM app.email_outbox WHERE idempotency_key = $1`,
		"magic_link:test-hash-1",
	).Scan(&count, &to, &template, &subject, &payload, &status); err != nil {
		t.Fatalf("query outbox: %v", err)
	}
	if count != 1 || to != "alice-email@example.test" || template != email.TemplateMagicLink ||
		subject != "Your Loker sign-in link" || status != "pending" {
		t.Fatalf("unexpected outbox row: count=%d to=%q template=%q subject=%q status=%q",
			count, to, template, subject, status)
	}
	var decoded map[string]any
	if err := json.Unmarshal([]byte(payload), &decoded); err != nil {
		t.Fatalf("decode payload: %v", err)
	}
	if decoded["from"] != "noreply@loker.example.com" || decoded["to"] != "alice-email@example.test" ||
		!strings.Contains(decoded["text"].(string), "Sign in to Loker") ||
		!strings.Contains(decoded["html"].(string), "Sign in") {
		t.Fatalf("unexpected payload: %s", payload)
	}
	if _, err := env.db.ExecContext(ctx,
		`DELETE FROM app.email_outbox WHERE idempotency_key = $1`, "magic_link:test-hash-1"); err != nil {
		t.Fatalf("cleanup outbox: %v", err)
	}
}

func TestUnsubscribeStoreAndSuppressionIntegration(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("unsubscribe-email@example.test")
	ctx := context.Background()
	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)

	if err := email.NewUnsubscribeStore(env.db).UnsubscribeDigest(ctx, alice.ID, now); err != nil {
		t.Fatalf("UnsubscribeDigest: %v", err)
	}
	var cadence string
	if err := env.db.QueryRowContext(ctx,
		`SELECT daily_picks_cadence FROM app.job_preference WHERE user_id = $1::uuid`, alice.ID,
	).Scan(&cadence); err != nil || cadence != "off" {
		t.Fatalf("cadence = %q err=%v", cadence, err)
	}
	var reason string
	if err := env.db.QueryRowContext(ctx,
		`SELECT reason FROM app.email_suppression WHERE email = 'unsubscribe-email@example.test'`,
	).Scan(&reason); err != nil || reason != "unsubscribe" {
		t.Fatalf("suppression reason = %q err=%v", reason, err)
	}

	// Re-enabling digest preference clears the digest-only unsubscribe suppression.
	prefsRec := env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{
		"version":             1,
		"daily_picks_cadence": "daily",
	})
	if prefsRec.Code != http.StatusOK {
		t.Fatalf("patch preferences status=%d body=%s", prefsRec.Code, prefsRec.Body.String())
	}
	var remaining int
	if err := env.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.email_suppression WHERE email = 'unsubscribe-email@example.test'`,
	).Scan(&remaining); err != nil || remaining != 0 {
		t.Fatalf("suppression after re-enable = %d err=%v", remaining, err)
	}

	if err := email.NewPostgresSuppressionStore(env.db).RecordSuppression(
		ctx, "Bounced@Example.test", "bounce", "resend_webhook", "em_test_1",
	); err != nil {
		t.Fatalf("RecordSuppression bounce: %v", err)
	}
	if err := email.NewPostgresSuppressionStore(env.db).RecordSuppression(
		ctx, "bounced@example.test", "complaint", "resend_webhook", "em_test_1",
	); err != nil {
		t.Fatalf("RecordSuppression complaint: %v", err)
	}
	if err := env.db.QueryRowContext(ctx,
		`SELECT reason FROM app.email_suppression WHERE email = 'bounced@example.test'`,
	).Scan(&reason); err != nil || reason != "complaint" {
		t.Fatalf("overridden suppression reason = %q err=%v", reason, err)
	}
	if _, err := env.db.ExecContext(ctx,
		`DELETE FROM app.email_suppression WHERE email IN ('bounced@example.test', 'unsubscribe-email@example.test')`); err != nil {
		t.Fatalf("cleanup suppression: %v", err)
	}
}

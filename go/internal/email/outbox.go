package email

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

type outboxPayload struct {
	From    string            `json:"from"`
	To      string            `json:"to"`
	Text    string            `json:"text"`
	HTML    string            `json:"html"`
	ReplyTo string            `json:"reply_to,omitempty"`
	Headers map[string]string `json:"headers,omitempty"`
}

// OutboxExecutor is satisfied by *sql.DB and *sql.Tx.
type OutboxExecutor interface {
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
}

// OutboxSender enqueues rendered mail into app.email_outbox. The Python
// worker claims rows, applies provider/test-mode policy and retries with
// backoff. Idempotency keys deduplicate both inserts and provider sends.
type OutboxSender struct {
	db   *sql.DB
	from string
}

// NewOutboxSender returns a sender writing to app.email_outbox.
func NewOutboxSender(db *sql.DB, defaultFrom string) *OutboxSender {
	return &OutboxSender{db: db, from: strings.TrimSpace(defaultFrom)}
}

// Send inserts one pending outbox row. Duplicate idempotency keys are no-ops.
func (s *OutboxSender) Send(ctx context.Context, msg Message) error {
	if s == nil {
		return errors.New("email outbox is not configured")
	}
	return Enqueue(ctx, s.db, s.from, msg)
}

// Enqueue validates and inserts one rendered message into app.email_outbox
// using the supplied executor/tx. Duplicate idempotency keys are no-ops unless
// msg.Reschedule is set and the existing row is canceled or failed.
func Enqueue(ctx context.Context, exec OutboxExecutor, defaultFrom string, msg Message) error {
	if exec == nil {
		return errors.New("email outbox is not configured")
	}
	from := strings.TrimSpace(msg.From)
	if from == "" {
		from = strings.TrimSpace(defaultFrom)
	}
	to := strings.TrimSpace(msg.To)
	subject := strings.TrimSpace(msg.Subject)
	if from == "" || to == "" || subject == "" {
		return errors.New("email requires from, to, and subject")
	}
	if hasHeaderControl(from) || hasHeaderControl(to) || hasHeaderControl(subject) ||
		hasHeaderControl(msg.ReplyTo) {
		return errors.New("email header contains invalid characters")
	}
	for name, value := range msg.Headers {
		if strings.TrimSpace(name) == "" || hasHeaderControl(name) || hasHeaderControl(value) {
			return errors.New("email header contains invalid characters")
		}
	}
	templateName := strings.TrimSpace(msg.Template)
	if templateName == "" {
		templateName = "transactional"
	}
	key := strings.TrimSpace(msg.IdempotencyKey)
	if key == "" {
		key = defaultIdempotencyKey(msg, from, to, subject, templateName)
	}
	if hasHeaderControl(key) {
		return errors.New("email idempotency key contains invalid characters")
	}

	payload, err := json.Marshal(outboxPayload{
		From:    from,
		To:      to,
		Text:    msg.Text,
		HTML:    msg.HTML,
		ReplyTo: msg.ReplyTo,
		Headers: msg.Headers,
	})
	if err != nil {
		return fmt.Errorf("marshal email payload: %w", err)
	}
	var scheduledAt any
	if msg.ScheduledAt != nil {
		scheduledAt = msg.ScheduledAt.UTC()
	}
	_, err = exec.ExecContext(ctx, `
		INSERT INTO app.email_outbox (
			user_id, to_email, template, subject, payload, idempotency_key,
			status, scheduled_at
		) VALUES (
			NULLIF($1, '')::uuid, $2, $3, $4, $5::jsonb, $6,
			'pending', COALESCE($7::timestamptz, now())
		)
		ON CONFLICT (idempotency_key) WHERE idempotency_key IS NOT NULL DO UPDATE
		SET status = 'pending',
		    scheduled_at = EXCLUDED.scheduled_at,
		    attempts = 0,
		    last_error = NULL,
		    provider_message_id = NULL,
		    sent_at = NULL,
		    locked_by = NULL,
		    locked_at = NULL,
		    lease_expires_at = NULL,
		    updated_at = now()
		WHERE $8::boolean
		  AND app.email_outbox.status IN ('canceled', 'failed')`,
		strings.TrimSpace(msg.UserID), strings.ToLower(to), templateName, subject,
		string(payload), key, scheduledAt, msg.Reschedule,
	)
	if err != nil {
		return fmt.Errorf("enqueue email: %w", err)
	}
	return nil
}

func defaultIdempotencyKey(msg Message, from, to, subject, templateName string) string {
	h := sha256.New()
	for _, part := range []string{templateName, from, strings.ToLower(to), subject, msg.Text, msg.HTML} {
		_, _ = h.Write([]byte(part))
		_, _ = h.Write([]byte{0})
	}
	return "auto:" + hex.EncodeToString(h.Sum(nil))
}

func hasHeaderControl(value string) bool {
	return strings.ContainsAny(value, "\r\n\x00")
}

package email

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"database/sql"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// SuppressionStore records bounce/complaint suppression and outbox failures.
type SuppressionStore interface {
	RecordSuppression(ctx context.Context, address, reason, source, providerMessageID string) error
}

// PostgresSuppressionStore implements SuppressionStore on the app database.
type PostgresSuppressionStore struct {
	db *sql.DB
}

// NewPostgresSuppressionStore wraps db.
func NewPostgresSuppressionStore(db *sql.DB) *PostgresSuppressionStore {
	return &PostgresSuppressionStore{db: db}
}

// RecordSuppression upserts the address suppression and marks the matching
// sent outbox row failed for visibility.
func (s *PostgresSuppressionStore) RecordSuppression(ctx context.Context, address, reason, source, providerMessageID string) error {
	if s == nil || s.db == nil {
		return errors.New("suppression store is not configured")
	}
	if reason != "bounce" && reason != "complaint" && reason != "unsubscribe" && reason != "manual" {
		return errors.New("invalid suppression reason")
	}
	address = normalizeAddress(address)
	if address == "" {
		return errors.New("invalid suppression address")
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.email_suppression (email, reason, source)
		VALUES ($1, $2, $3)
		ON CONFLICT (email) DO UPDATE
		SET reason = EXCLUDED.reason,
		    source = EXCLUDED.source,
		    updated_at = now()`, address, reason, truncateText(source, 100)); err != nil {
		return err
	}
	if providerMessageID != "" && (reason == "bounce" || reason == "complaint") {
		if _, err := tx.ExecContext(ctx, `
			UPDATE app.email_outbox
			SET status = 'failed',
			    last_error = $2,
			    updated_at = now()
			WHERE provider_message_id = $1 AND status = 'sent'`,
			providerMessageID, reason); err != nil {
			return err
		}
	}
	return tx.Commit()
}

// ResendWebhookHandler verifies Resend/Svix signatures and records
// bounce/complaint suppression. Secrets and recipient addresses are never logged.
type ResendWebhookHandler struct {
	WebhookSecret string
	Store         SuppressionStore
	Logger        *slog.Logger
	Now           func() time.Time
}

type resendEvent struct {
	Type string          `json:"type"`
	Data json.RawMessage `json:"data"`
}

type resendEventData struct {
	EmailID   string          `json:"email_id"`
	To        json.RawMessage `json:"to"`
	Recipient string          `json:"recipient"`
}

// RegisterRoutes adds POST /v1/email/providers/resend/webhook.
func (h *ResendWebhookHandler) RegisterRoutes(mux *http.ServeMux) {
	mux.HandleFunc("POST /v1/email/providers/resend/webhook", h.handle)
}

func (h *ResendWebhookHandler) handle(w http.ResponseWriter, r *http.Request) {
	if h.Store == nil || strings.TrimSpace(h.WebhookSecret) == "" {
		writeEmailJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "webhook unavailable"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	body := make([]byte, 0, 4096)
	buf := make([]byte, 4096)
	for {
		n, err := r.Body.Read(buf)
		body = append(body, buf[:n]...)
		if err != nil {
			break
		}
		if len(body) > 64<<10 {
			writeEmailJSON(w, http.StatusRequestEntityTooLarge, map[string]string{"error": "payload too large"})
			return
		}
	}
	now := time.Now()
	if h.Now != nil {
		now = h.Now()
	}
	if err := verifySvixSignature(h.WebhookSecret, r.Header, body, now); err != nil {
		writeEmailJSON(w, http.StatusUnauthorized, map[string]string{"error": "invalid signature"})
		return
	}
	var event resendEvent
	if err := json.Unmarshal(body, &event); err != nil {
		writeEmailJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid payload"})
		return
	}
	reason := ""
	switch event.Type {
	case "email.bounced":
		reason = "bounce"
	case "email.complained":
		reason = "complaint"
	default:
		writeEmailJSON(w, http.StatusOK, map[string]bool{"received": true})
		return
	}
	var data resendEventData
	if err := json.Unmarshal(event.Data, &data); err != nil {
		writeEmailJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid payload"})
		return
	}
	recipients := parseRecipients(data)
	if len(recipients) == 0 {
		writeEmailJSON(w, http.StatusOK, map[string]bool{"received": true})
		return
	}
	for _, recipient := range recipients {
		if err := h.Store.RecordSuppression(r.Context(), recipient, reason, "resend_webhook", data.EmailID); err != nil {
			if h.Logger != nil {
				h.Logger.ErrorContext(r.Context(), "email suppression update failed",
					"template", "provider_webhook", "error_type", fmt.Sprintf("%T", err))
			}
			writeEmailJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not record event"})
			return
		}
	}
	if h.Logger != nil {
		h.Logger.InfoContext(r.Context(), "email provider event processed",
			"event_type", event.Type, "template", "provider_webhook",
			"recipient_count", len(recipients))
	}
	writeEmailJSON(w, http.StatusOK, map[string]bool{"received": true})
}

func parseRecipients(data resendEventData) []string {
	out := make([]string, 0, 1)
	add := func(raw string) {
		if address := normalizeAddress(raw); address != "" {
			out = append(out, address)
		}
	}
	if len(data.To) > 0 {
		var single string
		if err := json.Unmarshal(data.To, &single); err == nil {
			add(single)
		} else {
			var many []string
			if err := json.Unmarshal(data.To, &many); err == nil {
				for _, value := range many {
					add(value)
				}
			}
		}
	}
	add(data.Recipient)
	return out
}

// verifySvixSignature validates Resend/Svix webhook headers:
// v1 = base64(HMAC-SHA256(secret, "<svix-id>.<svix-timestamp>.<body>")).
func verifySvixSignature(secret string, headers http.Header, body []byte, now time.Time) error {
	id := strings.TrimSpace(headers.Get("svix-id"))
	timestampRaw := strings.TrimSpace(headers.Get("svix-timestamp"))
	signatures := strings.TrimSpace(headers.Get("svix-signature"))
	if id == "" || timestampRaw == "" || signatures == "" {
		return errors.New("missing webhook signature headers")
	}
	timestamp, err := strconv.ParseInt(timestampRaw, 10, 64)
	if err != nil {
		return errors.New("invalid webhook timestamp")
	}
	skew := now.Unix() - timestamp
	if skew < 0 {
		skew = -skew
	}
	if skew > 300 {
		return errors.New("webhook timestamp outside tolerance")
	}
	keyText := strings.TrimPrefix(secret, "whsec_")
	key, err := base64.StdEncoding.DecodeString(keyText)
	if err != nil || len(key) == 0 {
		return errors.New("invalid webhook secret")
	}
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(id + "." + timestampRaw + "."))
	_, _ = mac.Write(body)
	expected := base64.StdEncoding.EncodeToString(mac.Sum(nil))
	for _, field := range strings.Fields(signatures) {
		for _, candidate := range strings.Split(field, ",") {
			if hmac.Equal([]byte(candidate), []byte(expected)) {
				return nil
			}
		}
	}
	return errors.New("webhook signature mismatch")
}

func normalizeAddress(raw string) string {
	address := strings.ToLower(strings.TrimSpace(raw))
	if address == "" || len(address) > 254 || strings.ContainsAny(address, " \t\r\n<>\"'\\,;:()") {
		return ""
	}
	if strings.Count(address, "@") != 1 {
		return ""
	}
	parts := strings.SplitN(address, "@", 2)
	if parts[0] == "" || parts[1] == "" || !strings.Contains(parts[1], ".") {
		return ""
	}
	return address
}

func truncateText(value string, max int) string {
	if len(value) <= max {
		return value
	}
	return value[:max]
}

func writeEmailJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

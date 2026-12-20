package email

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"html/template"
	"log/slog"
	"net/http"
	"strings"
	"time"
)

// DigestUnsubscriber disables digest delivery for a user id.
type DigestUnsubscriber interface {
	UnsubscribeDigest(ctx context.Context, userID string, now time.Time) error
}

// UnsubscribeStore implements DigestUnsubscriber on the app database.
type UnsubscribeStore struct {
	db *sql.DB
}

// NewUnsubscribeStore wraps db.
func NewUnsubscribeStore(db *sql.DB) *UnsubscribeStore {
	return &UnsubscribeStore{db: db}
}

// UnsubscribeDigest sets daily_picks_cadence='off' and records a digest-only
// suppression row. Bounce/complaint suppression reasons take precedence.
func (s *UnsubscribeStore) UnsubscribeDigest(ctx context.Context, userID string, now time.Time) error {
	if s == nil || s.db == nil {
		return errors.New("unsubscribe store is not configured")
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()

	var email string
	if err := tx.QueryRowContext(ctx,
		`SELECT email FROM app.users WHERE id = $1::uuid`, userID,
	).Scan(&email); err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return ErrInvalidUnsubscribeToken
		}
		return err
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.job_preference (user_id, daily_picks_cadence)
		VALUES ($1::uuid, 'off')
		ON CONFLICT (user_id) DO UPDATE
		SET daily_picks_cadence = 'off', updated_at = now()`, userID); err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.email_suppression (email, reason, source, user_id)
		VALUES ($1, 'unsubscribe', 'unsubscribe_link', $2::uuid)
		ON CONFLICT (email) DO UPDATE
		SET reason = CASE
			  WHEN app.email_suppression.reason IN ('bounce', 'complaint', 'manual')
			    THEN app.email_suppression.reason
			  ELSE 'unsubscribe'
			END,
			user_id = COALESCE(app.email_suppression.user_id, EXCLUDED.user_id),
			updated_at = now()`, strings.ToLower(strings.TrimSpace(email)), userID); err != nil {
		return err
	}
	return tx.Commit()
}

// UnsubscribeHandler serves no-login digest unsubscribe links.
type UnsubscribeHandler struct {
	SigningSecret string
	Store         DigestUnsubscriber
	Logger        *slog.Logger
	Now           func() time.Time
}

var unsubscribePage = template.Must(template.New("unsubscribe").Parse(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{{.Title}} · Loker</title></head>
<body>
<h1>{{.Title}}</h1>
<p>{{.Message}}</p>
{{if .ShowForm}}<form method="post"><button type="submit">Unsubscribe from Daily Picks emails</button></form>{{end}}
</body></html>`))

// RegisterRoutes adds GET/POST /v1/email/unsubscribe.
func (h *UnsubscribeHandler) RegisterRoutes(mux *http.ServeMux) {
	mux.HandleFunc("GET /v1/email/unsubscribe", h.handleGet)
	mux.HandleFunc("POST /v1/email/unsubscribe", h.handlePost)
}

func (h *UnsubscribeHandler) handleGet(w http.ResponseWriter, r *http.Request) {
	if h.Store == nil || strings.TrimSpace(h.SigningSecret) == "" {
		h.render(w, http.StatusServiceUnavailable, "Unavailable", "Email preferences are not configured.", false)
		return
	}
	if _, err := VerifyUnsubscribeToken(h.SigningSecret, r.URL.Query().Get("token"), h.now()); err != nil {
		h.render(w, http.StatusBadRequest, "Invalid link", "This unsubscribe link is invalid or has expired.", false)
		return
	}
	h.render(w, http.StatusOK, "Unsubscribe from Daily Picks",
		"Confirm below to stop Daily Picks digest emails. You can re-enable them in Loker settings.", true)
}

func (h *UnsubscribeHandler) handlePost(w http.ResponseWriter, r *http.Request) {
	if h.Store == nil || strings.TrimSpace(h.SigningSecret) == "" {
		h.render(w, http.StatusServiceUnavailable, "Unavailable", "Email preferences are not configured.", false)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 4<<10)
	claims, err := VerifyUnsubscribeToken(h.SigningSecret, r.URL.Query().Get("token"), h.now())
	if err != nil {
		h.render(w, http.StatusBadRequest, "Invalid link", "This unsubscribe link is invalid or has expired.", false)
		return
	}
	if err := h.Store.UnsubscribeDigest(r.Context(), claims.UID, h.now()); err != nil {
		if errors.Is(err, ErrInvalidUnsubscribeToken) {
			h.render(w, http.StatusBadRequest, "Invalid link", "This unsubscribe link is invalid or has expired.", false)
			return
		}
		if h.Logger != nil {
			h.Logger.ErrorContext(r.Context(), "digest unsubscribe failed",
				"template", TemplateDailyPicksDigest, "error_type", errorType(err))
		}
		h.render(w, http.StatusInternalServerError, "Unavailable", "Could not update email preferences right now.", false)
		return
	}
	if h.Logger != nil {
		h.Logger.InfoContext(r.Context(), "digest unsubscribe applied",
			"template", TemplateDailyPicksDigest, "outcome", "unsubscribed")
	}
	h.render(w, http.StatusOK, "Unsubscribed from Daily Picks",
		"You will no longer receive Daily Picks digest emails. You can re-enable them in Loker settings.", false)
}

func (h *UnsubscribeHandler) now() time.Time {
	if h.Now != nil {
		return h.Now()
	}
	return time.Now()
}

func (h *UnsubscribeHandler) render(w http.ResponseWriter, status int, title, message string, showForm bool) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.WriteHeader(status)
	_ = unsubscribePage.Execute(w, struct {
		Title    string
		Message  string
		ShowForm bool
	}{Title: title, Message: message, ShowForm: showForm})
}

func errorType(err error) string {
	if err == nil {
		return ""
	}
	// Keep logs free of driver/SQL detail; only the Go type name is recorded.
	return fmt.Sprintf("%T", err)
}

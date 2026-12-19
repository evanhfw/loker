package core

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/email"
)

// insertApplicationEvent appends one immutable timeline entry.
func (s *Store) insertApplicationEvent(
	ctx context.Context,
	q queryer,
	userID, appID, kind string,
	fromStage, toStage, note *string,
	metadata map[string]any,
) error {
	meta := "{}"
	if len(metadata) > 0 {
		raw, err := json.Marshal(metadata)
		if err != nil {
			return err
		}
		meta = string(raw)
	}
	_, err := q.ExecContext(ctx, `
		INSERT INTO app.application_event (
			application_id, user_id, kind, from_stage, to_stage, note, metadata
		) VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7::jsonb)`,
		appID, userID, kind, nullableString(fromStage), nullableString(toStage),
		nullableString(note), meta)
	return err
}

// ListApplicationEvents returns one owned application's timeline, newest first.
func (s *Store) ListApplicationEvents(ctx context.Context, userID, appID string, limit, offset int) ([]ApplicationEvent, int, error) {
	var owned int
	err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.application
		WHERE id = $1::uuid AND user_id = $2::uuid`, appID, userID).Scan(&owned)
	if err != nil {
		return nil, 0, err
	}
	if owned == 0 {
		return nil, 0, ErrNotFound
	}
	var total int
	if err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.application_event
		WHERE application_id = $1::uuid AND user_id = $2::uuid`, appID, userID).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+applicationEventColumns+`
		FROM app.application_event
		WHERE application_id = $1::uuid AND user_id = $2::uuid
		ORDER BY created_at DESC, id DESC
		LIMIT $3 OFFSET $4`, appID, userID, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	events := make([]ApplicationEvent, 0)
	for rows.Next() {
		event, err := scanApplicationEvent(rows)
		if err != nil {
			return nil, 0, err
		}
		events = append(events, event)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return events, total, nil
}

// GetTailoredResume returns one owned tailored resume.
func (s *Store) GetTailoredResume(ctx context.Context, userID, id string) (TailoredResume, error) {
	r, err := scanTailoredResume(s.db.QueryRowContext(ctx,
		`SELECT `+tailoredResumeColumns+` FROM app.tailored_resume
		 WHERE id = $1::uuid AND user_id = $2::uuid`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, ErrNotFound
	}
	return r, err
}

// GetCoverLetter returns one owned cover letter.
func (s *Store) GetCoverLetter(ctx context.Context, userID, id string) (CoverLetter, error) {
	c, err := scanCoverLetter(s.db.QueryRowContext(ctx,
		`SELECT `+coverLetterColumns+` FROM app.cover_letter
		 WHERE id = $1::uuid AND user_id = $2::uuid`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	return c, err
}

func (s *Store) reminderNow() time.Time {
	if s.now != nil {
		return s.now().UTC()
	}
	return time.Now().UTC()
}

func (s *Store) reminderBaseURL() string {
	if base := strings.TrimRight(strings.TrimSpace(s.baseURL), "/"); base != "" {
		return base
	}
	return "https://app.loker.example.com"
}

func (s *Store) cancelAppRemindersTx(
	ctx context.Context,
	q queryer,
	userID, appID, reason, keepKey string,
) error {
	var keep any
	if keepKey != "" {
		keep = keepKey
	}
	_, err := q.ExecContext(ctx, `
		UPDATE app.email_outbox
		SET status = 'canceled', last_error = $4, updated_at = now()
		WHERE user_id = $1::uuid
		  AND template = $2
		  AND status = 'pending'
		  AND idempotency_key LIKE 'application_reminder:' || $3::text || ':%'
		  AND idempotency_key IS DISTINCT FROM $5::text`,
		userID, email.TemplateApplicationReminder, appID, reason, keep)
	return err
}

func (s *Store) cancelUserRemindersTx(
	ctx context.Context,
	q queryer,
	userID, reason string,
) error {
	_, err := q.ExecContext(ctx, `
		UPDATE app.email_outbox
		SET status = 'canceled', last_error = $2, updated_at = now()
		WHERE user_id = $1::uuid
		  AND template = $3
		  AND status = 'pending'`,
		userID, reason, email.TemplateApplicationReminder)
	return err
}

// syncApplicationReminderTx schedules, reschedules, or cancels the single
// pending reminder for one application based on preferences and suppression.
func (s *Store) syncApplicationReminderTx(ctx context.Context, q queryer, userID, appID string) error {
	var (
		snapshotRaw    sql.NullString
		stage          string
		followUp       sql.NullTime
		userEmail      string
		userStatus     string
		deletedAt      sql.NullTime
		emailReminders bool
	)
	err := q.QueryRowContext(ctx, `
		SELECT a.job_snapshot::text, a.stage, a.next_follow_up_at,
		       u.email, u.status, u.deleted_at,
		       COALESCE(p.email_reminders, false)
		FROM app.application a
		JOIN app.users u ON u.id = a.user_id
		LEFT JOIN app.job_preference p ON p.user_id = a.user_id
		WHERE a.id = $1::uuid AND a.user_id = $2::uuid`, appID, userID,
	).Scan(&snapshotRaw, &stage, &followUp, &userEmail, &userStatus, &deletedAt, &emailReminders)
	if errors.Is(err, sql.ErrNoRows) {
		return s.cancelAppRemindersTx(ctx, q, userID, appID, "application_removed", "")
	}
	if err != nil {
		return err
	}

	eligible := userStatus == "active" && !deletedAt.Valid && emailReminders &&
		followUp.Valid && stage != "rejected" && stage != "withdrawn"
	var followUpAt time.Time
	if eligible {
		followUpAt = followUp.Time.UTC()
		now := s.reminderNow()
		if !followUpAt.After(now) {
			eligible = false
		}
	}
	if eligible {
		var one int
		err := q.QueryRowContext(ctx, `
			SELECT 1 FROM app.email_suppression
			WHERE email = lower(btrim($1))`, userEmail).Scan(&one)
		if err == nil {
			eligible = false
		} else if !errors.Is(err, sql.ErrNoRows) {
			return err
		}
	}
	if !eligible {
		return s.cancelAppRemindersTx(ctx, q, userID, appID, "reminder_ineligible", "")
	}

	var labels struct {
		Title   string `json:"title"`
		Company string `json:"company"`
	}
	if snapshotRaw.Valid && strings.TrimSpace(snapshotRaw.String) != "" {
		_ = json.Unmarshal([]byte(snapshotRaw.String), &labels)
	}
	base := s.reminderBaseURL()
	rendered, err := email.RenderApplicationReminder(email.ApplicationReminderData{
		JobTitle:       labels.Title,
		Company:        labels.Company,
		FollowUpAt:     followUpAt,
		TrackerURL:     base + "/tracker#application-" + appID,
		PreferencesURL: base + "/profile#email",
	})
	if err != nil {
		return err
	}
	key := fmt.Sprintf("application_reminder:%s:%d", appID, followUpAt.UnixNano())
	if err := s.cancelAppRemindersTx(ctx, q, userID, appID, "reminder_superseded", key); err != nil {
		return err
	}
	return email.Enqueue(ctx, q, s.emailFrom, email.Message{
		To:             userEmail,
		Subject:        rendered.Subject,
		Text:           rendered.Text,
		HTML:           rendered.HTML,
		Template:       email.TemplateApplicationReminder,
		UserID:         userID,
		IdempotencyKey: key,
		ScheduledAt:    &followUpAt,
		Reschedule:     true,
	})
}

// syncUserRemindersTx recalculates pending reminders for all user applications.
func (s *Store) syncUserRemindersTx(ctx context.Context, q *sql.Tx, userID string) error {
	rows, err := q.QueryContext(ctx, `
		SELECT id::text FROM app.application
		WHERE user_id = $1::uuid ORDER BY created_at ASC, id ASC`, userID)
	if err != nil {
		return err
	}
	ids := make([]string, 0)
	for rows.Next() {
		var id string
		if err := rows.Scan(&id); err != nil {
			rows.Close()
			return err
		}
		ids = append(ids, id)
	}
	if err := rows.Err(); err != nil {
		rows.Close()
		return err
	}
	rows.Close()
	for _, id := range ids {
		if err := s.syncApplicationReminderTx(ctx, q, userID, id); err != nil {
			return err
		}
	}
	return nil
}

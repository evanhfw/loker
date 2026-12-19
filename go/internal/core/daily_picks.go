package core

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/auth"
)

const (
	dailyPicksTimezone  = "Asia/Jakarta"
	dailyPickDateLayout = "2006-01-02"
)

// Indonesia WIB has no daylight saving; fixed zone avoids tzdata dependency in distroless images.
var wibZone = time.FixedZone("WIB", 7*60*60)

var dismissReasons = map[string]bool{
	"not_relevant":   true,
	"wrong_role":     true,
	"wrong_location": true,
	"wrong_level":    true,
	"other":          true,
}

const dailyPickColumns = `id::text, job_key, to_char(pick_date, 'YYYY-MM-DD'), rank,
	score::float8, reason, to_jsonb(matched_skills)::text, reason_details::text,
	status, dismissed_reason, job_snapshot::text, viewed_at, dismissed_at,
	expires_at, created_at, updated_at`

// DailyPickWhy holds the explainable "Why this pick" facets.
type DailyPickWhy struct {
	Skills   []string `json:"skills"`
	Role     *string  `json:"role,omitempty"`
	Location *string  `json:"location,omitempty"`
	Level    *string  `json:"level,omitempty"`
}

// DailyPick is one ranked Daily Picks card. Score stays internal to avoid
// presenting opaque match percentages.
type DailyPick struct {
	ID              string          `json:"id"`
	JobKey          int64           `json:"job_key"`
	PickDate        string          `json:"pick_date"`
	Rank            int             `json:"rank"`
	Score           *float64        `json:"-"`
	Reason          string          `json:"reason"`
	MatchedSkills   []string        `json:"matched_skills"`
	Why             DailyPickWhy    `json:"why"`
	Status          string          `json:"status"`
	DismissedReason *string         `json:"dismissed_reason"`
	JobSnapshot     json.RawMessage `json:"job_snapshot"`
	ViewedAt        *time.Time      `json:"viewed_at"`
	DismissedAt     *time.Time      `json:"dismissed_at"`
	ExpiresAt       time.Time       `json:"expires_at"`
	CreatedAt       time.Time       `json:"created_at"`
	UpdatedAt       time.Time       `json:"updated_at"`
}

// DailyPicksFeed is the today/yesterday feed envelope.
type DailyPicksFeed struct {
	PickDate        string      `json:"pick_date"`
	Timezone        string      `json:"timezone"`
	Items           []DailyPick `json:"items"`
	Total           int         `json:"total"`
	UnreviewedCount int         `json:"unreviewed_count"`
	Reviewed        bool        `json:"reviewed"`
}

func scanDailyPick(row rowScanner) (DailyPick, error) {
	var (
		p                              DailyPick
		score                          sql.NullFloat64
		reason, matched, details, snap sql.NullString
		dismissedReason                sql.NullString
		viewedAt, dismissedAt          sql.NullTime
	)
	if err := row.Scan(
		&p.ID, &p.JobKey, &p.PickDate, &p.Rank, &score, &reason,
		&matched, &details, &p.Status, &dismissedReason, &snap,
		&viewedAt, &dismissedAt, &p.ExpiresAt, &p.CreatedAt, &p.UpdatedAt,
	); err != nil {
		return DailyPick{}, err
	}
	if score.Valid {
		v := score.Float64
		p.Score = &v
	}
	if reason.Valid {
		p.Reason = reason.String
	}
	p.MatchedSkills = decodeStringList(matched)
	if p.MatchedSkills == nil {
		p.MatchedSkills = []string{}
	}
	if details.Valid && strings.TrimSpace(details.String) != "" {
		_ = json.Unmarshal([]byte(details.String), &p.Why)
	}
	if p.Why.Skills == nil {
		p.Why.Skills = []string{}
	}
	p.DismissedReason = strPtr(dismissedReason)
	p.JobSnapshot = decodeJSON(snap)
	p.ViewedAt = timePtr(viewedAt)
	p.DismissedAt = timePtr(dismissedAt)
	p.ExpiresAt = p.ExpiresAt.UTC()
	p.CreatedAt = p.CreatedAt.UTC()
	p.UpdatedAt = p.UpdatedAt.UTC()
	return p, nil
}

func dailyPickDate(now time.Time, offsetDays int) string {
	return now.In(wibZone).AddDate(0, 0, offsetDays).Format(dailyPickDateLayout)
}

func (s *Store) GetDailyPicks(ctx context.Context, userID, pickDate string, now time.Time) ([]DailyPick, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+dailyPickColumns+`
		FROM app.daily_pick
		WHERE user_id = $1::uuid
		  AND pick_date = $2::date
		  AND status <> 'dismissed'
		  AND expires_at > $3
		ORDER BY rank ASC, job_key ASC`, userID, pickDate, now.UTC())
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := make([]DailyPick, 0)
	for rows.Next() {
		p, err := scanDailyPick(rows)
		if err != nil {
			return nil, err
		}
		items = append(items, p)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return items, nil
}

// MarkDailyPickViewed marks one owned pick reviewed/read.
func (s *Store) MarkDailyPickViewed(ctx context.Context, userID, id string, now time.Time) (DailyPick, error) {
	p, err := scanDailyPick(s.db.QueryRowContext(ctx, `
		UPDATE app.daily_pick
		SET status = CASE WHEN status = 'new' THEN 'viewed' ELSE status END,
		    viewed_at = COALESCE(viewed_at, $3)
		WHERE id = $1::uuid
		  AND user_id = $2::uuid
		  AND status <> 'dismissed'
		  AND expires_at > $3
		RETURNING `+dailyPickColumns, id, userID, now.UTC()))
	if errors.Is(err, sql.ErrNoRows) {
		return DailyPick{}, ErrNotFound
	}
	return p, err
}

// MarkDailyPicksReviewed bulk-marks today's new picks reviewed for one user.
func (s *Store) MarkDailyPicksReviewed(ctx context.Context, userID, pickDate string, now time.Time) (int64, error) {
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.daily_pick
		SET status = 'viewed', viewed_at = COALESCE(viewed_at, $3)
		WHERE user_id = $1::uuid
		  AND pick_date = $2::date
		  AND status = 'new'
		  AND expires_at > $3`, userID, pickDate, now.UTC())
	if err != nil {
		return 0, err
	}
	return res.RowsAffected()
}

// DismissDailyPick records a reason chip and hides the job across future batches.
func (s *Store) DismissDailyPick(ctx context.Context, userID, id, reason string, now time.Time) (DailyPick, error) {
	p, err := scanDailyPick(s.db.QueryRowContext(ctx, `
		UPDATE app.daily_pick
		SET status = 'dismissed',
		    dismissed_reason = $3,
		    dismissed_at = COALESCE(dismissed_at, $4),
		    viewed_at = COALESCE(viewed_at, $4)
		WHERE id = $1::uuid
		  AND user_id = $2::uuid
		  AND status <> 'dismissed'
		  AND expires_at > $4
		RETURNING `+dailyPickColumns, id, userID, reason, now.UTC()))
	if !errors.Is(err, sql.ErrNoRows) {
		return p, err
	}
	// Idempotent dismissal: return the already-dismissed owned row if present.
	existing, getErr := scanDailyPick(s.db.QueryRowContext(ctx, `
		SELECT `+dailyPickColumns+`
		FROM app.daily_pick
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'dismissed'`, id, userID))
	if errors.Is(getErr, sql.ErrNoRows) {
		return DailyPick{}, ErrNotFound
	}
	return existing, getErr
}

// SaveDailyPick adds the pick's job to saved_job and marks the pick saved.
func (s *Store) SaveDailyPick(ctx context.Context, userID, id string, now time.Time) (DailyPick, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return DailyPick{}, err
	}
	defer func() { _ = tx.Rollback() }()
	p, err := scanDailyPick(tx.QueryRowContext(ctx, `
		SELECT `+dailyPickColumns+`
		FROM app.daily_pick
		WHERE id = $1::uuid
		  AND user_id = $2::uuid
		  AND status <> 'dismissed'
		  AND expires_at > $3
		FOR UPDATE`, id, userID, now.UTC()))
	if errors.Is(err, sql.ErrNoRows) {
		return DailyPick{}, ErrNotFound
	}
	if err != nil {
		return DailyPick{}, err
	}
	snapshot := string(p.JobSnapshot)
	if strings.TrimSpace(snapshot) == "" || snapshot == "null" {
		snapshot = "{}"
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.saved_job (user_id, job_key, job_snapshot)
		VALUES ($1::uuid, $2, $3::jsonb)
		ON CONFLICT (user_id, job_key) DO UPDATE
		SET job_snapshot = EXCLUDED.job_snapshot,
		    version = app.saved_job.version + 1
		WHERE app.saved_job.job_snapshot IS DISTINCT FROM EXCLUDED.job_snapshot`,
		userID, p.JobKey, snapshot); err != nil {
		return DailyPick{}, err
	}
	saved, err := scanDailyPick(tx.QueryRowContext(ctx, `
		UPDATE app.daily_pick
		SET status = CASE WHEN status IN ('new', 'viewed') THEN 'saved' ELSE status END,
		    viewed_at = COALESCE(viewed_at, $3)
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+dailyPickColumns, id, userID, now.UTC()))
	if err != nil {
		return DailyPick{}, err
	}
	if err := tx.Commit(); err != nil {
		return DailyPick{}, err
	}
	return saved, nil
}

func buildDailyPicksFeed(pickDate string, items []DailyPick) DailyPicksFeed {
	unreviewed := 0
	for i := range items {
		if items[i].Status == "new" {
			unreviewed++
		}
	}
	if items == nil {
		items = []DailyPick{}
	}
	return DailyPicksFeed{
		PickDate:        pickDate,
		Timezone:        dailyPicksTimezone,
		Items:           items,
		Total:           len(items),
		UnreviewedCount: unreviewed,
		Reviewed:        unreviewed == 0,
	}
}

func (h *Handler) handleGetDailyPicks(w http.ResponseWriter, r *http.Request, user auth.User) {
	h.writeDailyPicksFeed(w, r, user, 0)
}

func (h *Handler) handleGetYesterdayPicks(w http.ResponseWriter, r *http.Request, user auth.User) {
	h.writeDailyPicksFeed(w, r, user, -1)
}

func (h *Handler) writeDailyPicksFeed(w http.ResponseWriter, r *http.Request, user auth.User, offsetDays int) {
	now := h.now()
	date := dailyPickDate(now, offsetDays)
	items, err := h.store.GetDailyPicks(r.Context(), user.ID, date, now)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, buildDailyPicksFeed(date, items))
}

func (h *Handler) handleViewDailyPick(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	pick, err := h.store.MarkDailyPickViewed(r.Context(), user.ID, id, h.now())
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, pick)
}

func (h *Handler) handleReviewDailyPicks(w http.ResponseWriter, r *http.Request, user auth.User) {
	now := h.now()
	date := dailyPickDate(now, 0)
	if _, err := h.store.MarkDailyPicksReviewed(r.Context(), user.ID, date, now); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	items, err := h.store.GetDailyPicks(r.Context(), user.ID, date, now)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, buildDailyPicksFeed(date, items))
}

type dismissDailyPickInput struct {
	Reason string `json:"reason"`
}

func (h *Handler) handleDismissDailyPick(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in dismissDailyPickInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	reason := strings.ToLower(strings.TrimSpace(in.Reason))
	if !dismissReasons[reason] {
		writeError(w, http.StatusBadRequest, "reason is invalid")
		return
	}
	pick, err := h.store.DismissDailyPick(r.Context(), user.ID, id, reason, h.now())
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, pick)
}

func (h *Handler) handleSaveDailyPick(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	pick, err := h.store.SaveDailyPick(r.Context(), user.ID, id, h.now())
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, pick)
}

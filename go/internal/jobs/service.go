// Package jobs records public user close reports for ELT listings.
package jobs

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/hex"
	"errors"
	"os"
	"strings"
	"time"
)

const (
	// DefaultReportSalt matches loker_pipeline.freshness.DEFAULT_REPORT_SALT.
	DefaultReportSalt = "loker-close-report-v1"
	MinUniqueReports  = 2
	ReportThreshold   = 3 * 24 * time.Hour
)

var (
	ErrNotFound    = errors.New("job not found")
	ErrUnavailable = errors.New("job store unavailable")
)

// ReportResult describes an idempotent close report and threshold outcome.
type ReportResult struct {
	Reported     bool   `json:"reported"`
	Duplicate    bool   `json:"duplicate"`
	Reports      int    `json:"reports"`
	ThresholdMet bool   `json:"threshold_met"`
	Status       string `json:"status"`
	JobStatus    string `json:"job_status,omitempty"`
}

type JobRow struct {
	Status         string
	LastVerifiedAt *time.Time
	LastSeen       *time.Time
}

func (r JobRow) LastChecked() *time.Time {
	if r.LastVerifiedAt != nil {
		return r.LastVerifiedAt
	}
	return r.LastSeen
}

// Service writes close reports to the app DB and marks ELT jobs stale at threshold.
type Service struct {
	appDB *sql.DB
	eltDB *sql.DB
	now   func() time.Time
}

func New(appDB, eltDB *sql.DB) *Service {
	return &Service{appDB: appDB, eltDB: eltDB, now: time.Now}
}

func nullTimePtr(v sql.NullTime) *time.Time {
	if !v.Valid {
		return nil
	}
	t := v.Time
	return &t
}

// HashReporter returns an opaque SHA-256 reporter key; raw identity is never stored.
func HashReporter(identity string) string {
	identity = strings.TrimSpace(identity)
	salt := os.Getenv("LOKER_REPORT_HASH_SALT")
	if salt == "" {
		salt = DefaultReportSalt
	}
	sum := sha256.Sum256([]byte(salt + ":" + identity))
	return hex.EncodeToString(sum[:])
}

// ThresholdMet applies >=2 unique reports, or >=1 when last verified >3 days ago.
func ThresholdMet(reportCount int, lastVerified *time.Time, now time.Time) bool {
	if reportCount >= MinUniqueReports {
		return true
	}
	if reportCount < 1 {
		return false
	}
	if lastVerified == nil {
		return true
	}
	return lastVerified.Before(now.Add(-ReportThreshold))
}

func NormalizeReportReason(reason string) any {
	switch strings.TrimSpace(strings.ToLower(reason)) {
	case "closed", "expired", "not_found", "other":
		return strings.TrimSpace(strings.ToLower(reason))
	default:
		return nil
	}
}

func (s *Service) jobRow(ctx context.Context, jobKey int64) (JobRow, error) {
	if s.eltDB == nil {
		return JobRow{}, nil
	}
	var (
		row        JobRow
		lastVerify sql.NullTime
		lastSeen   sql.NullTime
	)
	err := s.eltDB.QueryRowContext(ctx,
		"SELECT status, last_verified_at, last_seen FROM silver.job WHERE job_key = $1",
		jobKey).Scan(&row.Status, &lastVerify, &lastSeen)
	if errors.Is(err, sql.ErrNoRows) {
		return row, ErrNotFound
	}
	if err != nil {
		return row, err
	}
	row.LastVerifiedAt = nullTimePtr(lastVerify)
	row.LastSeen = nullTimePtr(lastSeen)
	return row, nil
}

// ReportClosed records one idempotent report per reporter/job and marks stale at threshold.
func (s *Service) ReportClosed(ctx context.Context, jobKey int64, reporterIdentity, reason string) (ReportResult, error) {
	if s.appDB == nil {
		return ReportResult{}, ErrUnavailable
	}
	identity := strings.TrimSpace(reporterIdentity)
	if identity == "" {
		return ReportResult{}, errors.New("reporter identity is required")
	}
	reporterKey := HashReporter(identity)
	var row JobRow
	if s.eltDB != nil {
		var err error
		row, err = s.jobRow(ctx, jobKey)
		if err != nil {
			return ReportResult{}, err
		}
	}
	reasonVal := NormalizeReportReason(reason)

	res, err := s.appDB.ExecContext(ctx, `
		INSERT INTO app.close_report (job_key, reporter_key, reason, status)
		VALUES ($1, $2, $3, 'open')
		ON CONFLICT (job_key, reporter_key) WHERE reporter_key IS NOT NULL DO NOTHING`,
		jobKey, reporterKey, reasonVal)
	if err != nil {
		return ReportResult{}, err
	}
	inserted := false
	if n, err := res.RowsAffected(); err == nil && n > 0 {
		inserted = true
	}

	var reports int
	if err := s.appDB.QueryRowContext(ctx, `
		SELECT count(*) FROM app.close_report
		WHERE job_key = $1 AND status IN ('open', 'accepted')`, jobKey).Scan(&reports); err != nil {
		return ReportResult{}, err
	}

	now := s.now()
	met := ThresholdMet(reports, row.LastChecked(), now)
	status := "open"
	jobStatus := row.Status
	if s.eltDB == nil {
		status = "pending_elt"
		jobStatus = ""
	} else {
		if _, err := s.eltDB.ExecContext(ctx, `
			INSERT INTO ops.close_report (job_key, reporter_key, reason, status)
			VALUES ($1, $2, $3, 'open')
			ON CONFLICT (job_key, reporter_key) DO NOTHING`,
			jobKey, reporterKey, reasonVal); err != nil {
			return ReportResult{}, err
		}
		if met {
			if _, err := s.eltDB.ExecContext(ctx, `
				UPDATE silver.job
				SET status = 'stale', status_reason = 'user_report', last_checked_at = $2
				WHERE job_key = $1 AND status = 'active'`, jobKey, now); err != nil {
				return ReportResult{}, err
			}
			if _, err := s.eltDB.ExecContext(ctx, `
				UPDATE ops.close_report
				SET status = 'accepted', processed_at = $2, updated_at = $2
				WHERE job_key = $1 AND status = 'open'`, jobKey, now); err != nil {
				return ReportResult{}, err
			}
			if _, err := s.appDB.ExecContext(ctx, `
				UPDATE app.close_report
				SET status = 'accepted', updated_at = $2
				WHERE job_key = $1 AND status = 'open'`, jobKey, now); err != nil {
				return ReportResult{}, err
			}
			status = "queued"
			if row.Status == "" || row.Status == "active" {
				jobStatus = "stale"
			}
		}
	}
	return ReportResult{
		Reported:     inserted,
		Duplicate:    !inserted,
		Reports:      reports,
		ThresholdMet: met,
		Status:       status,
		JobStatus:    jobStatus,
	}, nil
}

package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/evanhfw/loker/go/internal/jobs"
)

// publicJob mirrors the documented gold.public_job contract. Raw JD text is
// intentionally absent and must never be selected into this struct.
type publicJob struct {
	JobKey          int64     `json:"job_key"`
	Slug            string    `json:"slug"`
	ClusterKey      string    `json:"cluster_key"`
	Title           string    `json:"title"`
	Company         string    `json:"company"`
	CompanyDomain   *string   `json:"company_domain"`
	CompanyLogoURL  *string   `json:"company_logo_url"`
	CompanyVerified bool      `json:"company_verified"`
	Location        string    `json:"location"`
	WorkArrangement string    `json:"work_arrangement"`
	EmploymentType  string    `json:"employment_type"`
	SalaryMin       *int64    `json:"salary_min"`
	SalaryMax       *int64    `json:"salary_max"`
	SalaryCurrency  *string   `json:"salary_currency"`
	SalaryDisplay   string    `json:"salary_display"`
	RoleFamily      *string   `json:"role_family"`
	Level           *string   `json:"level"`
	Summary         string    `json:"summary"`
	SkillTags       []string  `json:"skill_tags"`
	ApplyURL        string    `json:"apply_url"`
	Source          string    `json:"source"`
	Verified        bool      `json:"verified"`
	LastVerifiedAt  time.Time `json:"last_verified_at"`
	PostedAt        time.Time `json:"posted_at"`
}

const publicJobColumns = `
	job_key, slug, cluster_key, title, company, company_domain,
	company_logo_url, company_verified, location, work_arrangement,
	employment_type, salary_min, salary_max, salary_currency, salary_display,
	role_family, level, summary, skill_tags, apply_url, source, verified,
	last_verified_at, posted_at`

type publicJobStore interface {
	List(ctx context.Context, limit, offset int) ([]publicJob, error)
	Get(ctx context.Context, slug string) (*publicJob, error)
}

type closeReportStore interface {
	ReportClosed(ctx context.Context, slug, reporterIdentity, reason string) (jobs.ReportResult, error)
}

type closedJobStore interface {
	GetTombstone(ctx context.Context, slug string) (*jobTombstone, error)
}

type jobTombstone struct {
	JobKey         int64      `json:"job_key"`
	Slug           string     `json:"slug"`
	Status         string     `json:"status"`
	StatusReason   *string    `json:"status_reason,omitempty"`
	Title          string     `json:"title"`
	Company        string     `json:"company"`
	Location       string     `json:"location"`
	LastCheckedAt  *time.Time `json:"last_checked_at"`
	LastVerifiedAt *time.Time `json:"last_verified_at,omitempty"`
	ExpiresAt      *time.Time `json:"expires_at,omitempty"`
	ApplyDisabled  bool       `json:"apply_disabled"`
}

type pgJobStore struct {
	pool    *pgxpool.Pool
	eltDB   *sql.DB
	reports *jobs.Service
}

func scanPublicJob(row pgx.Row) (publicJob, error) {
	var (
		j                                                                publicJob
		companyDomain, companyLogoURL, salaryCurrency, roleFamily, level sql.NullString
		salaryMin, salaryMax                                             sql.NullInt64
		skillTags                                                        []string
	)
	err := row.Scan(
		&j.JobKey,
		&j.Slug,
		&j.ClusterKey,
		&j.Title,
		&j.Company,
		&companyDomain,
		&companyLogoURL,
		&j.CompanyVerified,
		&j.Location,
		&j.WorkArrangement,
		&j.EmploymentType,
		&salaryMin,
		&salaryMax,
		&salaryCurrency,
		&j.SalaryDisplay,
		&roleFamily,
		&level,
		&j.Summary,
		&skillTags,
		&j.ApplyURL,
		&j.Source,
		&j.Verified,
		&j.LastVerifiedAt,
		&j.PostedAt,
	)
	if err != nil {
		return publicJob{}, err
	}
	j.CompanyDomain = nullStringPtr(companyDomain)
	j.CompanyLogoURL = nullStringPtr(companyLogoURL)
	j.SalaryCurrency = nullStringPtr(salaryCurrency)
	j.RoleFamily = nullStringPtr(roleFamily)
	j.Level = nullStringPtr(level)
	j.SalaryMin = nullInt64Ptr(salaryMin)
	j.SalaryMax = nullInt64Ptr(salaryMax)
	if skillTags == nil {
		skillTags = []string{}
	}
	j.SkillTags = skillTags
	return j, nil
}

func nullStringPtr(v sql.NullString) *string {
	if !v.Valid {
		return nil
	}
	s := v.String
	return &s
}

func nullInt64Ptr(v sql.NullInt64) *int64 {
	if !v.Valid {
		return nil
	}
	n := v.Int64
	return &n
}

func (s *pgJobStore) List(ctx context.Context, limit, offset int) ([]publicJob, error) {
	rows, err := s.pool.Query(ctx,
		`select `+publicJobColumns+`
		 from gold.public_job
		 where verified
		 order by posted_at desc, last_verified_at desc, job_key desc
		 limit $1 offset $2`,
		limit, offset,
	)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	jobs := make([]publicJob, 0)
	for rows.Next() {
		j, err := scanPublicJob(rows)
		if err != nil {
			return nil, err
		}
		jobs = append(jobs, j)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return jobs, nil
}

func (s *pgJobStore) Get(ctx context.Context, slug string) (*publicJob, error) {
	row := s.pool.QueryRow(ctx,
		`select `+publicJobColumns+`
		 from gold.public_job
		 where slug = $1 and verified`,
		slug,
	)
	j, err := scanPublicJob(row)
	if err != nil {
		return nil, err
	}
	return &j, nil
}

func (s *pgJobStore) GetTombstone(ctx context.Context, slug string) (*jobTombstone, error) {
	if s.eltDB == nil {
		return nil, nil
	}
	var (
		t           jobTombstone
		reason      sql.NullString
		lastChecked sql.NullTime
		lastVerify  sql.NullTime
		expires     sql.NullTime
	)
	err := s.eltDB.QueryRowContext(ctx, `
		SELECT job_key, slug, status, status_reason, title,
		       coalesce(company, ''), coalesce(location, ''),
		       last_checked_at, last_verified_at, expires_at
		FROM gold.public_job_tombstone
		WHERE slug = $1`, slug).Scan(
		&t.JobKey, &t.Slug, &t.Status, &reason, &t.Title,
		&t.Company, &t.Location, &lastChecked, &lastVerify, &expires,
	)
	if errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if reason.Valid {
		v := reason.String
		t.StatusReason = &v
	}
	t.LastCheckedAt = nullTimePtr(lastChecked)
	if lastVerify.Valid {
		v := lastVerify.Time
		t.LastVerifiedAt = &v
	}
	if expires.Valid {
		v := expires.Time
		t.ExpiresAt = &v
	}
	t.ApplyDisabled = true
	return &t, nil
}

func (s *pgJobStore) ReportClosed(ctx context.Context, slug, reporterIdentity, reason string) (jobs.ReportResult, error) {
	if s.reports == nil || s.pool == nil {
		return jobs.ReportResult{}, jobs.ErrUnavailable
	}
	job, err := s.Get(ctx, slug)
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return jobs.ReportResult{}, jobs.ErrNotFound
		}
		return jobs.ReportResult{}, err
	}
	return s.reports.ReportClosed(ctx, job.JobKey, reporterIdentity, reason)
}

func nullTimePtr(v sql.NullTime) *time.Time {
	if !v.Valid {
		return nil
	}
	t := v.Time
	return &t
}

func reporterIdentity(r *http.Request) string {
	if v := strings.TrimSpace(r.Header.Get("X-Reporter-Id")); v != "" {
		return v
	}
	if v := strings.TrimSpace(r.Header.Get("X-User-ID")); v != "" {
		return "user:" + v
	}
	if c, err := r.Cookie("loker_reporter_id"); err == nil && strings.TrimSpace(c.Value) != "" {
		return "reporter:" + strings.TrimSpace(c.Value)
	}
	if v := strings.TrimSpace(r.Header.Get("Authorization")); v != "" {
		return "auth:" + v
	}
	if c, err := r.Cookie("loker_session"); err == nil && strings.TrimSpace(c.Value) != "" {
		return "session:" + strings.TrimSpace(c.Value)
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		host = r.RemoteAddr
	}
	return "anon:" + host + "|" + r.UserAgent()
}

func writeJSON(w http.ResponseWriter, status int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(value)
}

func registerJobRoutes(mux *http.ServeMux, store publicJobStore, logger *slog.Logger) {
	mux.HandleFunc("GET /v1/jobs", func(w http.ResponseWriter, r *http.Request) {
		if store == nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "jobs storage unavailable"})
			return
		}
		limit := 20
		if raw := r.URL.Query().Get("limit"); raw != "" {
			n, err := strconv.Atoi(raw)
			if err != nil || n < 1 || n > 100 {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "limit must be between 1 and 100"})
				return
			}
			limit = n
		}
		offset := 0
		if raw := r.URL.Query().Get("offset"); raw != "" {
			n, err := strconv.Atoi(raw)
			if err != nil || n < 0 || n > 100000 {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "offset must be between 0 and 100000"})
				return
			}
			offset = n
		}
		jobs, err := store.List(r.Context(), limit, offset)
		if err != nil {
			logger.Error("list public jobs failed", "error_type", fmt.Sprintf("%T", err))
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not load jobs"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"jobs": jobs, "count": len(jobs), "offset": offset})
	})

	mux.HandleFunc("GET /v1/jobs/{slug}", func(w http.ResponseWriter, r *http.Request) {
		if store == nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "jobs storage unavailable"})
			return
		}
		slug := r.PathValue("slug")
		job, err := store.Get(r.Context(), slug)
		if err != nil {
			if errors.Is(err, pgx.ErrNoRows) {
				if closed, ok := store.(closedJobStore); ok {
					tombstone, terr := closed.GetTombstone(r.Context(), slug)
					if terr != nil {
						logger.Warn("tombstone lookup failed", "err_type", "query")
					} else if tombstone != nil {
						writeJSON(w, http.StatusGone, map[string]any{
							"job_key":          tombstone.JobKey,
							"slug":             tombstone.Slug,
							"status":           tombstone.Status,
							"status_reason":    tombstone.StatusReason,
							"title":            tombstone.Title,
							"company":          tombstone.Company,
							"location":         tombstone.Location,
							"last_checked_at":  tombstone.LastCheckedAt,
							"last_verified_at": tombstone.LastVerifiedAt,
							"expires_at":       tombstone.ExpiresAt,
							"apply_disabled":   true,
						})
						return
					}
				}
				writeJSON(w, http.StatusNotFound, map[string]string{"error": "job not found"})
				return
			}
			logger.Error("get public job failed", "error_type", fmt.Sprintf("%T", err))
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not load job"})
			return
		}
		writeJSON(w, http.StatusOK, job)
	})

	mux.HandleFunc("POST /v1/jobs/{slug}/report", func(w http.ResponseWriter, r *http.Request) {
		if store == nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "jobs storage unavailable"})
			return
		}
		reporter, ok := store.(closeReportStore)
		if !ok {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "close reports unavailable"})
			return
		}
		var body struct {
			Reason string `json:"reason"`
		}
		if r.Body != nil {
			decoder := json.NewDecoder(io.LimitReader(r.Body, 4096))
			if err := decoder.Decode(&body); err != nil && !errors.Is(err, io.EOF) {
				writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid report body"})
				return
			}
		}
		reason := strings.TrimSpace(body.Reason)
		if reason == "" {
			reason = "closed"
		}
		identity := reporterIdentity(r)
		result, err := reporter.ReportClosed(r.Context(), r.PathValue("slug"), identity, reason)
		if err != nil {
			if errors.Is(err, jobs.ErrNotFound) || errors.Is(err, pgx.ErrNoRows) {
				writeJSON(w, http.StatusNotFound, map[string]string{"error": "job not found"})
				return
			}
			if errors.Is(err, jobs.ErrUnavailable) {
				writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "close reports unavailable"})
				return
			}
			logger.Error("close report failed", "err_type", "store")
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not record report"})
			return
		}
		status := http.StatusOK
		if result.Reported {
			status = http.StatusCreated
		}
		writeJSON(w, status, result)
	})
}

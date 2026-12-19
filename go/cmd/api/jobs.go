package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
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
	List(ctx context.Context, limit int) ([]publicJob, error)
	Get(ctx context.Context, slug string) (*publicJob, error)
}

type pgJobStore struct {
	pool *pgxpool.Pool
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

func (s *pgJobStore) List(ctx context.Context, limit int) ([]publicJob, error) {
	rows, err := s.pool.Query(ctx,
		`select `+publicJobColumns+`
		 from gold.public_job
		 where verified
		 order by posted_at desc, last_verified_at desc, job_key desc
		 limit $1`,
		limit,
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
		jobs, err := store.List(r.Context(), limit)
		if err != nil {
			logger.Error("list public jobs failed", "error_type", fmt.Sprintf("%T", err))
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not load jobs"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"jobs": jobs, "count": len(jobs)})
	})

	mux.HandleFunc("GET /v1/jobs/{slug}", func(w http.ResponseWriter, r *http.Request) {
		if store == nil {
			writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "jobs storage unavailable"})
			return
		}
		job, err := store.Get(r.Context(), r.PathValue("slug"))
		if err != nil {
			if errors.Is(err, pgx.ErrNoRows) {
				writeJSON(w, http.StatusNotFound, map[string]string{"error": "job not found"})
				return
			}
			logger.Error("get public job failed", "error_type", fmt.Sprintf("%T", err))
			writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not load job"})
			return
		}
		writeJSON(w, http.StatusOK, job)
	})
}

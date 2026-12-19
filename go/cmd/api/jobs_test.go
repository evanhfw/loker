package main

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

type fakeJobStore struct {
	jobs []publicJob
}

func (f fakeJobStore) List(_ context.Context, limit int) ([]publicJob, error) {
	if limit < len(f.jobs) {
		return f.jobs[:limit], nil
	}
	return f.jobs, nil
}

func (f fakeJobStore) Get(_ context.Context, slug string) (*publicJob, error) {
	for i := range f.jobs {
		if f.jobs[i].Slug == slug {
			return &f.jobs[i], nil
		}
	}
	return nil, pgx.ErrNoRows
}

func TestPublicJobsResponseIsSafeAndBounded(t *testing.T) {
	domain := "example.co.id"
	now := time.Now().UTC().Truncate(time.Second)
	store := fakeJobStore{jobs: []publicJob{{
		JobKey:          7,
		Slug:            "data-analyst-7",
		ClusterKey:      "cluster",
		Title:           "Data Analyst",
		Company:         "Example",
		CompanyDomain:   &domain,
		Location:        "Jakarta",
		WorkArrangement: "hybrid",
		EmploymentType:  "full_time",
		SalaryDisplay:   "Not disclosed",
		Summary:         "Data Analyst at Example. Hybrid role in Jakarta.",
		SkillTags:       []string{"sql"},
		ApplyURL:        "https://example.co.id/jobs/7",
		Source:          "example",
		Verified:        true,
		LastVerifiedAt:  now,
		PostedAt:        now,
	}}}
	mux := http.NewServeMux()
	registerJobRoutes(mux, store, slog.New(slog.NewTextHandler(io.Discard, nil)))

	req := httptest.NewRequest(http.MethodGet, "/v1/jobs?limit=1", nil)
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d, want 200", rec.Code)
	}
	var body struct {
		Jobs  []map[string]any `json:"jobs"`
		Count int              `json:"count"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode response: %v", err)
	}
	if body.Count != 1 || len(body.Jobs) != 1 {
		t.Fatalf("count=%d jobs=%d, want 1", body.Count, len(body.Jobs))
	}
	for _, forbidden := range []string{"description", "raw_description", "raw_jd", "jd"} {
		if _, ok := body.Jobs[0][forbidden]; ok {
			t.Fatalf("public response exposed forbidden field %q", forbidden)
		}
	}
	if body.Jobs[0]["slug"] != "data-analyst-7" {
		t.Fatalf("unexpected slug %v", body.Jobs[0]["slug"])
	}

	for _, path := range []string{"/v1/jobs?limit=0", "/v1/jobs?limit=101", "/v1/jobs?limit=x"} {
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path, nil))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("%s status = %d, want 400", path, rec.Code)
		}
	}
}

func TestPublicJobDetailNotFoundAndUnavailable(t *testing.T) {
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	mux := http.NewServeMux()
	registerJobRoutes(mux, fakeJobStore{}, logger)

	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/jobs/missing", nil))
	if rec.Code != http.StatusNotFound {
		t.Fatalf("missing status = %d, want 404", rec.Code)
	}

	unavailable := http.NewServeMux()
	registerJobRoutes(unavailable, nil, logger)
	rec = httptest.NewRecorder()
	unavailable.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/jobs", nil))
	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("unavailable status = %d, want 503", rec.Code)
	}
}

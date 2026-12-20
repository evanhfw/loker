package main

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/evanhfw/loker/go/internal/jobs"
)

type fakeJobStore struct {
	jobs []publicJob
}

func (f fakeJobStore) List(_ context.Context, limit, offset int) ([]publicJob, error) {
	if offset >= len(f.jobs) {
		return []publicJob{}, nil
	}
	jobs := f.jobs[offset:]
	if limit < len(jobs) {
		return jobs[:limit], nil
	}
	return jobs, nil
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

	for _, path := range []string{
		"/v1/jobs?limit=0", "/v1/jobs?limit=101", "/v1/jobs?limit=x",
		"/v1/jobs?offset=-1", "/v1/jobs?offset=x", "/v1/jobs?offset=100001",
	} {
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, path, nil))
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("%s status = %d, want 400", path, rec.Code)
		}
	}

	// Pagination returns deterministic slices for worker batch fetches.
	store.jobs = append(store.jobs, publicJob{JobKey: 8, Slug: "second-8", Verified: true})
	mux = http.NewServeMux()
	registerJobRoutes(mux, store, slog.New(slog.NewTextHandler(io.Discard, nil)))
	rec = httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/jobs?limit=1&offset=1", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("offset status = %d, want 200", rec.Code)
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode offset response: %v", err)
	}
	if body.Count != 1 || body.Jobs[0]["job_key"] != float64(8) {
		t.Fatalf("unexpected offset page: %s", rec.Body.String())
	}
}

type fakeReportStore struct {
	fakeJobStore
	tombstone    *jobTombstone
	reportResult jobs.ReportResult
	reportErr    error
	gotSlug      string
	gotIdentity  string
	gotReason    string
	reportCalls  int
}

func (f *fakeReportStore) ReportClosed(_ context.Context, slug, identity, reason string) (jobs.ReportResult, error) {
	f.reportCalls++
	f.gotSlug = slug
	f.gotIdentity = identity
	f.gotReason = reason
	return f.reportResult, f.reportErr
}

func (f *fakeReportStore) GetTombstone(_ context.Context, _ string) (*jobTombstone, error) {
	return f.tombstone, nil
}

func TestCloseReportRouteRecordsAndDedupes(t *testing.T) {
	store := &fakeReportStore{
		fakeJobStore: fakeJobStore{jobs: []publicJob{{JobKey: 7, Slug: "data-analyst-7", Verified: true}}},
		reportResult: jobs.ReportResult{Reported: true, Reports: 1, Status: "open"},
	}
	mux := http.NewServeMux()
	registerJobRoutes(mux, store, slog.New(slog.NewTextHandler(io.Discard, nil)))

	req := httptest.NewRequest(http.MethodPost, "/v1/jobs/data-analyst-7/report", strings.NewReader(`{"reason":"closed"}`))
	req.Header.Set("X-Reporter-Id", "visitor@example.com")
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	if rec.Code != http.StatusCreated {
		t.Fatalf("first report status = %d body=%s", rec.Code, rec.Body.String())
	}
	if store.reportCalls != 1 || store.gotSlug != "data-analyst-7" || store.gotReason != "closed" {
		t.Fatalf("unexpected report call: calls=%d slug=%q reason=%q", store.reportCalls, store.gotSlug, store.gotReason)
	}
	if store.gotIdentity != "visitor@example.com" {
		t.Fatalf("unexpected reporter identity: %q", store.gotIdentity)
	}

	store.reportResult = jobs.ReportResult{Reported: false, Duplicate: true, Reports: 1, Status: "open"}
	rec = httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK {
		t.Fatalf("duplicate report status = %d body=%s", rec.Code, rec.Body.String())
	}
}

func TestCloseReportRouteValidationAndFallbackIdentity(t *testing.T) {
	store := &fakeReportStore{
		fakeJobStore: fakeJobStore{jobs: []publicJob{{JobKey: 7, Slug: "data-analyst-7", Verified: true}}},
		reportResult: jobs.ReportResult{Reported: true, Reports: 1, Status: "open"},
	}
	mux := http.NewServeMux()
	registerJobRoutes(mux, store, slog.New(slog.NewTextHandler(io.Discard, nil)))

	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/v1/jobs/data-analyst-7/report", strings.NewReader("not-json")))
	if rec.Code != http.StatusBadRequest {
		t.Fatalf("bad body status = %d body=%s", rec.Code, rec.Body.String())
	}

	rec = httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/v1/jobs/data-analyst-7/report", nil))
	if rec.Code != http.StatusCreated {
		t.Fatalf("anonymous report status = %d body=%s", rec.Code, rec.Body.String())
	}
	if strings.TrimSpace(store.gotIdentity) == "" {
		t.Fatal("anonymous reporter identity should be non-empty")
	}
	if store.gotReason != "closed" {
		t.Fatalf("default reason = %q, want closed", store.gotReason)
	}

	store.reportErr = jobs.ErrNotFound
	rec = httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/v1/jobs/missing/report", nil))
	if rec.Code != http.StatusNotFound {
		t.Fatalf("missing job report status = %d body=%s", rec.Code, rec.Body.String())
	}

	unavailable := http.NewServeMux()
	registerJobRoutes(unavailable, nil, slog.New(slog.NewTextHandler(io.Discard, nil)))
	rec = httptest.NewRecorder()
	unavailable.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, "/v1/jobs/data-analyst-7/report", nil))
	if rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("unavailable report status = %d", rec.Code)
	}
}

func TestClosedJobDetailReturnsTombstone(t *testing.T) {
	reason := "soft_404"
	checked := time.Now().UTC().Truncate(time.Second)
	store := &fakeReportStore{
		tombstone: &jobTombstone{
			JobKey: 9, Slug: "closed-role-9", Status: "closed", StatusReason: &reason,
			Title: "Closed Role", Company: "Example", Location: "Jakarta",
			LastCheckedAt: &checked, ApplyDisabled: true,
		},
	}
	mux := http.NewServeMux()
	registerJobRoutes(mux, store, slog.New(slog.NewTextHandler(io.Discard, nil)))

	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/v1/jobs/closed-role-9", nil))
	if rec.Code != http.StatusGone {
		t.Fatalf("closed detail status = %d body=%s", rec.Code, rec.Body.String())
	}
	var body map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode tombstone: %v", err)
	}
	if body["status"] != "closed" || body["apply_disabled"] != true || body["last_checked_at"] == nil {
		t.Fatalf("unexpected tombstone body: %s", rec.Body.String())
	}
	if strings.Contains(rec.Body.String(), "description") {
		t.Fatalf("tombstone exposed raw JD field: %s", rec.Body.String())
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

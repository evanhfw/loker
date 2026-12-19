package core

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/auth"
)

// JobResolver resolves a public job slug to its numeric job_key.
type JobResolver interface {
	JobKeyBySlug(ctx context.Context, slug string) (int64, error)
}

// Deps are the runtime dependencies of the core data routes.
type Deps struct {
	Auth  *auth.Handler
	Store *Store
	Jobs  JobResolver
	// DisableReportRoute lets the public jobs API own POST /v1/jobs/{slug}/report
	// (issue #11 public report + ELT tombstone flow); core tests can keep exercising
	// the authenticated handler directly.
	DisableReportRoute bool
	Logger             *slog.Logger
	Limits             Limits
	Now                func() time.Time
}

// Handler serves authenticated user data endpoints.
type Handler struct {
	auth    *auth.Handler
	store   *Store
	jobs    JobResolver
	logger  *slog.Logger
	limiter *Limiter
	limits  Limits
	now     func() time.Time
}

// NewHandler constructs a core handler.
func NewHandler(deps Deps) *Handler {
	logger := deps.Logger
	if logger == nil {
		logger = slog.Default()
	}
	now := deps.Now
	if now == nil {
		now = time.Now
	}
	limits := deps.Limits.withDefaults()
	return &Handler{
		auth:    deps.Auth,
		store:   deps.Store,
		jobs:    deps.Jobs,
		logger:  logger,
		limiter: NewLimiter(limits),
		limits:  limits,
		now:     now,
	}
}

type routeSpec struct {
	method  string
	path    string
	csrf    bool
	handler func(*Handler, http.ResponseWriter, *http.Request, auth.User)
}

var routes = []routeSpec{
	{http.MethodGet, "/v1/me", false, (*Handler).handleGetMe},
	{http.MethodPatch, "/v1/me", true, (*Handler).handlePatchMe},
	{http.MethodGet, "/v1/me/preferences", false, (*Handler).handleGetPreferences},
	{http.MethodPatch, "/v1/me/preferences", true, (*Handler).handlePatchPreferences},
	{http.MethodGet, "/v1/me/facts", false, (*Handler).handleListFacts},
	{http.MethodPost, "/v1/me/facts", true, (*Handler).handleCreateFact},
	{http.MethodGet, "/v1/me/facts/{id}", false, (*Handler).handleGetFact},
	{http.MethodPatch, "/v1/me/facts/{id}", true, (*Handler).handlePatchFact},
	{http.MethodDelete, "/v1/me/facts/{id}", true, (*Handler).handleDeleteFact},
	{http.MethodPost, "/v1/me/facts/{id}/approve", true, (*Handler).handleApproveFact},
	{http.MethodGet, "/v1/me/cvs", false, (*Handler).handleListCVs},
	{http.MethodPost, "/v1/me/cvs", true, (*Handler).handleCreateCV},
	{http.MethodGet, "/v1/me/cvs/{id}", false, (*Handler).handleGetCV},
	{http.MethodPatch, "/v1/me/cvs/{id}", true, (*Handler).handlePatchCV},
	{http.MethodDelete, "/v1/me/cvs/{id}", true, (*Handler).handleDeleteCV},
	{http.MethodGet, "/v1/me/saved-jobs", false, (*Handler).handleListSavedJobs},
	{http.MethodPost, "/v1/me/saved-jobs", true, (*Handler).handleCreateSavedJob},
	{http.MethodPatch, "/v1/me/saved-jobs/{job_key}", true, (*Handler).handlePatchSavedJob},
	{http.MethodDelete, "/v1/me/saved-jobs/{job_key}", true, (*Handler).handleDeleteSavedJob},
	{http.MethodGet, "/v1/me/applications", false, (*Handler).handleListApplications},
	{http.MethodPost, "/v1/me/applications", true, (*Handler).handleCreateApplication},
	{http.MethodGet, "/v1/me/applications/{id}", false, (*Handler).handleGetApplication},
	{http.MethodPatch, "/v1/me/applications/{id}", true, (*Handler).handlePatchApplication},
	{http.MethodDelete, "/v1/me/applications/{id}", true, (*Handler).handleDeleteApplication},
	{http.MethodGet, "/v1/me/export", false, (*Handler).handleExport},
	{http.MethodPost, "/v1/jobs/{slug}/report", false, (*Handler).handleReportClosed},
}

// RouteInfo is a registered API method/path pair.
type RouteInfo struct {
	Method string
	Path   string
}

// Routes returns the core API method/path pairs for contract tests.
func Routes() []RouteInfo {
	out := make([]RouteInfo, 0, len(routes))
	for _, r := range routes {
		out = append(out, RouteInfo{Method: r.method, Path: r.path})
	}
	return out
}

// RegisterRoutes adds the core data routes to mux.
func RegisterRoutes(mux *http.ServeMux, deps Deps) {
	h := NewHandler(deps)
	for _, spec := range routes {
		spec := spec
		if deps.DisableReportRoute && spec.path == "/v1/jobs/{slug}/report" {
			continue
		}
		mux.Handle(spec.method+" "+spec.path, h.wrap(spec.csrf, func(w http.ResponseWriter, r *http.Request, user auth.User) {
			spec.handler(h, w, r, user)
		}))
	}
	for _, path := range []string{"/v1/me", "/v1/me/", "/v1/jobs/{slug}/report"} {
		if deps.DisableReportRoute && strings.Contains(path, "/report") {
			continue
		}
		mux.Handle("OPTIONS "+path, h.wrap(false, func(http.ResponseWriter, *http.Request, auth.User) {}))
	}
}

func (h *Handler) wrap(csrf bool, next func(http.ResponseWriter, *http.Request, auth.User)) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if origin := r.Header.Get("Origin"); origin != "" && h.auth != nil && h.auth.OriginAllowed(origin) {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Add("Vary", "Origin")
			w.Header().Set("Access-Control-Allow-Credentials", "true")
		}
		if r.Method == http.MethodOptions {
			h.handlePreflight(w, r)
			return
		}
		if h.store == nil || h.auth == nil || !h.auth.Ready() {
			writeError(w, http.StatusServiceUnavailable, "core data unavailable")
			return
		}
		user, ok := h.auth.Authenticate(w, r)
		if !ok {
			return
		}
		if csrf && !h.auth.CheckCSRF(w, r) {
			return
		}
		next(w, r, user)
	})
}

func (h *Handler) handlePreflight(w http.ResponseWriter, r *http.Request) {
	origin := r.Header.Get("Origin")
	if origin == "" || h.auth == nil || !h.auth.OriginAllowed(origin) {
		writeError(w, http.StatusForbidden, "origin not allowed")
		return
	}
	w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
	w.Header().Set("Access-Control-Max-Age", "600")
	w.WriteHeader(http.StatusNoContent)
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func writeError(w http.ResponseWriter, status int, message string) {
	writeJSON(w, status, map[string]string{"error": message})
}

func (h *Handler) logError(r *http.Request, msg string, err error) {
	h.logger.ErrorContext(r.Context(), msg, "error_type", fmt.Sprintf("%T", err))
}

func writeValidation(w http.ResponseWriter, err error) bool {
	var v *validationError
	if errors.As(err, &v) {
		writeError(w, http.StatusBadRequest, v.message)
		return true
	}
	return false
}

func (h *Handler) writeStoreError(w http.ResponseWriter, r *http.Request, err error) {
	switch {
	case errors.Is(err, ErrNotFound):
		writeError(w, http.StatusNotFound, "not found")
	case errors.Is(err, ErrVersionConflict):
		writeError(w, http.StatusConflict, "version conflict")
	case errors.Is(err, ErrAlreadyExists):
		writeError(w, http.StatusConflict, "resource already exists")
	case errors.Is(err, ErrReferenceNotFound):
		writeError(w, http.StatusBadRequest, "referenced resource not found")
	case writeValidation(w, err):
	default:
		h.logError(r, "core data operation failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
	}
}

func parsePagination(r *http.Request) (int, int, error) {
	limit := 20
	offset := 0
	query := r.URL.Query()
	if raw := query.Get("limit"); raw != "" {
		n, err := strconv.Atoi(raw)
		if err != nil || n < 1 || n > 100 {
			return 0, 0, validationErr("limit must be between 1 and 100")
		}
		limit = n
	}
	if raw := query.Get("offset"); raw != "" {
		n, err := strconv.Atoi(raw)
		if err != nil || n < 0 {
			return 0, 0, validationErr("offset must be a non-negative integer")
		}
		offset = n
	}
	return limit, offset, nil
}

func parseOptionalVersionQuery(r *http.Request) (*int, error) {
	raw := r.URL.Query().Get("version")
	if raw == "" {
		return nil, nil
	}
	n, err := strconv.Atoi(raw)
	if err != nil || n < 1 {
		return nil, validationErr("version must be a positive integer")
	}
	return &n, nil
}

func page[T any](items []T, limit, offset, total int) ListResponse[T] {
	if items == nil {
		items = []T{}
	}
	return ListResponse[T]{
		Items:   items,
		Limit:   limit,
		Offset:  offset,
		Total:   total,
		HasMore: offset+len(items) < total,
	}
}

func (h *Handler) handleGetMe(w http.ResponseWriter, r *http.Request, user auth.User) {
	profile, err := h.store.GetMe(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, MeResponse{User: user, Profile: profile})
}

func (h *Handler) handlePatchMe(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in profileInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validateProfileInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	updatedUser, profile, err := h.store.UpdateMe(r.Context(), user.ID, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, MeResponse{User: updatedUser, Profile: profile})
}

func (h *Handler) handleGetPreferences(w http.ResponseWriter, r *http.Request, user auth.User) {
	prefs, err := h.store.GetPreferences(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, prefs)
}

func (h *Handler) handlePatchPreferences(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in preferencesInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validatePreferencesInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	prefs, err := h.store.UpdatePreferences(r.Context(), user.ID, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, prefs)
}

func (h *Handler) handleListFacts(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	var kind *string
	if raw := r.URL.Query().Get("kind"); raw != "" {
		if !factKinds[raw] {
			writeError(w, http.StatusBadRequest, "kind is invalid")
			return
		}
		kind = &raw
	}
	var verified *bool
	if raw := r.URL.Query().Get("verified"); raw != "" {
		value, err := strconv.ParseBool(raw)
		if err != nil {
			writeError(w, http.StatusBadRequest, "verified must be true or false")
			return
		}
		verified = &value
	}
	facts, total, err := h.store.ListFacts(r.Context(), user.ID, limit, offset, kind, verified)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(facts, limit, offset, total))
}

func (h *Handler) handleCreateFact(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in factInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateFactInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	fact, err := h.store.CreateFact(r.Context(), user.ID, create)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, fact)
}

func validatePathID(w http.ResponseWriter, r *http.Request) (string, bool) {
	id := r.PathValue("id")
	if !validUUID(id) {
		writeError(w, http.StatusBadRequest, "invalid id")
		return "", false
	}
	return strings.ToLower(id), true
}

func (h *Handler) handleGetFact(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	fact, err := h.store.GetFact(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, fact)
}

func (h *Handler) handlePatchFact(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in factPatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validateFactPatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	fact, err := h.store.UpdateFact(r.Context(), user.ID, id, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, fact)
}

func (h *Handler) handleDeleteFact(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if err := h.store.DeleteFact(r.Context(), user.ID, id, version); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleApproveFact(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	fact, err := h.store.ApproveFact(r.Context(), user.ID, id, version)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, fact)
}

func (h *Handler) handleListCVs(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	cvs, total, err := h.store.ListCVs(r.Context(), user.ID, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(cvs, limit, offset, total))
}

func (h *Handler) handleCreateCV(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in cvInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateCVInput(user.ID, in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if !h.limiter.Allow(user.ID, actionCVUpload, h.now()) {
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	active, err := h.store.CountActiveCVs(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if active >= h.limits.CVActiveQuota {
		writeError(w, http.StatusTooManyRequests, "cv quota exceeded")
		return
	}
	cv, err := h.store.CreateCV(r.Context(), user.ID, create)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, cv)
}

func (h *Handler) handleGetCV(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	cv, err := h.store.GetCV(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, cv)
}

func (h *Handler) handlePatchCV(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in cvPatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validateCVPatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	cv, err := h.store.UpdateCV(r.Context(), user.ID, id, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, cv)
}

func (h *Handler) handleDeleteCV(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if err := h.store.DeleteCV(r.Context(), user.ID, id, version); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleListSavedJobs(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	jobs, total, err := h.store.ListSavedJobs(r.Context(), user.ID, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(jobs, limit, offset, total))
}

func (h *Handler) handleCreateSavedJob(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in savedJobInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateSavedJobInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	job, created, err := h.store.UpsertSavedJob(r.Context(), user.ID, create)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	status := http.StatusOK
	if created {
		status = http.StatusCreated
	}
	writeJSON(w, status, job)
}

func parsePathJobKey(w http.ResponseWriter, r *http.Request) (int64, bool) {
	jobKey, ok := parseJobKey(r.PathValue("job_key"))
	if !ok {
		writeError(w, http.StatusBadRequest, "invalid job_key")
		return 0, false
	}
	return jobKey, true
}

func (h *Handler) handlePatchSavedJob(w http.ResponseWriter, r *http.Request, user auth.User) {
	jobKey, ok := parsePathJobKey(w, r)
	if !ok {
		return
	}
	var in savedJobPatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validateSavedJobPatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	job, err := h.store.UpdateSavedJob(r.Context(), user.ID, jobKey, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, job)
}

func (h *Handler) handleDeleteSavedJob(w http.ResponseWriter, r *http.Request, user auth.User) {
	jobKey, ok := parsePathJobKey(w, r)
	if !ok {
		return
	}
	if err := h.store.DeleteSavedJob(r.Context(), user.ID, jobKey); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleListApplications(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	var stage *string
	if raw := r.URL.Query().Get("stage"); raw != "" {
		if !stageValues[raw] {
			writeError(w, http.StatusBadRequest, "stage is invalid")
			return
		}
		stage = &raw
	}
	apps, total, err := h.store.ListApplications(r.Context(), user.ID, limit, offset, stage)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(apps, limit, offset, total))
}

func (h *Handler) handleCreateApplication(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in applicationInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateApplicationInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	app, err := h.store.CreateApplication(r.Context(), user.ID, create)
	if errors.Is(err, ErrAlreadyExists) {
		writeError(w, http.StatusConflict, "application already exists")
		return
	}
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, app)
}

func (h *Handler) handleGetApplication(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	app, err := h.store.GetApplication(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, app)
}

func (h *Handler) handlePatchApplication(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in applicationPatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	update, err := validateApplicationPatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	app, err := h.store.UpdateApplication(r.Context(), user.ID, id, update)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, app)
}

func (h *Handler) handleDeleteApplication(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	if err := h.store.DeleteApplication(r.Context(), user.ID, id); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleExport(w http.ResponseWriter, r *http.Request, user auth.User) {
	profile, prefs, facts, cvs, saved, apps, tailored, reports, err := h.store.Export(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, ExportResponse{
		User:            user,
		Profile:         profile,
		Preferences:     prefs,
		Facts:           facts,
		CVs:             cvs,
		SavedJobs:       saved,
		Applications:    apps,
		TailoredResumes: tailored,
		CloseReports:    reports,
		ExportedAt:      h.now().UTC(),
	})
}

func (h *Handler) handleReportClosed(w http.ResponseWriter, r *http.Request, user auth.User) {
	if origin := r.Header.Get("Origin"); origin != "" && (h.auth == nil || !h.auth.OriginAllowed(origin)) {
		writeError(w, http.StatusForbidden, "origin not allowed")
		return
	}
	if h.jobs == nil {
		writeError(w, http.StatusServiceUnavailable, "jobs storage unavailable")
		return
	}
	var in reportInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	reason, err := validateReportInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if !h.limiter.Allow(user.ID, actionReport, h.now()) {
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	slug := strings.TrimSpace(r.PathValue("slug"))
	if slug == "" || len(slug) > 200 || strings.ContainsAny(slug, "/\\") {
		writeError(w, http.StatusBadRequest, "invalid job slug")
		return
	}
	jobKey, err := h.jobs.JobKeyBySlug(r.Context(), slug)
	if errors.Is(err, ErrJobNotFound) {
		writeError(w, http.StatusNotFound, "job not found")
		return
	}
	if err != nil {
		h.logError(r, "resolve job for close report failed", err)
		writeError(w, http.StatusInternalServerError, "could not load job")
		return
	}
	report, err := h.store.UpsertCloseReport(r.Context(), user.ID, jobKey, reason)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]any{"ok": true, "report": report})
}

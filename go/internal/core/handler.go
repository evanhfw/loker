package core

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/evanhfw/loker/go/internal/aiclient"
	"github.com/evanhfw/loker/go/internal/auth"
	"github.com/evanhfw/loker/go/internal/storage"
	"github.com/evanhfw/loker/go/internal/telemetry"
)

// JobResolver resolves a public job slug to its numeric job_key.
type JobResolver interface {
	JobKeyBySlug(ctx context.Context, slug string) (int64, error)
}

// CoverLetterAI is the Python AI boundary for grounded cover letters.
type CoverLetterAI interface {
	GenerateCoverLetter(ctx context.Context, req aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error)
	VerifyCoverLetter(ctx context.Context, req aiclient.CoverLetterVerifyRequest) (aiclient.CoverLetterVerifyResponse, error)
	RenderCoverLetterPDF(ctx context.Context, req aiclient.CoverLetterPDFRequest) ([]byte, error)
}

// ObjectStorage is the private object storage boundary used by CV routes.
type ObjectStorage interface {
	PresignPut(ctx context.Context, kind, userID, key, contentType string, sizeBytes int64, ttl time.Duration) (storage.PresignedRequest, error)
	PresignGet(ctx context.Context, kind, userID, key string, ttl time.Duration) (storage.PresignedRequest, error)
	Put(ctx context.Context, kind, key string, data []byte, contentType string) error
	Delete(ctx context.Context, kind, key string) error
}

// AIProxy forwards authenticated chat requests to the Python AI service.
type AIProxy interface {
	DoJSON(ctx context.Context, method, path string, body any) (int, json.RawMessage, error)
}

// Deps are the runtime dependencies of the core data routes.
type Deps struct {
	Auth          *auth.Handler
	Store         *Store
	Jobs          JobResolver
	AI            AIProxy
	CoverLetterAI CoverLetterAI
	Storage       ObjectStorage
	ParserVersion string
	AppBaseURL    string
	EmailFrom     string
	// TailorAI proxies Resume Studio plan/draft/verify/render calls to Python.
	TailorAI TailorAI
	// TailorCap is an optional global cap hook for tailoring requests.
	TailorCap func(context.Context) (bool, error)
	// DisableReportRoute lets the public jobs API own POST /v1/jobs/{slug}/report
	// (issue #11 public report + ELT tombstone flow); core tests can keep exercising
	// the authenticated handler directly.
	DisableReportRoute bool
	Logger             *slog.Logger
	Metrics            *telemetry.Metrics
	Limits             Limits
	Now                func() time.Time
}

// Handler serves authenticated user data endpoints.
type Handler struct {
	auth          *auth.Handler
	store         *Store
	jobs          JobResolver
	ai            AIProxy
	coverLetterAI CoverLetterAI
	storage       ObjectStorage
	parserVersion string
	logger        *slog.Logger
	metrics       *telemetry.Metrics
	limiter       *Limiter
	limits        Limits
	now           func() time.Time
	tailorAI      TailorAI
	tailorCap     func(context.Context) (bool, error)
	tailorLocks   *tailorLocks
	globalCap     *globalTailorCap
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
	parserVersion := strings.TrimSpace(deps.ParserVersion)
	if parserVersion == "" {
		parserVersion = "rules-v1"
	}
	if deps.Store != nil {
		deps.Store.SetReminderConfig(deps.AppBaseURL, deps.EmailFrom)
	}
	return &Handler{
		auth:          deps.Auth,
		store:         deps.Store,
		jobs:          deps.Jobs,
		ai:            deps.AI,
		coverLetterAI: deps.CoverLetterAI,
		storage:       deps.Storage,
		parserVersion: parserVersion,
		logger:        logger,
		metrics:       deps.Metrics,
		limiter:       NewLimiter(limits),
		limits:        limits,
		now:           now,
		tailorAI:      deps.TailorAI,
		tailorCap:     deps.TailorCap,
		tailorLocks:   newTailorLocks(),
		globalCap:     newGlobalTailorCap(limits.TailorGlobalDailyCap),
	}
}

func (h *Handler) logAbuse(r *http.Request, guardrail, outcome string) {
	h.logger.WarnContext(r.Context(), "abuse guardrail triggered",
		"guardrail", guardrail, "outcome", outcome)
	if h.metrics != nil {
		h.metrics.RecordAbuse(guardrail, outcome)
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
	{http.MethodGet, "/v1/me/daily-picks", false, (*Handler).handleGetDailyPicks},
	{http.MethodGet, "/v1/me/daily-picks/yesterday", false, (*Handler).handleGetYesterdayPicks},
	{http.MethodPost, "/v1/me/daily-picks/review", true, (*Handler).handleReviewDailyPicks},
	{http.MethodPost, "/v1/me/daily-picks/{id}/viewed", true, (*Handler).handleViewDailyPick},
	{http.MethodPost, "/v1/me/daily-picks/{id}/dismiss", true, (*Handler).handleDismissDailyPick},
	{http.MethodPost, "/v1/me/daily-picks/{id}/save", true, (*Handler).handleSaveDailyPick},
	{http.MethodGet, "/v1/me/facts", false, (*Handler).handleListFacts},
	{http.MethodPost, "/v1/me/facts", true, (*Handler).handleCreateFact},
	{http.MethodGet, "/v1/me/facts/{id}", false, (*Handler).handleGetFact},
	{http.MethodPatch, "/v1/me/facts/{id}", true, (*Handler).handlePatchFact},
	{http.MethodDelete, "/v1/me/facts/{id}", true, (*Handler).handleDeleteFact},
	{http.MethodPost, "/v1/me/facts/{id}/approve", true, (*Handler).handleApproveFact},
	{http.MethodGet, "/v1/me/fact-proposals", false, (*Handler).handleListProposals},
	{http.MethodPost, "/v1/me/fact-proposals/{id}/approve", true, (*Handler).handleApproveProposal},
	{http.MethodPost, "/v1/me/fact-proposals/{id}/reject", true, (*Handler).handleRejectProposal},
	{http.MethodPost, "/v1/me/bank-profile/chat", true, (*Handler).handleBankProfileChat},
	{http.MethodGet, "/v1/me/bank-profile/chat", false, (*Handler).handleBankProfileHistory},
	{http.MethodPost, "/v1/me/bank-profile/chat/cancel", true, (*Handler).handleBankProfileCancel},
	{http.MethodGet, "/v1/me/bank-profile/proposals", false, (*Handler).handleListBankProfileProposals},
	{http.MethodPost, "/v1/me/bank-profile/proposals/{id}/approve", true, (*Handler).handleApproveBankProfileProposal},
	{http.MethodPost, "/v1/me/bank-profile/proposals/{id}/reject", true, (*Handler).handleRejectBankProfileProposal},
	{http.MethodPost, "/v1/me/onboarding/complete", true, (*Handler).handleCompleteOnboarding},
	{http.MethodGet, "/v1/me/cvs", false, (*Handler).handleListCVs},
	{http.MethodPost, "/v1/me/cvs", true, (*Handler).handleCreateCV},
	{http.MethodPost, "/v1/me/cvs/upload", true, (*Handler).handleUploadCV},
	{http.MethodGet, "/v1/me/cvs/{id}", false, (*Handler).handleGetCV},
	{http.MethodPatch, "/v1/me/cvs/{id}", true, (*Handler).handlePatchCV},
	{http.MethodDelete, "/v1/me/cvs/{id}", true, (*Handler).handleDeleteCV},
	{http.MethodPost, "/v1/me/cvs/{id}/upload-url", true, (*Handler).handleCVUploadURL},
	{http.MethodPost, "/v1/me/cvs/{id}/download-url", true, (*Handler).handleCVDownloadURL},
	{http.MethodGet, "/v1/me/saved-jobs", false, (*Handler).handleListSavedJobs},
	{http.MethodPost, "/v1/me/saved-jobs", true, (*Handler).handleCreateSavedJob},
	{http.MethodPatch, "/v1/me/saved-jobs/{job_key}", true, (*Handler).handlePatchSavedJob},
	{http.MethodDelete, "/v1/me/saved-jobs/{job_key}", true, (*Handler).handleDeleteSavedJob},
	{http.MethodGet, "/v1/me/applications", false, (*Handler).handleListApplications},
	{http.MethodPost, "/v1/me/applications", true, (*Handler).handleCreateApplication},
	{http.MethodGet, "/v1/me/applications/{id}", false, (*Handler).handleGetApplication},
	{http.MethodPatch, "/v1/me/applications/{id}", true, (*Handler).handlePatchApplication},
	{http.MethodDelete, "/v1/me/applications/{id}", true, (*Handler).handleDeleteApplication},
	{http.MethodGet, "/v1/me/applications/{id}/events", false, (*Handler).handleListApplicationEvents},
	{http.MethodGet, "/v1/me/cover-letters", false, (*Handler).handleListCoverLetters},
	{http.MethodPost, "/v1/me/cover-letters", true, (*Handler).handleCreateCoverLetter},
	{http.MethodPost, "/v1/me/cover-letters/generate", true, (*Handler).handleGenerateCoverLetter},
	{http.MethodGet, "/v1/me/cover-letters/{id}", false, (*Handler).handleGetCoverLetter},
	{http.MethodPatch, "/v1/me/cover-letters/{id}", true, (*Handler).handlePatchCoverLetter},
	{http.MethodDelete, "/v1/me/cover-letters/{id}", true, (*Handler).handleDeleteCoverLetter},
	{http.MethodPost, "/v1/me/cover-letters/{id}/regenerate", true, (*Handler).handleRegenerateCoverLetter},
	{http.MethodPost, "/v1/me/cover-letters/{id}/approve", true, (*Handler).handleApproveCoverLetter},
	{http.MethodPost, "/v1/me/cover-letters/{id}/restore", true, (*Handler).handleRestoreCoverLetter},
	{http.MethodGet, "/v1/me/cover-letters/{id}/versions", false, (*Handler).handleListCoverLetterVersions},
	{http.MethodGet, "/v1/me/cover-letters/{id}/export", false, (*Handler).handleExportCoverLetter},
	{http.MethodGet, "/v1/me/export", false, (*Handler).handleExport},
	{http.MethodGet, "/v1/me/tailored-resumes", false, (*Handler).handleListTailoredResumes},
	{http.MethodPost, "/v1/me/tailored-resumes/plan", true, (*Handler).handlePlanTailoredResume},
	{http.MethodGet, "/v1/me/tailored-resumes/{id}", false, (*Handler).handleGetTailoredResume},
	{http.MethodPatch, "/v1/me/tailored-resumes/{id}", true, (*Handler).handlePatchTailoredResume},
	{http.MethodDelete, "/v1/me/tailored-resumes/{id}", true, (*Handler).handleDiscardTailoredResume},
	{http.MethodPost, "/v1/me/tailored-resumes/{id}/plan/approve", true, (*Handler).handleApproveTailoredResumePlan},
	{http.MethodPost, "/v1/me/tailored-resumes/{id}/approve", true, (*Handler).handleApproveTailoredResume},
	{http.MethodGet, "/v1/me/tailored-resumes/{id}/export", false, (*Handler).handleExportTailoredResume},
	{http.MethodPost, "/v1/me/tailored-resumes/{id}/share", true, (*Handler).handleShareTailoredResume},
	{http.MethodDelete, "/v1/me/tailored-resumes/{id}/share", true, (*Handler).handleRevokeTailoredResumeShare},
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
	mux.HandleFunc("GET /v1/shared/resumes/{token}", h.handleSharedResume)
	if !deps.DisableReportRoute {
		mux.Handle("OPTIONS /v1/jobs/{slug}/report", h.wrap(false, func(http.ResponseWriter, *http.Request, auth.User) {}))
	}
	for _, path := range []string{"/v1/me", "/v1/me/"} {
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
	case errors.Is(err, ErrProposalReviewed):
		writeError(w, http.StatusConflict, "proposal already reviewed")
	case errors.Is(err, ErrReferenceNotFound):
		writeError(w, http.StatusBadRequest, "referenced resource not found")
	case errors.Is(err, ErrInvalidState):
		writeError(w, http.StatusConflict, "invalid state")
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

func readOptionalJSONBody(w http.ResponseWriter, r *http.Request, dst any) error {
	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	raw, err := io.ReadAll(r.Body)
	if err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			return validationErr("request body too large")
		}
		return validationErr("invalid request body")
	}
	if len(bytes.TrimSpace(raw)) == 0 {
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		return validationErr("invalid request body")
	}
	if err := dec.Decode(&struct{}{}); !errors.Is(err, io.EOF) {
		return validationErr("invalid request body")
	}
	return nil
}

func (h *Handler) handleListProposals(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	status := r.URL.Query().Get("status")
	if status == "" {
		status = "pending"
	}
	if status != "pending" && status != "approved" && status != "rejected" {
		writeError(w, http.StatusBadRequest, "status is invalid")
		return
	}
	proposals, total, err := h.store.ListProposals(r.Context(), user.ID, status, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(proposals, limit, offset, total))
}

func (h *Handler) handleApproveProposal(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in proposalApproveInput
	if err := readOptionalJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	result, err := h.store.ApproveProposal(r.Context(), user.ID, id, in)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (h *Handler) handleRejectProposal(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	proposal, err := h.store.RejectProposal(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, proposal)
}

func writeRawJSON(w http.ResponseWriter, status int, body json.RawMessage) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	if len(body) == 0 {
		body = json.RawMessage(`{}`)
	}
	_, _ = w.Write(body)
}

func (h *Handler) proxyBankProfileAI(
	w http.ResponseWriter,
	r *http.Request,
	method, path string,
	body any,
) {
	if h.ai == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	status, payload, err := h.ai.DoJSON(r.Context(), method, path, body)
	if err != nil {
		h.logError(r, "bank profile ai request failed", err)
		if errors.Is(err, context.DeadlineExceeded) {
			writeError(w, http.StatusGatewayTimeout, "ai service timed out")
			return
		}
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	writeRawJSON(w, status, payload)
}

func (h *Handler) handleBankProfileChat(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in bankProfileChatInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	message, scope, retry, err := validateBankProfileChatInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if !h.limiter.Allow(user.ID, actionBankProfileChat, h.now()) {
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	h.proxyBankProfileAI(w, r, http.MethodPost, "/api/v1/ai/bank-profile/chat", map[string]any{
		"user_id": user.ID,
		"scope":   scope,
		"message": message,
		"retry":   retry,
	})
}

func (h *Handler) handleBankProfileHistory(w http.ResponseWriter, r *http.Request, user auth.User) {
	scope, err := normalizeScope(r.URL.Query().Get("scope"))
	if err != nil {
		writeValidation(w, err)
		return
	}
	path := "/api/v1/ai/bank-profile/history?user_id=" +
		url.QueryEscape(user.ID) + "&scope=" + url.QueryEscape(scope)
	h.proxyBankProfileAI(w, r, http.MethodGet, path, nil)
}

func (h *Handler) handleBankProfileCancel(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in bankProfileScopeInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	scope, err := normalizeScope(in.Scope)
	if err != nil {
		writeValidation(w, err)
		return
	}
	h.proxyBankProfileAI(w, r, http.MethodPost, "/api/v1/ai/bank-profile/cancel", map[string]any{
		"user_id": user.ID,
		"scope":   scope,
	})
}

func (h *Handler) handleListBankProfileProposals(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	status := r.URL.Query().Get("status")
	if status == "" {
		status = "pending"
	}
	if status != "pending" && status != "approved" && status != "rejected" {
		writeError(w, http.StatusBadRequest, "status is invalid")
		return
	}
	scope, err := normalizeScopeQuery(r.URL.Query().Get("scope"))
	if err != nil {
		writeValidation(w, err)
		return
	}
	proposals, total, err := h.store.ListBankProfileProposals(r.Context(), user.ID, status, scope, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(proposals, limit, offset, total))
}

func (h *Handler) handleApproveBankProfileProposal(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in bankProfileProposalApproveInput
	if err := readOptionalJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	if _, err := validateBankProfileApproveVersion(in); err != nil {
		writeValidation(w, err)
		return
	}
	result, err := h.store.ApproveBankProfileProposal(r.Context(), user.ID, id, in)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func (h *Handler) handleRejectBankProfileProposal(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	proposal, err := h.store.RejectBankProfileProposal(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, proposal)
}

func (h *Handler) handleCompleteOnboarding(w http.ResponseWriter, r *http.Request, user auth.User) {
	profile, err := h.store.CompleteOnboarding(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, profile)
}

const (
	maxCVBytes      = 2 * 1024 * 1024
	maxCVUploadBody = maxCVBytes + 512<<10
)

func sanitizeUploadFileName(raw string) string {
	name := strings.TrimSpace(raw)
	if idx := strings.LastIndexAny(name, `/\`); idx >= 0 {
		name = name[idx+1:]
	}
	return strings.TrimSpace(name)
}

func detectCVType(ext string, data []byte) (string, bool) {
	switch strings.ToLower(ext) {
	case ".pdf":
		if bytes.HasPrefix(data, []byte("%PDF-")) {
			return "application/pdf", true
		}
	case ".docx":
		reader, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
		if err != nil {
			return "", false
		}
		for _, file := range reader.File {
			if file.Name == "word/document.xml" {
				return "application/vnd.openxmlformats-officedocument.wordprocessingml.document", true
			}
		}
	}
	return "", false
}

func (h *Handler) handleUploadCV(w http.ResponseWriter, r *http.Request, user auth.User) {
	if h.storage == nil {
		writeError(w, http.StatusServiceUnavailable, "cv storage unavailable")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, maxCVUploadBody)
	if err := r.ParseMultipartForm(1 << 20); err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			writeError(w, http.StatusRequestEntityTooLarge, "file must be 2 MB or smaller")
			return
		}
		writeError(w, http.StatusBadRequest, "invalid upload")
		return
	}
	defer func() {
		if r.MultipartForm != nil {
			_ = r.MultipartForm.RemoveAll()
		}
	}()
	file, header, err := r.FormFile("file")
	if err != nil {
		writeError(w, http.StatusBadRequest, "file is required")
		return
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, maxCVBytes+1))
	if err != nil {
		writeError(w, http.StatusBadRequest, "could not read file")
		return
	}
	if len(data) == 0 {
		writeError(w, http.StatusBadRequest, "file is empty")
		return
	}
	if len(data) > maxCVBytes {
		writeError(w, http.StatusRequestEntityTooLarge, "file must be 2 MB or smaller")
		return
	}
	fileName := sanitizeUploadFileName(header.Filename)
	if fileName == "" {
		writeError(w, http.StatusBadRequest, "file_name is required")
		return
	}
	ext := ""
	if dot := strings.LastIndexByte(fileName, '.'); dot >= 0 {
		ext = strings.ToLower(fileName[dot:])
	}
	if ext != ".pdf" && ext != ".docx" {
		writeError(w, http.StatusBadRequest, "only PDF and DOCX files are supported")
		return
	}
	mimeType, ok := detectCVType(ext, data)
	if !ok {
		writeError(w, http.StatusBadRequest, "file content does not match PDF or DOCX")
		return
	}
	include := true
	if raw := strings.TrimSpace(r.FormValue("include_in_ai_memory")); raw != "" {
		parsed, err := strconv.ParseBool(raw)
		if err != nil {
			writeError(w, http.StatusBadRequest, "include_in_ai_memory must be true or false")
			return
		}
		include = parsed
	}
	var roleTag *string
	if raw := r.FormValue("role_tag"); strings.TrimSpace(raw) != "" {
		value := raw
		roleTag = &value
	}
	objectKey := "cvs/" + user.ID + "/" + uuid.NewString() + ext
	sum := sha256.Sum256(data)
	shaHex := hex.EncodeToString(sum[:])
	size := int64(len(data))
	create, err := validateCVInput(user.ID, cvInput{
		FileName:          fileName,
		RoleTag:           roleTag,
		MimeType:          mimeType,
		SizeBytes:         &size,
		SHA256:            &shaHex,
		R2ObjectKey:       objectKey,
		IncludeInAIMemory: &include,
	})
	if err != nil {
		writeValidation(w, err)
		return
	}
	if !h.limiter.Allow(user.ID, actionCVUpload, h.now()) {
		h.logAbuse(r, "cv_upload", "rate_limited")
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	if !h.limiter.Allow(user.ID, actionCVParse, h.now()) {
		h.logAbuse(r, "cv_parse", "rate_limited")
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
		h.logAbuse(r, "cv_quota", "quota_exceeded")
		writeError(w, http.StatusTooManyRequests, "cv quota exceeded")
		return
	}
	if err := h.storage.Put(r.Context(), storage.KindCVs, create.R2ObjectKey, data, create.MimeType); err != nil {
		h.logError(r, "cv storage upload failed", err)
		writeError(w, http.StatusServiceUnavailable, "cv storage unavailable")
		return
	}
	cv, err := h.store.CreateCVWithJob(r.Context(), user.ID, create, h.parserVersion)
	if err != nil {
		cleanupCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		if delErr := h.storage.Delete(cleanupCtx, storage.KindCVs, create.R2ObjectKey); delErr != nil {
			h.logError(r, "cv storage cleanup failed", delErr)
		}
		cancel()
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, cv)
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
		h.logAbuse(r, "cv_upload", "rate_limited")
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
		h.logAbuse(r, "cv_quota", "quota_exceeded")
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
	cv, err := h.store.GetCV(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if err := h.store.DeleteCV(r.Context(), user.ID, id, version); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if h.storage != nil && cv.R2ObjectKey != nil && *cv.R2ObjectKey != "" {
		if err := h.storage.Delete(r.Context(), storage.KindCVs, *cv.R2ObjectKey); err != nil {
			// Metadata is deleted; a failed object delete is retried by orphan cleanup.
			h.logger.WarnContext(r.Context(), "cv object delete failed",
				"error_code", storage.ErrorCode(err))
		}
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleCVUploadURL(w http.ResponseWriter, r *http.Request, user auth.User) {
	if h.storage == nil {
		writeError(w, http.StatusServiceUnavailable, "storage unavailable")
		return
	}
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	cv, err := h.store.GetCV(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if cv.R2ObjectKey == nil || *cv.R2ObjectKey == "" || cv.MimeType == nil || cv.SizeBytes == nil {
		writeError(w, http.StatusNotFound, "cv file not available")
		return
	}
	req, err := h.storage.PresignPut(
		r.Context(), storage.KindCVs, user.ID, *cv.R2ObjectKey,
		*cv.MimeType, *cv.SizeBytes, 0,
	)
	if err != nil {
		h.writeStorageError(w, r, "presign_put", err)
		return
	}
	writeJSON(w, http.StatusOK, req)
}

func (h *Handler) handleCVDownloadURL(w http.ResponseWriter, r *http.Request, user auth.User) {
	if h.storage == nil {
		writeError(w, http.StatusServiceUnavailable, "storage unavailable")
		return
	}
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	cv, err := h.store.GetCV(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if cv.R2ObjectKey == nil || *cv.R2ObjectKey == "" {
		writeError(w, http.StatusNotFound, "cv file not available")
		return
	}
	req, err := h.storage.PresignGet(
		r.Context(), storage.KindCVs, user.ID, *cv.R2ObjectKey, 0,
	)
	if err != nil {
		h.writeStorageError(w, r, "presign_get", err)
		return
	}
	writeJSON(w, http.StatusOK, req)
}

func (h *Handler) writeStorageError(w http.ResponseWriter, r *http.Request, operation string, err error) {
	code := storage.ErrorCode(err)
	var validation *storage.ValidationError
	switch {
	case errors.As(err, &validation):
		writeError(w, http.StatusBadRequest, "invalid storage request")
	case errors.Is(err, storage.ErrNotFound):
		writeError(w, http.StatusNotFound, "not found")
	case errors.Is(err, storage.ErrDisabled), errors.Is(err, storage.ErrUnconfigured),
		errors.Is(err, storage.ErrUnavailable), errors.Is(err, storage.ErrAccessDenied):
		h.logger.WarnContext(r.Context(), "object storage unavailable",
			"operation", operation, "error_code", code)
		writeError(w, http.StatusServiceUnavailable, "storage unavailable")
	default:
		h.logger.ErrorContext(r.Context(), "object storage operation failed",
			"operation", operation, "error_code", code)
		writeError(w, http.StatusInternalServerError, "storage error")
	}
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

func (h *Handler) handleListApplicationEvents(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	events, total, err := h.store.ListApplicationEvents(r.Context(), user.ID, id, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(events, limit, offset, total))
}

func (h *Handler) handleGetCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	letter, err := h.store.GetCoverLetter(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, letter)
}

func (h *Handler) handleExport(w http.ResponseWriter, r *http.Request, user auth.User) {
	bundle, err := h.store.Export(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, ExportResponse{
		User:                user,
		Profile:             bundle.Profile,
		Preferences:         bundle.Preferences,
		Facts:               bundle.Facts,
		CVs:                 bundle.CVs,
		SavedJobs:           bundle.SavedJobs,
		Applications:        bundle.Applications,
		ApplicationEvents:   bundle.ApplicationEvents,
		TailoredResumes:     bundle.TailoredResumes,
		CoverLetters:        bundle.CoverLetters,
		CoverLetterVersions: bundle.CoverLetterVersions,
		CloseReports:        bundle.CloseReports,
		ExportedAt:          h.now().UTC(),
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
		h.logAbuse(r, "close_report", "rate_limited")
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

// ------------------------------------------------------------------ cover letters

var errAIServiceUnavailable = errors.New("ai service unavailable")

func derefString(value *string) string {
	if value == nil {
		return ""
	}
	return *value
}

func parseCoverLetterClaims(raw json.RawMessage) []aiclient.CoverLetterClaim {
	claims := make([]aiclient.CoverLetterClaim, 0)
	if len(bytes.TrimSpace(raw)) == 0 {
		return claims
	}
	if err := json.Unmarshal(raw, &claims); err != nil {
		return make([]aiclient.CoverLetterClaim, 0)
	}
	if claims == nil {
		claims = make([]aiclient.CoverLetterClaim, 0)
	}
	return claims
}

func coverLetterJobFromSnapshot(
	jobKey *int64,
	snapshot json.RawMessage,
	customJD *string,
) aiclient.CoverLetterJob {
	job := aiclient.CoverLetterJob{JobKey: jobKey}
	if len(bytes.TrimSpace(snapshot)) > 0 {
		var raw struct {
			Title       string   `json:"title"`
			Company     string   `json:"company"`
			Location    string   `json:"location"`
			Summary     string   `json:"summary"`
			Description string   `json:"description"`
			Skills      []string `json:"skills"`
			SkillTags   []string `json:"skill_tags"`
		}
		if err := json.Unmarshal(snapshot, &raw); err == nil {
			job.Title = raw.Title
			job.Company = raw.Company
			job.Location = raw.Location
			job.Summary = raw.Summary
			job.Description = raw.Description
			job.Skills = raw.Skills
			if len(job.Skills) == 0 {
				job.Skills = raw.SkillTags
			}
		}
	}
	return job
}

func (h *Handler) coverLetterContext(ctx context.Context, userID string) (aiclient.CoverLetterProfile, []aiclient.CoverLetterFact, error) {
	profile, err := h.store.GetMe(ctx, userID)
	if err != nil {
		return aiclient.CoverLetterProfile{}, nil, err
	}
	verified := true
	facts, _, err := h.store.ListFacts(ctx, userID, 100, 0, nil, &verified)
	if err != nil {
		return aiclient.CoverLetterProfile{}, nil, err
	}
	aiFacts := make([]aiclient.CoverLetterFact, 0, len(facts))
	for _, fact := range facts {
		if !fact.Verified {
			continue
		}
		aiFacts = append(aiFacts, aiclient.CoverLetterFact{
			ID:           fact.ID,
			Kind:         fact.Kind,
			Title:        fact.Title,
			Organization: fact.Organization,
			Location:     fact.Location,
			StartDate:    fact.StartDate,
			EndDate:      fact.EndDate,
			IsCurrent:    fact.IsCurrent,
			Bullets:      fact.Bullets,
			Skills:       fact.Skills,
			Verified:     true,
		})
	}
	return aiclient.CoverLetterProfile{
		FullName:        profile.FullName,
		Headline:        profile.Headline,
		Summary:         profile.Summary,
		Skills:          profile.Skills,
		YearsExperience: profile.YearsExperience,
	}, aiFacts, nil
}

func coverLetterAIMessage(code string, status int) string {
	switch code {
	case "unsupported_claims":
		return "unsupported claims flagged"
	case "facts_required":
		return "approved facts required"
	case "target_job_required":
		return "target job or job description is required"
	case "input_too_long":
		return "input too long"
	case "invalid_tone":
		return "tone is invalid"
	case "llm_kill_switch":
		return "AI service disabled"
	case "llm_spend_cap":
		return "AI spend cap reached"
	case "llm_user_quota":
		return "quota exceeded"
	case "llm_unavailable":
		return "AI service unavailable"
	case "invalid_model_output":
		return "cover letter generation failed"
	}
	if status == http.StatusTooManyRequests {
		return "quota exceeded"
	}
	if status >= 500 {
		return "AI service unavailable"
	}
	return "invalid AI request"
}

func (h *Handler) writeAIError(w http.ResponseWriter, r *http.Request, err error) {
	var apiErr *aiclient.APIError
	if errors.As(err, &apiErr) && apiErr != nil {
		status := apiErr.StatusCode
		if status < 400 || status > 599 {
			status = http.StatusBadGateway
		}
		if apiErr.Code == "llm_kill_switch" || apiErr.Code == "llm_spend_cap" {
			status = http.StatusServiceUnavailable
		}
		if apiErr.Code == "llm_user_quota" {
			status = http.StatusTooManyRequests
		}
		message := coverLetterAIMessage(apiErr.Code, status)
		if len(bytes.TrimSpace(apiErr.FactCheck)) > 0 {
			writeJSON(w, status, map[string]any{
				"error":      message,
				"fact_check": apiErr.FactCheck,
			})
			return
		}
		writeError(w, status, message)
		return
	}
	h.logger.WarnContext(r.Context(), "ai service request failed",
		"error_type", fmt.Sprintf("%T", err))
	writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
}

func writeFlaggedCoverLetter(w http.ResponseWriter, factCheck json.RawMessage) {
	if len(bytes.TrimSpace(factCheck)) == 0 {
		factCheck = json.RawMessage(`{}`)
	}
	writeJSON(w, http.StatusUnprocessableEntity, map[string]any{
		"error":      "unsupported claims flagged",
		"fact_check": factCheck,
	})
}

func (h *Handler) verifyCoverLetterContent(
	ctx context.Context,
	userID string,
	job aiclient.CoverLetterJob,
	content string,
	existingClaims json.RawMessage,
) (json.RawMessage, json.RawMessage, bool, error) {
	if h.coverLetterAI == nil {
		return nil, nil, false, errAIServiceUnavailable
	}
	profile, facts, err := h.coverLetterContext(ctx, userID)
	if err != nil {
		return nil, nil, false, err
	}
	if len(facts) == 0 {
		return nil, nil, false, validationErr("approved facts required")
	}
	response, err := h.coverLetterAI.VerifyCoverLetter(ctx, aiclient.CoverLetterVerifyRequest{
		Facts:   facts,
		Job:     job,
		Profile: profile,
		Content: content,
		Claims:  parseCoverLetterClaims(existingClaims),
	})
	if err != nil {
		return nil, nil, false, err
	}
	claims := response.Claims
	if len(claims) == 0 {
		claims = response.FactCheck.Claims
	}
	if claims == nil {
		claims = make([]aiclient.CoverLetterClaim, 0)
	}
	claimsJSON, err := json.Marshal(claims)
	if err != nil {
		return nil, nil, false, err
	}
	factCheckJSON, err := json.Marshal(response.FactCheck)
	if err != nil {
		return nil, nil, false, err
	}
	return claimsJSON, factCheckJSON, response.FactCheck.OK, nil
}

func (h *Handler) handleListCoverLetters(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	var jobKey *int64
	if raw := r.URL.Query().Get("job_key"); raw != "" {
		parsed, ok := parseJobKey(raw)
		if !ok {
			writeError(w, http.StatusBadRequest, "invalid job_key")
			return
		}
		jobKey = &parsed
	}
	items, total, err := h.store.ListCoverLetters(r.Context(), user.ID, limit, offset, jobKey)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(items, limit, offset, total))
}

func (h *Handler) handleCreateCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in coverLetterInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateCoverLetterInput(in, true)
	if err != nil {
		writeValidation(w, err)
		return
	}
	cl, err := h.store.CreateCoverLetter(r.Context(), user.ID, create)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, cl)
}

func (h *Handler) handleGenerateCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in coverLetterInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	create, err := validateCoverLetterInput(in, false)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if h.coverLetterAI == nil {
		writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
		return
	}
	if !h.limiter.AllowCoverLetter(user.ID, h.now()) {
		h.logAbuse(r, "cover_letter", "rate_limited")
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	if create.TailoredResumeID != nil {
		if _, err := h.store.GetTailoredResume(r.Context(), user.ID, *create.TailoredResumeID); err != nil {
			if errors.Is(err, ErrNotFound) {
				writeError(w, http.StatusBadRequest, "referenced resource not found")
				return
			}
			h.writeStoreError(w, r, err)
			return
		}
	}
	profile, facts, err := h.coverLetterContext(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if len(facts) == 0 {
		writeError(w, http.StatusBadRequest, "approved facts required")
		return
	}
	draft, err := h.coverLetterAI.GenerateCoverLetter(r.Context(), aiclient.CoverLetterGenerateRequest{
		UserID:       user.ID,
		Job:          coverLetterJobFromSnapshot(create.JobKey, create.JobSnapshot, create.CustomJD),
		JDText:       derefString(create.CustomJD),
		Facts:        facts,
		Profile:      profile,
		Notes:        derefString(create.Notes),
		Tone:         create.Tone,
		Instructions: derefString(create.Instructions),
		Title:        derefString(create.Title),
	})
	if err != nil {
		h.writeAIError(w, r, err)
		return
	}
	factCheckJSON, err := json.Marshal(draft.FactCheck)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if !draft.FactCheck.OK {
		writeFlaggedCoverLetter(w, factCheckJSON)
		return
	}
	claims := draft.Claims
	if len(claims) == 0 {
		claims = draft.FactCheck.Claims
	}
	if claims == nil {
		claims = make([]aiclient.CoverLetterClaim, 0)
	}
	claimsJSON, err := json.Marshal(claims)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	title := draft.Title
	if title == "" {
		title = derefString(create.Title)
	}
	tone := draft.Tone
	if tone == "" {
		tone = create.Tone
	}
	var model *string
	if draft.Model != "" {
		value := draft.Model
		model = &value
	}
	generatedAt := h.now().UTC()
	cl, err := h.store.CreateCoverLetter(r.Context(), user.ID, coverLetterCreate{
		JobKey:           create.JobKey,
		JobSnapshot:      create.JobSnapshot,
		CustomJD:         create.CustomJD,
		TailoredResumeID: create.TailoredResumeID,
		Title:            &title,
		Content:          draft.Content,
		Tone:             tone,
		Notes:            create.Notes,
		Instructions:     create.Instructions,
		Claims:           claimsJSON,
		FactCheck:        factCheckJSON,
		Model:            model,
		GeneratedAt:      &generatedAt,
	})
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusCreated, cl)
}

func (h *Handler) handlePatchCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in coverLetterPatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	patch, err := validateCoverLetterPatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	current, err := h.store.GetCoverLetter(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if patch.ExpectedVersion != nil && *patch.ExpectedVersion != current.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	title := current.Title
	if patch.Title.Set {
		title = patch.Title.Value
	}
	content := current.Content
	if patch.Content.Set {
		content = *patch.Content.Value
	}
	tone := current.Tone
	if patch.Tone.Set {
		tone = *patch.Tone.Value
	}
	notes := current.UserNotes
	if patch.Notes.Set {
		notes = patch.Notes.Value
	}
	claims := current.Claims
	factCheck := current.FactCheck
	status := current.Status
	approvedAt := current.ApprovedAt
	contentChanged := patch.Content.Set && content != current.Content
	if contentChanged {
		job := coverLetterJobFromSnapshot(current.JobKey, current.JobSnapshot, current.CustomJD)
		verifiedClaims, verifiedFactCheck, _, err := h.verifyCoverLetterContent(
			r.Context(), user.ID, job, content, nil,
		)
		if err != nil {
			if errors.Is(err, errAIServiceUnavailable) {
				writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
				return
			}
			if writeValidation(w, err) {
				return
			}
			var apiErr *aiclient.APIError
			if errors.As(err, &apiErr) {
				h.writeAIError(w, r, err)
				return
			}
			h.writeStoreError(w, r, err)
			return
		}
		claims = verifiedClaims
		factCheck = verifiedFactCheck
		status = "draft"
		approvedAt = nil
	}
	updated, err := h.store.UpdateCoverLetter(r.Context(), user.ID, current.ID, current.Version, coverLetterRevision{
		Title:        title,
		Content:      content,
		Tone:         tone,
		Notes:        notes,
		Claims:       claims,
		FactCheck:    factCheck,
		Model:        current.Model,
		Instructions: current.Instructions,
		Status:       status,
		ApprovedAt:   approvedAt,
	})
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (h *Handler) handleDeleteCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if err := h.store.DeleteCoverLetter(r.Context(), user.ID, id, version); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleRegenerateCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in coverLetterRegenerateInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	regen, err := validateCoverLetterRegenerate(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	current, err := h.store.GetCoverLetter(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if regen.ExpectedVersion != nil && *regen.ExpectedVersion != current.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	if h.coverLetterAI == nil {
		writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
		return
	}
	if !h.limiter.AllowCoverLetter(user.ID, h.now()) {
		h.logAbuse(r, "cover_letter", "rate_limited")
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	profile, facts, err := h.coverLetterContext(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if len(facts) == 0 {
		writeError(w, http.StatusBadRequest, "approved facts required")
		return
	}
	tone := current.Tone
	if regen.Tone.Set {
		tone = *regen.Tone.Value
	}
	notes := current.UserNotes
	if regen.Notes.Set {
		notes = regen.Notes.Value
	}
	draft, err := h.coverLetterAI.GenerateCoverLetter(r.Context(), aiclient.CoverLetterGenerateRequest{
		UserID:          user.ID,
		Job:             coverLetterJobFromSnapshot(current.JobKey, current.JobSnapshot, current.CustomJD),
		JDText:          derefString(current.CustomJD),
		Facts:           facts,
		Profile:         profile,
		Notes:           derefString(notes),
		Tone:            tone,
		Instructions:    regen.Instructions,
		PreviousContent: current.Content,
		Title:           derefString(current.Title),
	})
	if err != nil {
		h.writeAIError(w, r, err)
		return
	}
	factCheckJSON, err := json.Marshal(draft.FactCheck)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if !draft.FactCheck.OK {
		writeFlaggedCoverLetter(w, factCheckJSON)
		return
	}
	claims := draft.Claims
	if len(claims) == 0 {
		claims = draft.FactCheck.Claims
	}
	if claims == nil {
		claims = make([]aiclient.CoverLetterClaim, 0)
	}
	claimsJSON, err := json.Marshal(claims)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	title := current.Title
	if draft.Title != "" {
		value := draft.Title
		title = &value
	}
	if draft.Tone != "" {
		tone = draft.Tone
	}
	var model *string
	if draft.Model != "" {
		value := draft.Model
		model = &value
	} else {
		model = current.Model
	}
	generatedAt := h.now().UTC()
	updated, err := h.store.UpdateCoverLetter(r.Context(), user.ID, current.ID, current.Version, coverLetterRevision{
		Title:        title,
		Content:      draft.Content,
		Tone:         tone,
		Notes:        notes,
		Claims:       claimsJSON,
		FactCheck:    factCheckJSON,
		Model:        model,
		Instructions: &regen.Instructions,
		Status:       "draft",
		ApprovedAt:   nil,
		GeneratedAt:  &generatedAt,
	})
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (h *Handler) handleApproveCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in coverLetterApproveInput
	if err := readOptionalJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	expectedVersion, err := validateCoverLetterApprove(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	current, err := h.store.GetCoverLetter(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if expectedVersion != nil && *expectedVersion != current.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	job := coverLetterJobFromSnapshot(current.JobKey, current.JobSnapshot, current.CustomJD)
	claims, factCheck, verified, err := h.verifyCoverLetterContent(
		r.Context(), user.ID, job, current.Content, current.Claims,
	)
	if err != nil {
		if errors.Is(err, errAIServiceUnavailable) {
			writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
			return
		}
		if writeValidation(w, err) {
			return
		}
		var apiErr *aiclient.APIError
		if errors.As(err, &apiErr) {
			h.writeAIError(w, r, err)
			return
		}
		h.writeStoreError(w, r, err)
		return
	}
	if !verified {
		writeFlaggedCoverLetter(w, factCheck)
		return
	}
	approved, err := h.store.ApproveCoverLetter(
		r.Context(), user.ID, current.ID, current.Version, claims, factCheck,
	)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, approved)
}

func (h *Handler) handleRestoreCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in coverLetterRestoreInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	sourceVersion, err := validateCoverLetterRestore(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	restored, err := h.store.RestoreCoverLetterVersion(r.Context(), user.ID, id, sourceVersion)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, restored)
}

func (h *Handler) handleListCoverLetterVersions(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if _, err := h.store.GetCoverLetter(r.Context(), user.ID, id); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	items, total, err := h.store.ListCoverLetterVersions(r.Context(), user.ID, id, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(items, limit, offset, total))
}

func (h *Handler) handleExportCoverLetter(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	current, err := h.store.GetCoverLetter(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if h.coverLetterAI == nil {
		writeError(w, http.StatusServiceUnavailable, "AI service unavailable")
		return
	}
	title := derefString(current.Title)
	if title == "" {
		title = "Cover letter"
	}
	pdf, err := h.coverLetterAI.RenderCoverLetterPDF(r.Context(), aiclient.CoverLetterPDFRequest{
		Title:   title,
		Content: current.Content,
	})
	if err != nil {
		h.writeAIError(w, r, err)
		return
	}
	if _, err := h.store.MarkCoverLetterExported(r.Context(), user.ID, current.ID); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.Header().Set("Content-Type", "application/pdf")
	w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="cover-letter-%s.pdf"`, current.ID))
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Length", strconv.Itoa(len(pdf)))
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(pdf)
}

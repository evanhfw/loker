package core

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"strconv"
	"sync"
	"time"

	"github.com/evanhfw/loker/go/internal/auth"
)

// TailorAI is the Python Resume Studio AI client surface.
type TailorAI interface {
	PlanResume(ctx context.Context, payload []byte) ([]byte, error)
	DraftResume(ctx context.Context, payload []byte) ([]byte, error)
	VerifyResume(ctx context.Context, payload []byte) ([]byte, error)
	RenderResumePDF(ctx context.Context, payload []byte) ([]byte, error)
	RenderResumeHTML(ctx context.Context, payload []byte) ([]byte, error)
}

type tailorLocks struct {
	mu     sync.Mutex
	active map[string]bool
}

func newTailorLocks() *tailorLocks {
	return &tailorLocks{active: map[string]bool{}}
}

func (l *tailorLocks) tryLock(userID string) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.active[userID] {
		return false
	}
	l.active[userID] = true
	return true
}

func (l *tailorLocks) unlock(userID string) {
	l.mu.Lock()
	delete(l.active, userID)
	l.mu.Unlock()
}

type globalTailorCap struct {
	mu    sync.Mutex
	limit int
	count int
	reset time.Time
}

func newGlobalTailorCap(limit int) *globalTailorCap {
	return &globalTailorCap{limit: limit}
}

func (g *globalTailorCap) allow(now time.Time) bool {
	if g.limit <= 0 {
		return true
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	if !g.reset.After(now) {
		dayStart := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.UTC)
		g.reset = dayStart.Add(24 * time.Hour)
		g.count = 0
	}
	if g.count >= g.limit {
		return false
	}
	g.count++
	return true
}

func parseOptionalBoolQuery(r *http.Request, key string) (*bool, error) {
	raw := r.URL.Query().Get(key)
	if raw == "" {
		return nil, nil
	}
	value, err := strconv.ParseBool(raw)
	if err != nil {
		return nil, validationErr(key + " must be true or false")
	}
	return &value, nil
}

func factCheckStatus(raw json.RawMessage) (string, bool) {
	var body struct {
		Status string `json:"status"`
	}
	if err := json.Unmarshal(raw, &body); err != nil {
		return "", false
	}
	switch body.Status {
	case "passed", "warning", "blocked":
		return body.Status, true
	default:
		return "", false
	}
}

func validateAIObject(raw json.RawMessage, field string, max int) (json.RawMessage, error) {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return nil, fmt.Errorf("%s missing", field)
	}
	var obj map[string]json.RawMessage
	if err := json.Unmarshal(trimmed, &obj); err != nil || obj == nil {
		return nil, fmt.Errorf("%s must be object", field)
	}
	var compact bytes.Buffer
	if err := json.Compact(&compact, trimmed); err != nil {
		return nil, err
	}
	if compact.Len() > max {
		return nil, fmt.Errorf("%s too large", field)
	}
	return json.RawMessage(compact.Bytes()), nil
}

type aiPlanEnvelope struct {
	Plan json.RawMessage `json:"plan"`
}

type aiDraftEnvelope struct {
	Content   json.RawMessage `json:"content"`
	FactCheck json.RawMessage `json:"fact_check"`
}

type aiVerifyEnvelope struct {
	FactCheck json.RawMessage `json:"fact_check"`
}

func (h *Handler) writeTailorAIError(w http.ResponseWriter, r *http.Request, err error) {
	h.logger.ErrorContext(r.Context(), "tailoring ai call failed", "error_type", fmt.Sprintf("%T", err))
	status := http.StatusBadGateway
	var statusErr interface{ StatusCode() int }
	if errors.As(err, &statusErr) {
		status = statusErr.StatusCode()
	}
	switch status {
	case http.StatusServiceUnavailable:
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
	case http.StatusTooManyRequests:
		writeError(w, http.StatusTooManyRequests, "ai service rate limited")
	case http.StatusRequestTimeout, http.StatusGatewayTimeout:
		writeError(w, http.StatusGatewayTimeout, "ai service timeout")
	case http.StatusBadRequest, http.StatusUnprocessableEntity:
		writeError(w, http.StatusUnprocessableEntity, "ai request rejected")
	default:
		writeError(w, http.StatusBadGateway, "ai service failed")
	}
}

func (h *Handler) enterTailor(w http.ResponseWriter, r *http.Request, user auth.User) (func(), bool) {
	if !h.tailorLocks.tryLock(user.ID) {
		w.Header().Set("Retry-After", "5")
		writeError(w, http.StatusTooManyRequests, "tailoring already in progress")
		return nil, false
	}
	release := func() { h.tailorLocks.unlock(user.ID) }
	if h.tailorCap != nil {
		allowed, err := h.tailorCap(r.Context())
		if err != nil {
			h.logError(r, "global tailor cap failed", err)
			release()
			writeError(w, http.StatusServiceUnavailable, "global tailoring cap unavailable")
			return nil, false
		}
		if !allowed {
			release()
			writeError(w, http.StatusTooManyRequests, "global tailoring cap reached")
			return nil, false
		}
	}
	if !h.globalCap.allow(h.now()) {
		release()
		writeError(w, http.StatusTooManyRequests, "global tailoring cap reached")
		return nil, false
	}
	return release, true
}

func (h *Handler) checkTailorWindow(w http.ResponseWriter, r *http.Request, userID string, now time.Time) (int, bool) {
	count, oldest, err := h.store.TailoredResumeQuota(r.Context(), userID, now.Add(-h.limits.TailorDailyWindow))
	if err != nil {
		h.writeStoreError(w, r, err)
		return 0, false
	}
	if count >= h.limits.TailorDailyLimit {
		retry := int(h.limits.TailorDailyWindow / time.Second)
		if oldest != nil {
			wait := oldest.Add(h.limits.TailorDailyWindow).Sub(now)
			if wait > time.Second {
				retry = int(math.Ceil(wait.Seconds()))
			} else {
				retry = 1
			}
		}
		if retry < 1 {
			retry = 1
		}
		w.Header().Set("Retry-After", strconv.Itoa(retry))
		writeError(w, http.StatusTooManyRequests, "daily tailor quota exceeded")
		return 0, false
	}
	if !h.limiter.AllowTailor(userID, now) {
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return 0, false
	}
	return count, true
}

func (h *Handler) loadTailorProfile(ctx context.Context, user auth.User) (Profile, Preferences, error) {
	profile, err := h.store.GetMe(ctx, user.ID)
	if err != nil {
		return Profile{}, Preferences{}, err
	}
	prefs, err := h.store.GetPreferences(ctx, user.ID)
	if err != nil {
		return Profile{}, Preferences{}, err
	}
	return profile, prefs, nil
}

func buildTailorPayload(
	user auth.User,
	jobKey *int64,
	jobSnapshot json.RawMessage,
	customJD, targetTitle *string,
	facts []Fact,
	profile Profile,
	prefs Preferences,
) map[string]any {
	var jobKeyValue any
	if jobKey != nil {
		jobKeyValue = *jobKey
	}
	profilePayload := map[string]any{
		"full_name":        profile.FullName,
		"headline":         profile.Headline,
		"phone":            profile.Phone,
		"location":         profile.Location,
		"portfolio_url":    profile.PortfolioURL,
		"linkedin_url":     profile.LinkedInURL,
		"summary":          profile.Summary,
		"skills":           profile.Skills,
		"years_experience": profile.YearsExperience,
		"email":            user.Email,
	}
	prefsPayload := map[string]any{
		"preferred_functions": prefs.PreferredFunctions,
		"role_families":       prefs.RoleFamilies,
		"preferred_location":  prefs.PreferredLocation,
		"work_setups":         prefs.WorkSetups,
		"preferred_level":     prefs.PreferredLevel,
		"skills":              prefs.Skills,
		"min_salary":          prefs.MinSalary,
		"salary_currency":     prefs.SalaryCurrency,
	}
	return map[string]any{
		"user_id":      user.ID,
		"job_key":      jobKeyValue,
		"job":          jobSnapshot,
		"custom_jd":    customJD,
		"target_title": targetTitle,
		"facts":        facts,
		"profile":      profilePayload,
		"preferences":  prefsPayload,
	}
}

func mergePlanSelection(raw json.RawMessage, selected []string, hasSelection bool, notes *string) (json.RawMessage, error) {
	var plan map[string]any
	if len(bytes.TrimSpace(raw)) > 0 {
		if err := json.Unmarshal(raw, &plan); err != nil {
			return nil, err
		}
	}
	if plan == nil {
		plan = map[string]any{}
	}
	if hasSelection {
		plan["selected_fact_ids"] = selected
		allowed := make(map[string]bool, len(selected))
		for _, id := range selected {
			allowed[id] = true
		}
		if sections, ok := plan["sections"].([]any); ok {
			filtered := make([]any, 0, len(sections))
			for _, item := range sections {
				section, ok := item.(map[string]any)
				if !ok {
					continue
				}
				if allowed[fmt.Sprint(section["fact_id"])] {
					filtered = append(filtered, section)
				}
			}
			plan["sections"] = filtered
		}
	}
	if notes != nil {
		plan["approval_notes"] = *notes
	}
	return json.Marshal(plan)
}

func decodeAIPlan(raw []byte) (json.RawMessage, error) {
	var env aiPlanEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		return nil, err
	}
	return validateAIObject(env.Plan, "plan", 1<<20)
}

func decodeAIDraft(raw []byte) (json.RawMessage, json.RawMessage, error) {
	var env aiDraftEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		return nil, nil, err
	}
	content, err := validateAIObject(env.Content, "content", maxTailoredContentBytes)
	if err != nil {
		return nil, nil, err
	}
	factCheck, err := validateAIObject(env.FactCheck, "fact_check", 1<<20)
	if err != nil {
		return nil, nil, err
	}
	if _, ok := factCheckStatus(factCheck); !ok {
		return nil, nil, errors.New("invalid fact_check status")
	}
	return content, factCheck, nil
}

func decodeAIVerify(raw []byte) (json.RawMessage, error) {
	var env aiVerifyEnvelope
	if err := json.Unmarshal(raw, &env); err != nil {
		return nil, err
	}
	factCheck, err := validateAIObject(env.FactCheck, "fact_check", 1<<20)
	if err != nil {
		return nil, err
	}
	if _, ok := factCheckStatus(factCheck); !ok {
		return nil, errors.New("invalid fact_check status")
	}
	return factCheck, nil
}

func hasFactID(facts []Fact, id string) bool {
	for _, fact := range facts {
		if fact.ID == id {
			return true
		}
	}
	return false
}

// ------------------------------------------------------------------ handlers

func (h *Handler) handleListTailoredResumes(w http.ResponseWriter, r *http.Request, user auth.User) {
	limit, offset, err := parsePagination(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	items, total, err := h.store.ListTailoredResumes(r.Context(), user.ID, limit, offset)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, page(items, limit, offset, total))
}

func (h *Handler) handleGetTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, resume)
}

func (h *Handler) handlePlanTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	var in tailoredResumePlanInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	values, err := validateTailoredResumePlanInput(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if h.tailorAI == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	facts, err := h.store.ListVerifiedFacts(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if len(facts) == 0 {
		writeError(w, http.StatusUnprocessableEntity, "approved facts required")
		return
	}
	release, ok := h.enterTailor(w, r, user)
	if !ok {
		return
	}
	defer release()
	now := h.now().UTC()
	used, ok := h.checkTailorWindow(w, r, user.ID, now)
	if !ok {
		return
	}
	profile, prefs, err := h.loadTailorProfile(r.Context(), user)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	payload := buildTailorPayload(
		user, values.JobKey, values.JobSnapshot, values.CustomJD,
		values.TargetTitle, facts, profile, prefs,
	)
	rawPayload, err := json.Marshal(payload)
	if err != nil {
		h.logError(r, "marshal tailor plan payload failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	rawPlan, err := h.tailorAI.PlanResume(r.Context(), rawPayload)
	if err != nil {
		h.writeTailorAIError(w, r, err)
		return
	}
	plan, err := decodeAIPlan(rawPlan)
	if err != nil {
		h.logError(r, "invalid AI plan response", err)
		writeError(w, http.StatusBadGateway, "ai service failed")
		return
	}
	resume, err := h.store.CreateTailoredResume(r.Context(), user.ID, tailoredResumeCreate{
		JobKey:      values.JobKey,
		JobSnapshot: values.JobSnapshot,
		CustomJD:    values.CustomJD,
		TargetTitle: values.TargetTitle,
		Plan:        plan,
	})
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	remaining := TailoredResumeQuotaRemaining(h.limits.TailorDailyLimit, used+1)
	w.Header().Set("X-Tailor-Daily-Remaining", strconv.Itoa(remaining))
	writeJSON(w, http.StatusCreated, resume)
}

func (h *Handler) handleApproveTailoredResumePlan(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in tailoredResumePlanApproveInput
	if err := readOptionalJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	values, err := validateTailoredResumePlanApprove(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if resume.Status != "draft" || resume.PlanApprovedAt != nil {
		writeError(w, http.StatusConflict, "invalid state")
		return
	}
	if values.Version != nil && *values.Version != resume.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	if h.tailorAI == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	facts, err := h.store.ListVerifiedFacts(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if len(facts) == 0 {
		writeError(w, http.StatusUnprocessableEntity, "approved facts required")
		return
	}
	for _, factID := range values.SelectedIDs {
		if !hasFactID(facts, factID) {
			writeError(w, http.StatusBadRequest, "selected_fact_ids contains unknown fact")
			return
		}
	}
	updatedPlan, err := mergePlanSelection(resume.Plan, values.SelectedIDs, values.HasSelection, values.Notes)
	if err != nil {
		h.logError(r, "merge plan selection failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	release, ok := h.enterTailor(w, r, user)
	if !ok {
		return
	}
	defer release()
	if !h.limiter.AllowTailor(user.ID, h.now()) {
		w.Header().Set("Retry-After", strconv.Itoa(h.limiter.RetryAfter()))
		writeError(w, http.StatusTooManyRequests, "rate limit exceeded")
		return
	}
	profile, prefs, err := h.loadTailorProfile(r.Context(), user)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	payload := buildTailorPayload(
		user, resume.JobKey, resume.JobSnapshot, resume.CustomJD,
		resume.TargetTitle, facts, profile, prefs,
	)
	payload["plan"] = updatedPlan
	rawPayload, err := json.Marshal(payload)
	if err != nil {
		h.logError(r, "marshal tailor draft payload failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	rawDraft, err := h.tailorAI.DraftResume(r.Context(), rawPayload)
	if err != nil {
		h.writeTailorAIError(w, r, err)
		return
	}
	content, factCheck, err := decodeAIDraft(rawDraft)
	if err != nil {
		h.logError(r, "invalid AI draft response", err)
		writeError(w, http.StatusBadGateway, "ai service failed")
		return
	}
	expected := resume.Version
	updated, err := h.store.ApproveTailoredResumePlan(
		r.Context(), user.ID, id, &expected, updatedPlan, content, factCheck,
	)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (h *Handler) handlePatchTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in tailoredResumePatchInput
	if err := readJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	values, err := validateTailoredResumePatch(in)
	if err != nil {
		writeValidation(w, err)
		return
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if resume.Status != "draft" && resume.Status != "approved" {
		writeError(w, http.StatusConflict, "invalid state")
		return
	}
	if values.Version != resume.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	if h.tailorAI == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	release, ok := h.enterTailor(w, r, user)
	if !ok {
		return
	}
	defer release()
	facts, err := h.store.ListVerifiedFacts(r.Context(), user.ID)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	verifyPayload, err := json.Marshal(map[string]any{
		"facts":   facts,
		"content": values.Content,
	})
	if err != nil {
		h.logError(r, "marshal verify payload failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	rawVerify, err := h.tailorAI.VerifyResume(r.Context(), verifyPayload)
	if err != nil {
		h.writeTailorAIError(w, r, err)
		return
	}
	factCheck, err := decodeAIVerify(rawVerify)
	if err != nil {
		h.logError(r, "invalid AI verify response", err)
		writeError(w, http.StatusBadGateway, "ai service failed")
		return
	}
	updated, err := h.store.UpdateTailoredResume(
		r.Context(), user.ID, id, resume.Version, values.Content, factCheck, values.TargetTitle,
	)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (h *Handler) handleApproveTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	var in tailoredResumeApproveInput
	if err := readOptionalJSONBody(w, r, &in); err != nil {
		writeValidation(w, err)
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if version == nil && in.Version != nil {
		version, err = validateOptionalVersion(in.Version)
		if err != nil {
			writeValidation(w, err)
			return
		}
	}
	ack := false
	if in.AcknowledgeWarnings != nil {
		ack = *in.AcknowledgeWarnings
	}
	queryAck, err := parseOptionalBoolQuery(r, "acknowledge_warnings")
	if err != nil {
		writeValidation(w, err)
		return
	}
	if queryAck != nil {
		ack = *queryAck
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if resume.Status == "approved" || resume.Status == "exported" {
		if version != nil && *version != resume.Version {
			writeError(w, http.StatusConflict, "version conflict")
			return
		}
		writeJSON(w, http.StatusOK, resume)
		return
	}
	if resume.Status != "draft" {
		writeError(w, http.StatusConflict, "invalid state")
		return
	}
	if version != nil && *version != resume.Version {
		writeError(w, http.StatusConflict, "version conflict")
		return
	}
	if resume.PlanApprovedAt == nil || len(bytes.TrimSpace(resume.Content)) <= 2 {
		writeError(w, http.StatusConflict, "invalid state")
		return
	}
	status, valid := factCheckStatus(resume.FactCheck)
	if !valid || status == "blocked" {
		writeError(w, http.StatusUnprocessableEntity, "fact check blocked")
		return
	}
	if status == "warning" && !ack {
		writeError(w, http.StatusBadRequest, "warnings must be acknowledged")
		return
	}
	expected := resume.Version
	updated, err := h.store.ApproveTailoredResume(r.Context(), user.ID, id, &expected)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, updated)
}

func (h *Handler) handleDiscardTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	version, err := parseOptionalVersionQuery(r)
	if err != nil {
		writeValidation(w, err)
		return
	}
	if err := h.store.DiscardTailoredResume(r.Context(), user.ID, id, version); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleExportTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if resume.Status != "approved" && resume.Status != "exported" {
		writeError(w, http.StatusConflict, "resume must be approved before export")
		return
	}
	if h.tailorAI == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	payload, err := json.Marshal(map[string]any{
		"content": resume.Content,
		"tenant":  "loker",
	})
	if err != nil {
		h.logError(r, "marshal export payload failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	pdf, err := h.tailorAI.RenderResumePDF(r.Context(), payload)
	if err != nil {
		h.writeTailorAIError(w, r, err)
		return
	}
	if !bytes.HasPrefix(pdf, []byte("%PDF")) {
		writeError(w, http.StatusBadGateway, "ai service failed")
		return
	}
	if resume.Status == "approved" {
		if _, err := h.store.MarkTailoredResumeExported(r.Context(), user.ID, id); err != nil {
			h.writeStoreError(w, r, err)
			return
		}
	}
	w.Header().Set("Content-Type", "application/pdf")
	w.Header().Set("Content-Disposition", fmt.Sprintf(`inline; filename="resume-%s.pdf"`, id[:8]))
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(pdf)
}

func hashShareToken(token string) string {
	sum := sha256.Sum256([]byte(token))
	return hex.EncodeToString(sum[:])
}

func validShareToken(token string) bool {
	if len(token) < 32 || len(token) > 128 {
		return false
	}
	for _, r := range token {
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') ||
			(r >= '0' && r <= '9') || r == '-' || r == '_' {
			continue
		}
		return false
	}
	return true
}

func (h *Handler) handleShareTailoredResume(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	resume, err := h.store.GetTailoredResume(r.Context(), user.ID, id)
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	if resume.Status != "approved" && resume.Status != "exported" {
		writeError(w, http.StatusConflict, "resume must be approved before sharing")
		return
	}
	buf := make([]byte, 32)
	if _, err := rand.Read(buf); err != nil {
		h.logError(r, "share token generation failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	token := base64.RawURLEncoding.EncodeToString(buf)
	updated, err := h.store.SetTailoredResumeShare(r.Context(), user.ID, id, hashShareToken(token))
	if err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"token":     token,
		"share_url": "/v1/shared/resumes/" + token,
		"active":    true,
		"shared_at": updated.SharedAt,
	})
}

func (h *Handler) handleRevokeTailoredResumeShare(w http.ResponseWriter, r *http.Request, user auth.User) {
	id, ok := validatePathID(w, r)
	if !ok {
		return
	}
	if err := h.store.RevokeTailoredResumeShare(r.Context(), user.ID, id); err != nil {
		h.writeStoreError(w, r, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) handleSharedResume(w http.ResponseWriter, r *http.Request) {
	if h.store == nil {
		writeError(w, http.StatusServiceUnavailable, "core data unavailable")
		return
	}
	token := r.PathValue("token")
	if !validShareToken(token) {
		writeError(w, http.StatusNotFound, "not found")
		return
	}
	resume, err := h.store.GetSharedTailoredResume(r.Context(), hashShareToken(token))
	if errors.Is(err, ErrNotFound) {
		writeError(w, http.StatusNotFound, "not found")
		return
	}
	if err != nil {
		h.logError(r, "shared resume lookup failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	if h.tailorAI == nil {
		writeError(w, http.StatusServiceUnavailable, "ai service unavailable")
		return
	}
	payload, err := json.Marshal(map[string]any{
		"content": resume.Content,
		"tenant":  "loker",
	})
	if err != nil {
		h.logError(r, "marshal share render payload failed", err)
		writeError(w, http.StatusInternalServerError, "internal error")
		return
	}
	rendered, err := h.tailorAI.RenderResumeHTML(r.Context(), payload)
	if err != nil {
		h.writeTailorAIError(w, r, err)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Robots-Tag", "noindex")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write(rendered)
}

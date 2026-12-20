package core

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"
)

type fakeTailorAI struct {
	mu              sync.Mutex
	planCalls       int
	draftCalls      int
	verifyCalls     int
	pdfCalls        int
	htmlCalls       int
	lastPlanPayload []byte
	lastDraftPay    []byte
	lastVerifyPay   []byte
	planErr         error
	draftStatus     string
	verifyMarker    string
	verifyStatus    string
	blockPlan       chan struct{}
	planStarted     chan struct{}
	planBlockOnce   sync.Once
}

func (f *fakeTailorAI) PlanResume(_ context.Context, payload []byte) ([]byte, error) {
	f.mu.Lock()
	f.planCalls++
	f.lastPlanPayload = append([]byte(nil), payload...)
	block := f.blockPlan
	started := f.planStarted
	f.mu.Unlock()
	if block != nil && started != nil {
		f.planBlockOnce.Do(func() { close(started) })
		<-block
	}
	if f.planErr != nil {
		return nil, f.planErr
	}
	var req struct {
		Facts []Fact `json:"facts"`
	}
	if err := json.Unmarshal(payload, &req); err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(req.Facts))
	sections := make([]map[string]any, 0, len(req.Facts))
	for _, fact := range req.Facts {
		ids = append(ids, fact.ID)
		sections = append(sections, map[string]any{
			"kind":    fact.Kind,
			"fact_id": fact.ID,
			"reason":  "Verified fact",
		})
	}
	return json.Marshal(map[string]any{
		"plan": map[string]any{
			"selected_fact_ids": ids,
			"sections":          sections,
			"notes":             []string{"Only approved facts are used."},
		},
	})
}

func (f *fakeTailorAI) makeContent(payload []byte) (map[string]any, error) {
	var req struct {
		Facts   []Fact `json:"facts"`
		Profile struct {
			FullName *string `json:"full_name"`
			Email    *string `json:"email"`
		} `json:"profile"`
		Plan struct {
			SelectedFactIDs []string `json:"selected_fact_ids"`
		} `json:"plan"`
	}
	if err := json.Unmarshal(payload, &req); err != nil {
		return nil, err
	}
	selected := map[string]bool{}
	for _, id := range req.Plan.SelectedFactIDs {
		selected[id] = true
	}
	sections := make([]map[string]any, 0, len(req.Facts))
	skills := make([]string, 0)
	summaryIDs := make([]string, 0)
	for _, fact := range req.Facts {
		if len(selected) > 0 && !selected[fact.ID] {
			continue
		}
		bullets := make([]map[string]any, 0, len(fact.Bullets))
		for _, bullet := range fact.Bullets {
			bullets = append(bullets, map[string]any{"text": bullet, "fact_id": fact.ID})
		}
		sections = append(sections, map[string]any{
			"kind":         fact.Kind,
			"fact_id":      fact.ID,
			"organization": fact.Organization,
			"title":        fact.Title,
			"location":     fact.Location,
			"start_date":   fact.StartDate,
			"end_date":     fact.EndDate,
			"is_current":   fact.IsCurrent,
			"bullets":      bullets,
			"skills":       fact.Skills,
		})
		skills = append(skills, fact.Skills...)
		if len(summaryIDs) == 0 {
			summaryIDs = append(summaryIDs, fact.ID)
		}
	}
	header := map[string]any{}
	if req.Profile.FullName != nil {
		header["full_name"] = *req.Profile.FullName
	}
	if req.Profile.Email != nil {
		header["email"] = *req.Profile.Email
	}
	return map[string]any{
		"header":       header,
		"summary":      map[string]any{"text": "Grounded summary.", "fact_ids": summaryIDs},
		"sections":     sections,
		"skills":       skills,
		"placeholders": []any{},
	}, nil
}

func (f *fakeTailorAI) factCheck(status string) json.RawMessage {
	if status == "" {
		status = "passed"
	}
	if status == "passed" {
		return json.RawMessage(`{"status":"passed","counts":{"red":0,"yellow":0},"findings":[]}`)
	}
	return json.RawMessage(`{"status":"` + status + `","counts":{"red":0,"yellow":1},"findings":[{"severity":"yellow","code":"missing_field","message":"phone missing"}]}`)
}

func (f *fakeTailorAI) DraftResume(_ context.Context, payload []byte) ([]byte, error) {
	f.mu.Lock()
	f.draftCalls++
	f.lastDraftPay = append([]byte(nil), payload...)
	status := f.draftStatus
	f.mu.Unlock()
	content, err := f.makeContent(payload)
	if err != nil {
		return nil, err
	}
	return json.Marshal(map[string]any{
		"content":    content,
		"fact_check": f.factCheck(status),
	})
}

func (f *fakeTailorAI) VerifyResume(_ context.Context, payload []byte) ([]byte, error) {
	f.mu.Lock()
	f.verifyCalls++
	f.lastVerifyPay = append([]byte(nil), payload...)
	marker := f.verifyMarker
	status := f.verifyStatus
	f.mu.Unlock()
	if marker != "" && bytes.Contains(payload, []byte(marker)) {
		return json.Marshal(map[string]any{
			"fact_check": map[string]any{
				"status": "blocked",
				"counts": map[string]int{"red": 1, "yellow": 0},
				"findings": []map[string]any{{
					"severity": "red",
					"code":     "unsupported_metric",
					"message":  "number not supported",
				}},
			},
		})
	}
	return json.Marshal(map[string]any{"fact_check": f.factCheck(status)})
}

func (f *fakeTailorAI) RenderResumePDF(_ context.Context, payload []byte) ([]byte, error) {
	f.mu.Lock()
	f.pdfCalls++
	f.mu.Unlock()
	return []byte("%PDF-1.4 fake tailored resume"), nil
}

func (f *fakeTailorAI) RenderResumeHTML(_ context.Context, payload []byte) ([]byte, error) {
	f.mu.Lock()
	f.htmlCalls++
	f.mu.Unlock()
	return []byte("<!doctype html><html><body><h1>Shared Resume</h1></body></html>"), nil
}

func seedTailorUser(t *testing.T, env *testEnv) (testUser, Fact) {
	t.Helper()
	alice := env.createUser("alice.resume@example.test")
	rec := env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{
		"version":   1,
		"full_name": "Alice Resume",
		"headline":  "Data Analyst",
		"phone":     "+62 812 0000 0001",
		"location":  "Jakarta",
	})
	requireStatus(t, rec, http.StatusOK)
	fact := createFactAPI(t, env, alice, map[string]any{
		"kind":         "experience",
		"organization": "PT Karya Data",
		"title":        "Data Analyst",
		"location":     "Jakarta",
		"start_date":   "2023-01-01",
		"is_current":   true,
		"bullets":      []string{"Built 12 SQL dashboards used by 40 finance analysts."},
		"skills":       []string{"SQL", "Python"},
	})
	approved := env.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve", nil)
	requireStatus(t, approved, http.StatusOK)
	return alice, decodeBody[Fact](t, approved)
}

func planResumeBody(extra map[string]any) map[string]any {
	body := map[string]any{
		"job_key":      4242,
		"job_snapshot": map[string]any{"title": "Senior Data Analyst", "company": "PT Karya Data"},
		"target_title": "Senior Data Analyst",
	}
	for key, value := range extra {
		body[key] = value
	}
	return body
}

func TestTailoredResumeLifecycleApproveExportShareAndRevoke(t *testing.T) {
	ai := &fakeTailorAI{verifyMarker: "99%"}
	env := newTestEnv(t, func(o *testOptions) { o.tailorAI = ai })
	alice, fact := seedTailorUser(t, env)
	secretJD := "Confidential JD marker: only for user review"
	rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan",
		planResumeBody(map[string]any{"custom_jd": secretJD}))
	requireStatus(t, rec, http.StatusCreated)
	resume := decodeBody[TailoredResume](t, rec)
	if resume.Status != "draft" || resume.Version != 1 || resume.JobKey == nil || *resume.JobKey != 4242 {
		t.Fatalf("unexpected plan resume: %+v", resume)
	}
	if resume.PlanApprovedAt != nil || resume.ShareActive {
		t.Fatalf("new plan must be private/unapproved: %+v", resume)
	}
	if rec.Header().Get("X-Tailor-Daily-Remaining") != "4" {
		t.Fatalf("remaining header = %q", rec.Header().Get("X-Tailor-Daily-Remaining"))
	}

	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes", nil)
	requireStatus(t, rec, http.StatusOK)
	list := decodeBody[ListResponse[TailoredResume]](t, rec)
	if list.Total != 1 || len(list.Items) != 1 || list.Items[0].ID != resume.ID {
		t.Fatalf("unexpected list: %+v", list)
	}

	// Export before approval is rejected.
	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+resume.ID+"/export", nil)
	if msg := requireError(t, rec, http.StatusConflict); msg != "resume must be approved before export" {
		t.Fatalf("export error = %q", msg)
	}
	// Sharing a draft is rejected.
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/share", nil)
	requireError(t, rec, http.StatusConflict)

	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/plan/approve", map[string]any{
		"version":           1,
		"selected_fact_ids": []string{fact.ID},
		"notes":             "Emphasize SQL impact",
	})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if resume.PlanApprovedAt == nil || resume.Version != 2 || resume.Status != "draft" {
		t.Fatalf("plan approve did not draft: %+v", resume)
	}
	if !bytes.Contains(resume.Content, []byte(fact.ID)) ||
		!bytes.Contains(resume.FactCheck, []byte(`"passed"`)) {
		t.Fatalf("draft missing fact id or check: %s / %s", resume.Content, resume.FactCheck)
	}
	if !bytes.Contains(ai.lastDraftPay, []byte("Emphasize SQL impact")) {
		t.Fatal("approved plan notes not sent to draft workflow")
	}
	if bytes.Contains(resume.Plan, []byte(secretJD)) {
		t.Fatal("raw JD must not be embedded in stored plan")
	}

	// PATCH triggers re-verification; injected unsupported claim is blocked.
	var content map[string]any
	if err := json.Unmarshal(resume.Content, &content); err != nil {
		t.Fatalf("decode content: %v", err)
	}
	content["skills"] = []string{"SQL", "99% Magic"}
	rec = env.do(&alice, http.MethodPatch, "/v1/me/tailored-resumes/"+resume.ID, map[string]any{
		"version": resume.Version,
		"content": content,
	})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if !bytes.Contains(resume.FactCheck, []byte(`"blocked"`)) || resume.Version != 3 {
		t.Fatalf("patch verifier result missing: %+v payload=%s", resume, ai.lastVerifyPay)
	}
	if ai.verifyCalls != 1 {
		t.Fatalf("verify calls = %d", ai.verifyCalls)
	}
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/approve", map[string]any{
		"version": resume.Version,
	})
	if msg := requireError(t, rec, http.StatusUnprocessableEntity); msg != "fact check blocked" {
		t.Fatalf("blocked approve error = %q", msg)
	}

	content["skills"] = []string{"SQL", "Python"}
	rec = env.do(&alice, http.MethodPatch, "/v1/me/tailored-resumes/"+resume.ID, map[string]any{
		"version": resume.Version,
		"content": content,
	})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if !bytes.Contains(resume.FactCheck, []byte(`"passed"`)) || resume.Version != 4 {
		t.Fatalf("clean patch failed: %+v", resume)
	}
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/approve", map[string]any{
		"version": resume.Version,
	})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if resume.Status != "approved" || resume.ApprovedAt == nil || resume.Version != 5 {
		t.Fatalf("approve failed: %+v", resume)
	}

	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+resume.ID+"/export", nil)
	requireStatus(t, rec, http.StatusOK)
	if !strings.HasPrefix(rec.Header().Get("Content-Type"), "application/pdf") ||
		!bytes.HasPrefix(rec.Body.Bytes(), []byte("%PDF")) ||
		!strings.Contains(rec.Header().Get("Content-Disposition"), "resume-") {
		t.Fatalf("unexpected PDF export: headers=%v body=%q", rec.Header(), rec.Body.String())
	}
	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+resume.ID, nil)
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if resume.Status != "exported" || resume.ExportedAt == nil {
		t.Fatalf("export status not persisted: %+v", resume)
	}

	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/share", nil)
	requireStatus(t, rec, http.StatusOK)
	var share struct {
		Token    string `json:"token"`
		ShareURL string `json:"share_url"`
		Active   bool   `json:"active"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &share); err != nil {
		t.Fatalf("decode share: %v", err)
	}
	if len(share.Token) != 43 || share.ShareURL != "/v1/shared/resumes/"+share.Token || !share.Active {
		t.Fatalf("unexpected share response: %+v", share)
	}
	sum := sha256.Sum256([]byte(share.Token))
	wantHash := hex.EncodeToString(sum[:])
	var storedHash string
	if err := env.db.QueryRow(`SELECT share_token_hash FROM app.tailored_resume WHERE id = $1::uuid`, resume.ID).Scan(&storedHash); err != nil {
		t.Fatalf("read share hash: %v", err)
	}
	if storedHash != wantHash || storedHash == share.Token {
		t.Fatalf("share token not hashed correctly: %q", storedHash)
	}

	rec = env.request(nil, http.MethodGet, share.ShareURL, nil, false)
	requireStatus(t, rec, http.StatusOK)
	if !strings.HasPrefix(rec.Header().Get("Content-Type"), "text/html") ||
		!strings.Contains(rec.Body.String(), "Shared Resume") {
		t.Fatalf("unexpected shared HTML: %v %q", rec.Header(), rec.Body.String())
	}
	if ai.htmlCalls != 1 {
		t.Fatalf("html calls = %d", ai.htmlCalls)
	}

	rec = env.do(&alice, http.MethodDelete, "/v1/me/tailored-resumes/"+resume.ID+"/share", nil)
	requireStatus(t, rec, http.StatusNoContent)
	rec = env.request(nil, http.MethodGet, share.ShareURL, nil, false)
	requireError(t, rec, http.StatusNotFound)

	env.assertLogsSafe(t, secretJD, "Built 12 SQL dashboards used by 40 finance analysts")
}

func TestTailoredResumeWarningsRequireAcknowledgment(t *testing.T) {
	ai := &fakeTailorAI{draftStatus: "warning"}
	env := newTestEnv(t, func(o *testOptions) { o.tailorAI = ai })
	alice, _ := seedTailorUser(t, env)
	rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	requireStatus(t, rec, http.StatusCreated)
	resume := decodeBody[TailoredResume](t, rec)
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/plan/approve", map[string]any{"version": 1})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if !bytes.Contains(resume.FactCheck, []byte(`"warning"`)) {
		t.Fatalf("expected warning fact check: %s", resume.FactCheck)
	}
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/approve", map[string]any{"version": resume.Version})
	if msg := requireError(t, rec, http.StatusBadRequest); msg != "warnings must be acknowledged" {
		t.Fatalf("warning approve error = %q", msg)
	}
	rec = env.do(&alice, http.MethodPost,
		"/v1/me/tailored-resumes/"+resume.ID+"/approve?acknowledge_warnings=true&version="+strconv.Itoa(resume.Version), nil)
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if resume.Status != "approved" {
		t.Fatalf("warning ack did not approve: %+v", resume)
	}
	// Editing an approved resume resets approval so export requires re-approval.
	rec = env.do(&alice, http.MethodPatch, "/v1/me/tailored-resumes/"+resume.ID, map[string]any{
		"version": resume.Version,
		"content": json.RawMessage(resume.Content),
	})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	if resume.Status != "draft" || resume.ApprovedAt != nil {
		t.Fatalf("edit after approval must reset to draft: %+v", resume)
	}
}

func TestTailoredResumeBlockedDraftCannotBeApproved(t *testing.T) {
	ai := &fakeTailorAI{draftStatus: "blocked"}
	env := newTestEnv(t, func(o *testOptions) { o.tailorAI = ai })
	alice, _ := seedTailorUser(t, env)
	rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	requireStatus(t, rec, http.StatusCreated)
	resume := decodeBody[TailoredResume](t, rec)
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/plan/approve", map[string]any{"version": 1})
	requireStatus(t, rec, http.StatusOK)
	resume = decodeBody[TailoredResume](t, rec)
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/"+resume.ID+"/approve", map[string]any{"version": resume.Version})
	if msg := requireError(t, rec, http.StatusUnprocessableEntity); msg != "fact check blocked" {
		t.Fatalf("blocked error = %q", msg)
	}
	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+resume.ID+"/export", nil)
	requireError(t, rec, http.StatusConflict)
}

func TestTailoredResumeDailyQuotaAndDiscard(t *testing.T) {
	ai := &fakeTailorAI{}
	env := newTestEnv(t, func(o *testOptions) { o.tailorAI = ai })
	alice, _ := seedTailorUser(t, env)
	var firstID string
	for i := range 5 {
		rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
		requireStatus(t, rec, http.StatusCreated)
		resume := decodeBody[TailoredResume](t, rec)
		if i == 0 {
			firstID = resume.ID
		}
		if rec.Header().Get("X-Tailor-Daily-Remaining") != strconv.Itoa(4-i) {
			t.Fatalf("remaining header = %q at %d", rec.Header().Get("X-Tailor-Daily-Remaining"), i)
		}
	}
	rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	if msg := requireError(t, rec, http.StatusTooManyRequests); msg != "daily tailor quota exceeded" {
		t.Fatalf("quota error = %q", msg)
	}
	if rec.Header().Get("Retry-After") == "" {
		t.Fatal("quota response missing Retry-After")
	}

	rec = env.do(&alice, http.MethodDelete, "/v1/me/tailored-resumes/"+firstID, nil)
	requireStatus(t, rec, http.StatusNoContent)
	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+firstID, nil)
	requireError(t, rec, http.StatusNotFound)
	rec = env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes", nil)
	requireStatus(t, rec, http.StatusOK)
	list := decodeBody[ListResponse[TailoredResume]](t, rec)
	if list.Total != 4 {
		t.Fatalf("discarded resume still listed: %+v", list)
	}
	// Discard still consumes daily quota for the rolling window.
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	requireError(t, rec, http.StatusTooManyRequests)
}

func TestTailoredResumeConcurrencyLockAndGlobalCap(t *testing.T) {
	block := make(chan struct{})
	started := make(chan struct{})
	ai := &fakeTailorAI{blockPlan: block, planStarted: started}
	env := newTestEnv(t, func(o *testOptions) { o.tailorAI = ai })
	alice, _ := seedTailorUser(t, env)
	first := make(chan *httptest.ResponseRecorder, 1)
	go func() {
		first <- env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	}()
	select {
	case <-started:
	case <-time.After(3 * time.Second):
		t.Fatal("first plan call did not start")
	}
	rec := env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	if msg := requireError(t, rec, http.StatusTooManyRequests); msg != "tailoring already in progress" {
		t.Fatalf("concurrency error = %q", msg)
	}
	if rec.Header().Get("Retry-After") != "5" {
		t.Fatalf("concurrency Retry-After = %q", rec.Header().Get("Retry-After"))
	}
	close(block)
	requireStatus(t, <-first, http.StatusCreated)

	cappedAI := &fakeTailorAI{}
	capped := newTestEnv(t, func(o *testOptions) {
		o.tailorAI = cappedAI
		o.tailorCap = func(context.Context) (bool, error) { return false, nil }
	})
	bob, _ := seedTailorUser(t, capped)
	rec = capped.do(&bob, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	if msg := requireError(t, rec, http.StatusTooManyRequests); msg != "global tailoring cap reached" {
		t.Fatalf("global cap error = %q", msg)
	}
	if cappedAI.planCalls != 0 {
		t.Fatal("global cap must short-circuit before the AI call")
	}
}

func TestTailoredResumeUnauthorizedAndAIUnavailable(t *testing.T) {
	env := newTestEnv(t)
	rec := env.request(nil, http.MethodGet, "/v1/me/tailored-resumes", nil, false)
	requireError(t, rec, http.StatusUnauthorized)

	alice, _ := seedTailorUser(t, env)
	rec = env.do(&alice, http.MethodPost, "/v1/me/tailored-resumes/plan", planResumeBody(nil))
	if msg := requireError(t, rec, http.StatusServiceUnavailable); msg != "ai service unavailable" {
		t.Fatalf("unavailable AI error = %q", msg)
	}
}

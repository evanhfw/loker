package core

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"testing"
	"time"
)

type fakeAIProxy struct {
	calls    int
	method   string
	path     string
	body     map[string]any
	status   int
	response json.RawMessage
	err      error
}

func (f *fakeAIProxy) DoJSON(
	_ context.Context,
	method, path string,
	body any,
) (int, json.RawMessage, error) {
	f.calls++
	f.method = method
	f.path = path
	if payload, ok := body.(map[string]any); ok {
		f.body = payload
	}
	if f.err != nil {
		return 0, nil, f.err
	}
	status := f.status
	if status == 0 {
		status = http.StatusOK
	}
	response := f.response
	if len(response) == 0 {
		response = json.RawMessage(`{"status":"idle"}`)
	}
	return status, response, nil
}

func TestBankProfileValidationAndApproveInputUnits(t *testing.T) {
	if msg, err := normalizeChatMessage("  refine this\nplease \t"); err != nil || msg != "refine this\nplease" {
		t.Fatalf("normalizeChatMessage = %q, %v", msg, err)
	}
	for _, raw := range []string{"", "   ", "bad\x00text", strings.Repeat("x", 4001)} {
		if _, err := normalizeChatMessage(raw); err == nil {
			t.Fatalf("expected invalid message for %q", raw[:min(len(raw), 20)])
		}
	}
	if scope, err := normalizeScope(""); err != nil || scope != "profile" {
		t.Fatalf("empty scope = %q, %v", scope, err)
	}
	if scope, err := normalizeScope("22222222-2222-4222-8222-222222222222"); err != nil || scope != "22222222-2222-4222-8222-222222222222" {
		t.Fatalf("uuid scope = %q, %v", scope, err)
	}
	if _, err := normalizeScope("not-a-scope"); err == nil {
		t.Fatal("invalid scope should fail")
	}
	if scope, err := normalizeScopeQuery(""); err != nil || scope != nil {
		t.Fatalf("empty scope query = %v, %v", scope, err)
	}
	if _, err := validateBankProfileApproveVersion(bankProfileProposalApproveInput{}); err != nil {
		t.Fatalf("optional version: %v", err)
	}
	zero := 0
	if _, err := validateBankProfileApproveVersion(bankProfileProposalApproveInput{Version: &zero}); err == nil {
		t.Fatal("version 0 should fail validation")
	}

	proposed := json.RawMessage(`{
		"kind":"experience","organization":"Example Co","title":"Data Analyst",
		"location":"Jakarta","start_date":"2024-01-01","end_date":null,
		"is_current":true,"bullets":["Built SQL dashboards"],"skills":["SQL"]
	}`)
	newTitle := "Senior Data Analyst"
	fact, err := mergeBankProfileProposalInput(proposed, bankProfileProposalApproveInput{
		Title: Optional[string]{Set: true, Value: &newTitle},
	}, nil)
	if err != nil {
		t.Fatalf("merge: %v", err)
	}
	if fact.Title == nil || *fact.Title != "Senior Data Analyst" || fact.Source != "ai" || !fact.IsCurrent {
		t.Fatalf("unexpected merged fact: %+v", fact)
	}
	placeholder := json.RawMessage(`{"kind":"achievement","title":"Award","bullets":["Improved sales by [X]%"]}`)
	if _, err := mergeBankProfileProposalInput(placeholder, bankProfileProposalApproveInput{}, nil); err == nil ||
		!strings.Contains(err.Error(), "placeholder") {
		t.Fatalf("placeholder error = %v", err)
	}
	empty := json.RawMessage(`{"kind":"achievement"}`)
	if _, err := mergeBankProfileProposalInput(empty, bankProfileProposalApproveInput{}, nil); err == nil ||
		!strings.Contains(err.Error(), "no content") {
		t.Fatalf("empty error = %v", err)
	}
	extra := json.RawMessage(`{"kind":"skill","title":"Go","status":"approved"}`)
	if _, err := mergeBankProfileProposalInput(extra, bankProfileProposalApproveInput{}, nil); err == nil {
		t.Fatal("unknown proposed field should fail")
	}
}

func TestBankProfileChatAPIProxyValidationRateLimitHistoryAndErrors(t *testing.T) {
	ai := &fakeAIProxy{
		response: json.RawMessage(`{"thread_id":"11111111-1111-4111-8111-111111111111","scope":"profile","status":"interrupted","interrupted":true,"reply":"","question":"What percentage?","proposals":[]}`),
	}
	limits := DefaultLimits()
	limits.Window = time.Hour
	limits.BankProfileChatLimit = 2
	env := newTestEnv(t, func(o *testOptions) {
		o.ai = ai
		o.limits = limits
	})
	alice := env.createUser("alice@example.test")
	bob := env.createUser("bob@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))

	// Chats require auth and CSRF and never accept client-supplied user_id.
	requireError(t, env.doNoCSRF(nil, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "hello",
	}), http.StatusUnauthorized)
	requireError(t, env.doNoCSRF(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "hello",
	}), http.StatusForbidden)
	forged := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"user_id": bob.ID, "message": "hello",
	})
	requireError(t, forged, http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "   ",
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "hello", "scope": "not-a-scope",
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": strings.Repeat("a", 4001),
	}), http.StatusBadRequest)

	first := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "Please refine my achievement",
		"scope":   cv.ID,
	})
	requireStatus(t, first, http.StatusOK)
	if !strings.Contains(first.Body.String(), `"interrupted":true`) {
		t.Fatalf("proxy body = %s", first.Body.String())
	}
	if ai.calls != 1 || ai.method != http.MethodPost || ai.path != "/api/v1/ai/bank-profile/chat" {
		t.Fatalf("ai call = %d %s %s", ai.calls, ai.method, ai.path)
	}
	if ai.body["user_id"] != alice.ID || ai.body["scope"] != cv.ID ||
		ai.body["message"] != "Please refine my achievement" || ai.body["retry"] != false {
		t.Fatalf("unexpected ai body: %v", ai.body)
	}
	if _, present := ai.body["user_id"]; !present {
		t.Fatal("user_id must be forwarded")
	}

	second := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "Another", "scope": "profile", "retry": true,
	})
	requireStatus(t, second, http.StatusOK)
	if ai.body["scope"] != "profile" || ai.body["retry"] != true {
		t.Fatalf("unexpected second ai body: %v", ai.body)
	}
	third := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "Too many",
	})
	requireError(t, third, http.StatusTooManyRequests)
	if third.Header().Get("Retry-After") == "" {
		t.Fatal("rate limit missing Retry-After")
	}
	if ai.calls != 2 {
		t.Fatalf("rate-limited request should not call AI: calls=%d", ai.calls)
	}

	// History forwards the authenticated user id and normalized scope.
	history := env.do(&alice, http.MethodGet, "/v1/me/bank-profile/chat?scope="+cv.ID, nil)
	requireStatus(t, history, http.StatusOK)
	wantPath := "/api/v1/ai/bank-profile/history?user_id=" + alice.ID + "&scope=" + cv.ID
	if ai.method != http.MethodGet || ai.path != wantPath {
		t.Fatalf("history ai call = %s %s", ai.method, ai.path)
	}
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/chat?scope=nope", nil), http.StatusBadRequest)

	cancel := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat/cancel", map[string]any{
		"scope": cv.ID,
	})
	requireStatus(t, cancel, http.StatusOK)
	if ai.method != http.MethodPost || ai.path != "/api/v1/ai/bank-profile/cancel" ||
		ai.body["user_id"] != alice.ID || ai.body["scope"] != cv.ID {
		t.Fatalf("cancel ai call = %s %s %v", ai.method, ai.path, ai.body)
	}

	ai.err = errors.New("upstream down")
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/chat?scope=profile", nil), http.StatusServiceUnavailable)
	ai.err = context.DeadlineExceeded
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/chat?scope=profile", nil), http.StatusGatewayTimeout)
	ai.err = nil
	ai.status = http.StatusServiceUnavailable
	ai.response = json.RawMessage(`{"error":"ai_not_configured","message":"AI assistant is not configured."}`)
	failed := env.do(&alice, http.MethodGet, "/v1/me/bank-profile/chat?scope=profile", nil)
	requireStatus(t, failed, http.StatusServiceUnavailable)
	if !strings.Contains(failed.Body.String(), "ai_not_configured") {
		t.Fatalf("upstream error body = %s", failed.Body.String())
	}

	env.assertLogsSafe(t, alice.Email, "Please refine my achievement")
}

func TestBankProfileChatUnavailableWithoutAIClient(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	rec := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/chat", map[string]any{
		"message": "hello",
	})
	if msg := requireError(t, rec, http.StatusServiceUnavailable); msg != "ai service unavailable" {
		t.Fatalf("error = %q", msg)
	}
}

func factFieldsForTest(f Fact) map[string]any {
	fields := map[string]any{
		"kind":         f.Kind,
		"organization": f.Organization,
		"title":        f.Title,
		"location":     f.Location,
		"start_date":   f.StartDate,
		"end_date":     f.EndDate,
		"is_current":   f.IsCurrent,
		"bullets":      f.Bullets,
		"skills":       f.Skills,
	}
	return fields
}

func insertBankProfileProposal(
	t *testing.T,
	env *testEnv,
	userID, scope, operation string,
	targetFactID *string,
	targetVersion *int,
	kind string,
	before any,
	proposed any,
	evidence any,
) string {
	t.Helper()
	var beforeArg any
	if before != nil {
		raw, err := json.Marshal(before)
		if err != nil {
			t.Fatalf("marshal before: %v", err)
		}
		beforeArg = string(raw)
	}
	proposedRaw, err := json.Marshal(proposed)
	if err != nil {
		t.Fatalf("marshal proposed: %v", err)
	}
	evidenceRaw, err := json.Marshal(evidence)
	if err != nil {
		t.Fatalf("marshal evidence: %v", err)
	}
	var targetArg any
	if targetFactID != nil {
		targetArg = *targetFactID
	}
	var versionArg any
	if targetVersion != nil {
		versionArg = *targetVersion
	}
	var id string
	if err := env.db.QueryRow(`
		INSERT INTO app.bank_profile_proposal (
			id, user_id, scope_key, operation, target_fact_id,
			target_fact_version, kind, before, proposed, evidence, rationale
		) VALUES (
			gen_random_uuid(), $1::uuid, $2, $3, $4::uuid,
			$5, $6, NULLIF($7, '')::jsonb, $8::jsonb, $9::jsonb, 'grounded test'
		) RETURNING id::text`,
		userID, scope, operation, targetArg, versionArg, kind,
		beforeArg, string(proposedRaw), string(evidenceRaw),
	).Scan(&id); err != nil {
		t.Fatalf("insert bank profile proposal: %v", err)
	}
	return id
}

func seedApprovedFact(t *testing.T, env *testEnv, user testUser, body map[string]any) Fact {
	t.Helper()
	fact := createFactAPI(t, env, user, body)
	rec := env.do(&user, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve?version="+strconv.Itoa(fact.Version), nil)
	requireStatus(t, rec, http.StatusOK)
	return decodeBody[Fact](t, rec)
}

func TestBankProfileProposalReviewApproveEditRejectAndVersioning(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	bob := env.createUser("bob@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))

	seed := seedApprovedFact(t, env, alice, map[string]any{
		"kind": "experience", "organization": "Example Co", "title": "Data Analyst",
		"location": "Jakarta", "start_date": "2024-01-01", "is_current": true,
		"bullets": []string{"Built SQL dashboards"}, "skills": []string{"SQL"},
	})
	if seed.Version != 2 || !seed.Verified || seed.Source != "manual" {
		t.Fatalf("unexpected seed fact: %+v", seed)
	}
	before := factFieldsForTest(seed)
	evidence := []map[string]any{
		{"source": "user_message", "quote": "Senior Data Analyst", "fact_id": nil},
		{"source": "approved_fact", "quote": "Data Analyst", "fact_id": seed.ID},
	}
	editID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "edit",
		&seed.ID, &seed.Version, seed.Kind, before,
		map[string]any{
			"kind": "experience", "organization": "Example Co",
			"title": "Senior Data Analyst", "location": "Jakarta",
			"start_date": "2024-01-01", "end_date": nil, "is_current": true,
			"bullets": []string{"Built SQL dashboards"}, "skills": []string{"SQL"},
		},
		evidence,
	)
	newID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "new", nil, nil, "skill", nil,
		map[string]any{"kind": "skill", "title": "Kubernetes", "skills": []string{"Kubernetes"}},
		[]map[string]any{{"source": "user_message", "quote": "Kubernetes", "fact_id": nil}},
	)
	cvScopeID := insertBankProfileProposal(
		t, env, alice.ID, cv.ID, "new", nil, nil, "skill", nil,
		map[string]any{"kind": "skill", "title": "Go", "skills": []string{"Go"}},
		[]map[string]any{{"source": "user_message", "quote": "Go", "fact_id": nil}},
	)
	rejectID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "new", nil, nil, "skill", nil,
		map[string]any{"kind": "skill", "title": "Rust", "skills": []string{"Rust"}},
		[]map[string]any{{"source": "user_message", "quote": "Rust", "fact_id": nil}},
	)

	// Listing/filtering is scoped to the authenticated user and status.
	list := env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?status=pending&scope=profile", nil)
	requireStatus(t, list, http.StatusOK)
	page := decodeBody[ListResponse[BankProfileProposal]](t, list)
	if page.Total != 3 {
		t.Fatalf("profile pending total = %d items=%+v", page.Total, page.Items)
	}
	cvList := env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?status=pending&scope="+cv.ID, nil)
	requireStatus(t, cvList, http.StatusOK)
	if cvPage := decodeBody[ListResponse[BankProfileProposal]](t, cvList); cvPage.Total != 1 || cvPage.Items[0].ID != cvScopeID {
		t.Fatalf("cv scope list = %+v", cvPage)
	}
	bobList := env.do(&bob, http.MethodGet, "/v1/me/bank-profile/proposals", nil)
	requireStatus(t, bobList, http.StatusOK)
	if bobPage := decodeBody[ListResponse[BankProfileProposal]](t, bobList); bobPage.Total != 0 {
		t.Fatalf("bob saw proposals: %+v", bobPage)
	}
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?status=nope", nil), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?scope=nope", nil), http.StatusBadRequest)
	requireError(t, env.doNoCSRF(nil, http.MethodGet, "/v1/me/bank-profile/proposals", nil), http.StatusUnauthorized)

	// Pending proposals have not modified the fact bank.
	var factCount int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.fact_bank_item WHERE user_id = $1::uuid`, alice.ID).Scan(&factCount); err != nil || factCount != 1 {
		t.Fatalf("fact count before approval=%d err=%v", factCount, err)
	}

	// New fact approval writes source=ai and is idempotent.
	approvedNew := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+newID+"/approve", nil)
	requireStatus(t, approvedNew, http.StatusOK)
	newResult := decodeBody[BankProfileProposalReviewResult](t, approvedNew)
	if newResult.Fact == nil || !newResult.Fact.Verified || newResult.Fact.Source != "ai" ||
		newResult.Fact.Kind != "skill" || newResult.Fact.Title == nil ||
		*newResult.Fact.Title != "Kubernetes" || newResult.Proposal.Status != "approved" ||
		newResult.Proposal.FactBankItemID == nil || *newResult.Proposal.FactBankItemID != newResult.Fact.ID ||
		newResult.Proposal.ReviewedAt == nil {
		t.Fatalf("unexpected new approval: %+v", newResult)
	}
	var meta map[string]any
	if err := json.Unmarshal(newResult.Fact.Metadata, &meta); err != nil || meta["bank_profile_proposal_id"] != newID {
		t.Fatalf("metadata = %s err=%v", newResult.Fact.Metadata, err)
	}
	repeatNew := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+newID+"/approve", map[string]any{})
	requireStatus(t, repeatNew, http.StatusOK)
	repeatResult := decodeBody[BankProfileProposalReviewResult](t, repeatNew)
	if repeatResult.Fact == nil || repeatResult.Fact.ID != newResult.Fact.ID {
		t.Fatalf("idempotent approve failed: %+v", repeatResult)
	}
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+newID+"/reject", nil), http.StatusConflict)
	requireError(t, env.do(&bob, http.MethodPost, "/v1/me/bank-profile/proposals/"+newID+"/approve", map[string]any{}), http.StatusNotFound)

	// Approval with reviewer edits.
	approvedCV := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+cvScopeID+"/approve", map[string]any{
		"title": "Go Engineer", "skills": []string{"Go", "gRPC"},
	})
	requireStatus(t, approvedCV, http.StatusOK)
	cvResult := decodeBody[BankProfileProposalReviewResult](t, approvedCV)
	if cvResult.Fact == nil || cvResult.Fact.SourceCVID == nil || *cvResult.Fact.SourceCVID != cv.ID ||
		cvResult.Fact.Title == nil || *cvResult.Fact.Title != "Go Engineer" || len(cvResult.Fact.Skills) != 2 {
		t.Fatalf("unexpected CV-scoped approval: %+v", cvResult)
	}

	// Edit approval updates the existing fact, bumps version, preserves source.
	approvedEdit := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+editID+"/approve", map[string]any{
		"version": seed.Version,
	})
	requireStatus(t, approvedEdit, http.StatusOK)
	editResult := decodeBody[BankProfileProposalReviewResult](t, approvedEdit)
	if editResult.Fact == nil || editResult.Fact.ID != seed.ID ||
		editResult.Fact.Title == nil || *editResult.Fact.Title != "Senior Data Analyst" ||
		editResult.Fact.Version != seed.Version+1 || !editResult.Fact.Verified ||
		editResult.Fact.Source != "manual" ||
		editResult.Proposal.Status != "approved" {
		t.Fatalf("unexpected edit approval: %+v", editResult)
	}
	if err := json.Unmarshal(editResult.Fact.Metadata, &meta); err != nil || meta["bank_profile_proposal_id"] != editID {
		t.Fatalf("edit metadata = %s err=%v", editResult.Fact.Metadata, err)
	}

	// Stale base-version proposal conflicts without writing.
	staleID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "edit",
		&seed.ID, &seed.Version, seed.Kind, before,
		map[string]any{
			"kind": "experience", "organization": "Example Co",
			"title": "Staff Data Analyst", "location": "Jakarta",
			"start_date": "2024-01-01", "end_date": nil, "is_current": true,
			"bullets": []string{"Built SQL dashboards"}, "skills": []string{"SQL"},
		},
		evidence,
	)
	stale := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+staleID+"/approve", map[string]any{})
	requireError(t, stale, http.StatusConflict)
	var currentTitle string
	if err := env.db.QueryRow(`SELECT title FROM app.fact_bank_item WHERE id = $1::uuid`, seed.ID).Scan(&currentTitle); err != nil || currentTitle != "Senior Data Analyst" {
		t.Fatalf("stale approval mutated fact: %q err=%v", currentTitle, err)
	}

	// Reviewer edits cannot bypass placeholder/content/schema validation.
	placeholderID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "new", nil, nil, "achievement", nil,
		map[string]any{"kind": "achievement", "title": "Award", "bullets": []string{"Improved sales by [X]%"}},
		[]map[string]any{{"source": "user_message", "quote": "[X]%", "fact_id": nil}},
	)
	blocked := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+placeholderID+"/approve", map[string]any{})
	if msg := requireError(t, blocked, http.StatusBadRequest); !strings.Contains(msg, "placeholder") {
		t.Fatalf("placeholder error = %q", msg)
	}
	emptyID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "new", nil, nil, "achievement", nil,
		map[string]any{"kind": "achievement"},
		[]map[string]any{{"source": "user_message", "quote": "award", "fact_id": nil}},
	)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+emptyID+"/approve", map[string]any{}), http.StatusBadRequest)
	invalidSchemaProposal := map[string]any{
		"kind": "skill", "title": "Cloud", "skills": []string{"Cloud"}, "status": "approved",
	}
	invalidSchemaID := insertBankProfileProposal(
		t, env, alice.ID, "profile", "new", nil, nil, "skill", nil,
		invalidSchemaProposal,
		[]map[string]any{{"source": "user_message", "quote": "Cloud", "fact_id": nil}},
	)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+invalidSchemaID+"/approve", map[string]any{}), http.StatusBadRequest)
	badScopeID := insertBankProfileProposal(
		t, env, alice.ID, "44444444-4444-4444-8444-444444444444", "new", nil, nil, "skill", nil,
		map[string]any{"kind": "skill", "title": "AWS", "skills": []string{"AWS"}},
		[]map[string]any{{"source": "user_message", "quote": "AWS", "fact_id": nil}},
	)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+badScopeID+"/approve", map[string]any{}), http.StatusBadRequest)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+badScopeID+"/reject", nil), http.StatusOK)
	// Rejection discards without touching facts and is idempotent.
	rejected := env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+rejectID+"/reject", nil)
	requireStatus(t, rejected, http.StatusOK)
	rejectedProposal := decodeBody[BankProfileProposal](t, rejected)
	if rejectedProposal.Status != "rejected" || rejectedProposal.ReviewedAt == nil {
		t.Fatalf("rejected proposal = %+v", rejectedProposal)
	}
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+rejectID+"/reject", nil), http.StatusOK)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+rejectID+"/approve", map[string]any{}), http.StatusConflict)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/not-a-uuid/approve", nil), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/bank-profile/proposals/"+emptyID+"/approve", map[string]any{"version": 0}), http.StatusBadRequest)

	var finalCount int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.fact_bank_item WHERE user_id = $1::uuid`, alice.ID).Scan(&finalCount); err != nil || finalCount != 3 {
		t.Fatalf("final fact count=%d err=%v", finalCount, err)
	}
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?status=approved", nil), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/bank-profile/proposals?status=rejected", nil), http.StatusOK)
	env.assertLogsSafe(t, alice.Email, "Senior Data Analyst", "Kubernetes")
}

package core

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"sync"
	"testing"

	"github.com/evanhfw/loker/go/internal/aiclient"
)

type fakeCoverLetterAI struct {
	mu               sync.Mutex
	generateRequests []aiclient.CoverLetterGenerateRequest
	verifyRequests   []aiclient.CoverLetterVerifyRequest
	pdfRequests      []aiclient.CoverLetterPDFRequest
	generateFn       func(aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error)
	verifyFn         func(aiclient.CoverLetterVerifyRequest) (aiclient.CoverLetterVerifyResponse, error)
	pdfFn            func(aiclient.CoverLetterPDFRequest) ([]byte, error)
}

func defaultCoverLetterDraft(req aiclient.CoverLetterGenerateRequest) aiclient.CoverLetterDraft {
	content := "Dear Hiring Manager,\n\nI built SQL dashboards for weekly operations reporting.\n\nSincerely,\nAyu Lestari."
	claims := []aiclient.CoverLetterClaim{}
	if len(req.Facts) > 0 {
		claims = append(claims, aiclient.CoverLetterClaim{
			Text:    "I built SQL dashboards for weekly operations reporting.",
			FactIDs: []string{req.Facts[0].ID},
		})
	}
	tone := req.Tone
	if tone == "" {
		tone = "professional"
	}
	return aiclient.CoverLetterDraft{
		Title:   "Cover letter - " + req.Job.Title,
		Content: content,
		Tone:    tone,
		Claims:  claims,
		FactCheck: aiclient.CoverLetterFactCheck{
			OK:            true,
			CheckedFacts:  len(req.Facts),
			FlaggedClaims: []aiclient.CoverLetterFlaggedClaim{},
			Claims:        claims,
		},
		Model: "template-v1",
	}
}

func (f *fakeCoverLetterAI) GenerateCoverLetter(
	_ context.Context,
	req aiclient.CoverLetterGenerateRequest,
) (aiclient.CoverLetterDraft, error) {
	f.mu.Lock()
	f.generateRequests = append(f.generateRequests, req)
	fn := f.generateFn
	f.mu.Unlock()
	if fn != nil {
		return fn(req)
	}
	return defaultCoverLetterDraft(req), nil
}

func (f *fakeCoverLetterAI) VerifyCoverLetter(
	_ context.Context,
	req aiclient.CoverLetterVerifyRequest,
) (aiclient.CoverLetterVerifyResponse, error) {
	f.mu.Lock()
	f.verifyRequests = append(f.verifyRequests, req)
	fn := f.verifyFn
	f.mu.Unlock()
	if fn != nil {
		return fn(req)
	}
	claims := req.Claims
	if claims == nil {
		claims = []aiclient.CoverLetterClaim{}
	}
	return aiclient.CoverLetterVerifyResponse{
		FactCheck: aiclient.CoverLetterFactCheck{
			OK:            true,
			CheckedFacts:  len(req.Facts),
			FlaggedClaims: []aiclient.CoverLetterFlaggedClaim{},
			Claims:        claims,
		},
		Claims: claims,
	}, nil
}

func (f *fakeCoverLetterAI) RenderCoverLetterPDF(
	_ context.Context,
	req aiclient.CoverLetterPDFRequest,
) ([]byte, error) {
	f.mu.Lock()
	f.pdfRequests = append(f.pdfRequests, req)
	fn := f.pdfFn
	f.mu.Unlock()
	if fn != nil {
		return fn(req)
	}
	return []byte("%PDF-1.4\nfake-pdf\n"), nil
}

func (f *fakeCoverLetterAI) setGenerate(
	fn func(aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error),
) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.generateFn = fn
}

func (f *fakeCoverLetterAI) setVerify(
	fn func(aiclient.CoverLetterVerifyRequest) (aiclient.CoverLetterVerifyResponse, error),
) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.verifyFn = fn
}

func (f *fakeCoverLetterAI) lastGenerate() aiclient.CoverLetterGenerateRequest {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.generateRequests[len(f.generateRequests)-1]
}

func (f *fakeCoverLetterAI) lastVerify() aiclient.CoverLetterVerifyRequest {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.verifyRequests[len(f.verifyRequests)-1]
}

func (f *fakeCoverLetterAI) generateCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.generateRequests)
}

func TestCoverLetterGenerateEditApproveRestoreExportFlow(t *testing.T) {
	ai := &fakeCoverLetterAI{}
	env := newTestEnv(t, func(o *testOptions) { o.coverLetterAI = ai })
	alice := env.createUser("alice-cover@example.test")

	verifiedFact := createFactAPI(t, env, alice, map[string]any{
		"kind":         "experience",
		"organization": "PT Maju Bersama",
		"title":        "Data Analyst",
		"bullets":      []string{"Built SQL dashboards for weekly operations reporting"},
		"skills":       []string{"SQL", "Python"},
	})
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/facts/"+verifiedFact.ID+"/approve", nil), http.StatusOK)
	unverified := createFactAPI(t, env, alice, map[string]any{
		"kind": "skill", "title": "Unapproved Skill", "skills": []string{"Unapproved Skill"},
	})
	resumeID := insertTailoredResume(t, env, alice.ID, "Tailored Resume")
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{
		"version": 1, "full_name": "Ayu Lestari", "headline": "Data Analyst",
	}), http.StatusOK)

	generated := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_key":            7,
		"job_snapshot":       map[string]any{"title": "Data Analyst", "company": "Contoh Nusantara", "location": "Jakarta"},
		"custom_jd":          "raw-secret-jd-marker\nBuild dashboards.",
		"tailored_resume_id": resumeID,
		"notes":              "note-marker",
		"tone":               "friendly",
	})
	requireStatus(t, generated, http.StatusCreated)
	cl := decodeBody[CoverLetter](t, generated)
	if cl.Version != 1 || cl.Status != "draft" || cl.Tone != "friendly" ||
		cl.JobKey == nil || *cl.JobKey != 7 || cl.TailoredResumeID == nil ||
		*cl.TailoredResumeID != resumeID || cl.CustomJD == nil ||
		*cl.CustomJD != "raw-secret-jd-marker\nBuild dashboards." ||
		cl.UserNotes == nil || *cl.UserNotes != "note-marker" ||
		cl.Title == nil || *cl.Title != "Cover letter - Data Analyst" ||
		cl.Content == "" || string(cl.Claims) == "" || string(cl.FactCheck) == "" {
		t.Fatalf("unexpected generated cover letter: %+v", cl)
	}
	genReq := ai.lastGenerate()
	if len(genReq.Facts) != 1 || genReq.Facts[0].ID != verifiedFact.ID ||
		genReq.Facts[0].ID == unverified.ID || !genReq.Facts[0].Verified {
		t.Fatalf("only approved facts may be sent to AI: %+v", genReq.Facts)
	}
	if genReq.UserID != alice.ID || genReq.Job.Title != "Data Analyst" ||
		genReq.Job.Company != "Contoh Nusantara" || genReq.JDText != "raw-secret-jd-marker\nBuild dashboards." ||
		genReq.Notes != "note-marker" || genReq.Tone != "friendly" ||
		genReq.Profile.FullName == nil || *genReq.Profile.FullName != "Ayu Lestari" {
		t.Fatalf("unexpected AI generate request: %+v", genReq)
	}
	var versionCount int
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.cover_letter_version
		WHERE cover_letter_id = $1::uuid AND user_id = $2::uuid AND version = 1
		  AND content = $3`, cl.ID, alice.ID, cl.Content).Scan(&versionCount); err != nil {
		t.Fatalf("query cover letter version: %v", err)
	}
	if versionCount != 1 {
		t.Fatalf("version snapshot count = %d, want 1", versionCount)
	}

	list := env.do(&alice, http.MethodGet, "/v1/me/cover-letters?job_key=7", nil)
	requireStatus(t, list, http.StatusOK)
	listed := decodeBody[ListResponse[CoverLetter]](t, list)
	if listed.Total != 1 || len(listed.Items) != 1 || listed.Items[0].ID != cl.ID {
		t.Fatalf("unexpected cover letter list: %+v", listed)
	}
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters/"+cl.ID, nil), http.StatusOK)

	// Editing content re-verifies; flagged edits save with flags and block approval.
	flaggedFactCheck := aiclient.CoverLetterFactCheck{
		OK:           false,
		CheckedFacts: 1,
		FlaggedClaims: []aiclient.CoverLetterFlaggedClaim{{
			Text:    "I led a team of 25 engineers.",
			Reason:  "number_not_in_facts",
			FactIDs: []string{verifiedFact.ID},
		}},
		Claims: []aiclient.CoverLetterClaim{},
	}
	ai.setVerify(func(aiclient.CoverLetterVerifyRequest) (aiclient.CoverLetterVerifyResponse, error) {
		return aiclient.CoverLetterVerifyResponse{FactCheck: flaggedFactCheck}, nil
	})
	patched := env.do(&alice, http.MethodPatch, "/v1/me/cover-letters/"+cl.ID, map[string]any{
		"version": 1,
		"title":   "Edited title",
		"content": "I led a team of 25 engineers.",
	})
	requireStatus(t, patched, http.StatusOK)
	cl = decodeBody[CoverLetter](t, patched)
	if cl.Version != 2 || cl.Status != "draft" || cl.Title == nil || *cl.Title != "Edited title" ||
		!strings.Contains(string(cl.FactCheck), "number_not_in_facts") {
		t.Fatalf("unexpected flagged patch: %+v", cl)
	}
	approveBlocked := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/approve", map[string]any{"version": 2})
	requireStatus(t, approveBlocked, http.StatusUnprocessableEntity)
	blockedBody := decodeBody[map[string]json.RawMessage](t, approveBlocked)
	if !strings.Contains(string(blockedBody["error"]), "unsupported claims flagged") ||
		!strings.Contains(string(blockedBody["fact_check"]), "number_not_in_facts") {
		t.Fatalf("flagged approve missing error/fact_check: %s", approveBlocked.Body.String())
	}

	// Corrected edit passes verification, then approval/export work.
	ai.setVerify(nil)
	verifyReq := aiclient.CoverLetterVerifyRequest{}
	ai.setVerify(func(req aiclient.CoverLetterVerifyRequest) (aiclient.CoverLetterVerifyResponse, error) {
		verifyReq = req
		claims := []aiclient.CoverLetterClaim{{
			Text:    "I built SQL dashboards for weekly operations reporting.",
			FactIDs: []string{verifiedFact.ID},
		}}
		return aiclient.CoverLetterVerifyResponse{
			FactCheck: aiclient.CoverLetterFactCheck{
				OK:            true,
				CheckedFacts:  len(req.Facts),
				FlaggedClaims: []aiclient.CoverLetterFlaggedClaim{},
				Claims:        claims,
			},
			Claims: claims,
		}, nil
	})
	patched = env.do(&alice, http.MethodPatch, "/v1/me/cover-letters/"+cl.ID, map[string]any{
		"content": "I built SQL dashboards for weekly operations reporting.",
	})
	requireStatus(t, patched, http.StatusOK)
	cl = decodeBody[CoverLetter](t, patched)
	if cl.Version != 3 || !strings.Contains(string(cl.FactCheck), `"ok":true`) {
		t.Fatalf("unexpected corrected patch: %+v", cl)
	}
	if verifyReq.Job.Title != "Data Analyst" || len(verifyReq.Facts) != 1 ||
		verifyReq.Facts[0].ID != verifiedFact.ID || verifyReq.Content == "" ||
		len(verifyReq.Claims) != 0 {
		t.Fatalf("unexpected verify request after edit: %+v", verifyReq)
	}
	if len(ai.verifyRequests) < 3 {
		t.Fatalf("verify request count = %d", len(ai.verifyRequests))
	}

	approved := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/approve", map[string]any{"version": 3})
	requireStatus(t, approved, http.StatusOK)
	cl = decodeBody[CoverLetter](t, approved)
	if cl.Status != "approved" || cl.ApprovedAt == nil || cl.Version != 3 {
		t.Fatalf("unexpected approved cover letter: %+v", cl)
	}
	staleApprove := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/approve", map[string]any{"version": 2})
	requireError(t, staleApprove, http.StatusConflict)

	exported := env.do(&alice, http.MethodGet, "/v1/me/cover-letters/"+cl.ID+"/export", nil)
	requireStatus(t, exported, http.StatusOK)
	if !strings.HasPrefix(exported.Header().Get("Content-Type"), "application/pdf") ||
		!strings.HasPrefix(exported.Body.String(), "%PDF-") ||
		!strings.Contains(exported.Header().Get("Content-Disposition"), cl.ID) {
		t.Fatalf("unexpected export headers/body: %v %q", exported.Header(), exported.Body.String())
	}
	if len(ai.pdfRequests) != 1 || ai.pdfRequests[0].Title != "Edited title" ||
		ai.pdfRequests[0].Content != cl.Content {
		t.Fatalf("unexpected pdf request: %+v", ai.pdfRequests)
	}
	reloaded := decodeBody[CoverLetter](t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters/"+cl.ID, nil))
	if reloaded.Status != "exported" || reloaded.ApprovedAt == nil || reloaded.Content != cl.Content {
		t.Fatalf("unexpected exported reload: %+v", reloaded)
	}

	// Regenerate with instructions creates a new draft revision.
	ai.setGenerate(func(req aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error) {
		content := "Dear Hiring Manager,\n\nShort version with SQL dashboards.\n\nSincerely,\nAyu Lestari."
		claims := []aiclient.CoverLetterClaim{}
		if len(req.Facts) > 0 {
			claims = append(claims, aiclient.CoverLetterClaim{
				Text:    "Short version with SQL dashboards.",
				FactIDs: []string{req.Facts[0].ID},
			})
		}
		return aiclient.CoverLetterDraft{
			Title:   "Short cover letter",
			Content: content,
			Tone:    req.Tone,
			Claims:  claims,
			FactCheck: aiclient.CoverLetterFactCheck{
				OK:            true,
				CheckedFacts:  len(req.Facts),
				FlaggedClaims: []aiclient.CoverLetterFlaggedClaim{},
				Claims:        claims,
			},
			Model: "llm-test",
		}, nil
	})
	regenerated := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/regenerate", map[string]any{
		"version":      3,
		"instructions": "Make it shorter",
		"tone":         "concise",
	})
	requireStatus(t, regenerated, http.StatusOK)
	cl = decodeBody[CoverLetter](t, regenerated)
	if cl.Version != 4 || cl.Status != "draft" || cl.ApprovedAt != nil ||
		cl.Tone != "concise" || cl.Content != "Dear Hiring Manager,\n\nShort version with SQL dashboards.\n\nSincerely,\nAyu Lestari." ||
		cl.Model == nil || *cl.Model != "llm-test" {
		t.Fatalf("unexpected regenerated cover letter: %+v", cl)
	}
	regenReq := ai.lastGenerate()
	if regenReq.Instructions != "Make it shorter" || regenReq.Tone != "concise" ||
		regenReq.PreviousContent != "I built SQL dashboards for weekly operations reporting." ||
		regenReq.JDText != "raw-secret-jd-marker\nBuild dashboards." {
		t.Fatalf("unexpected regenerate request: %+v", regenReq)
	}
	if ai.generateCount() != 2 {
		t.Fatalf("generate request count = %d", ai.generateCount())
	}
	staleRegen := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/regenerate", map[string]any{
		"version": 3, "instructions": "stale",
	})
	requireError(t, staleRegen, http.StatusConflict)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/regenerate", map[string]any{
		"instructions": "",
	}), http.StatusBadRequest)

	// Restore version 1 as a new draft revision.
	restored := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/restore", map[string]any{"version": 1})
	requireStatus(t, restored, http.StatusOK)
	cl = decodeBody[CoverLetter](t, restored)
	if cl.Version != 5 || cl.Status != "draft" ||
		cl.Content != "Dear Hiring Manager,\n\nI built SQL dashboards for weekly operations reporting.\n\nSincerely,\nAyu Lestari." ||
		cl.Tone != "friendly" || cl.Title == nil || *cl.Title != "Cover letter - Data Analyst" {
		t.Fatalf("unexpected restored cover letter: %+v", cl)
	}
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/"+cl.ID+"/restore", map[string]any{
		"version": 99,
	}), http.StatusNotFound)
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/cover-letters/"+cl.ID, map[string]any{
		"version": 1, "title": "stale",
	}), http.StatusConflict)

	versions := decodeBody[ListResponse[CoverLetterVersion]](t, env.do(
		&alice, http.MethodGet, "/v1/me/cover-letters/"+cl.ID+"/versions", nil,
	))
	if versions.Total != 5 || len(versions.Items) != 5 {
		t.Fatalf("unexpected versions list: %+v", versions)
	}
	if versions.Items[0].Version != 5 || versions.Items[1].Version != 4 ||
		versions.Items[0].Content != cl.Content ||
		versions.Items[1].Content != "Dear Hiring Manager,\n\nShort version with SQL dashboards.\n\nSincerely,\nAyu Lestari." {
		t.Fatalf("unexpected version ordering/content: %+v", versions.Items)
	}

	// Export includes cover letters and versions; account deletion cascades.
	export := env.do(&alice, http.MethodGet, "/v1/me/export", nil)
	requireStatus(t, export, http.StatusOK)
	exportedData := decodeBody[ExportResponse](t, export)
	if len(exportedData.CoverLetters) != 1 || len(exportedData.CoverLetterVersions) != 5 {
		t.Fatalf("export missing cover letters/versions: %+v", exportedData)
	}

	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/cover-letters/"+cl.ID, nil), http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters/"+cl.ID, nil), http.StatusNotFound)
	var remaining int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.cover_letter_version WHERE cover_letter_id = $1::uuid`, cl.ID).Scan(&remaining); err != nil {
		t.Fatalf("count versions after delete: %v", err)
	}
	if remaining != 0 {
		t.Fatalf("versions not cascaded: %d", remaining)
	}
	env.assertLogsSafe(t, alice.Email, "raw-secret-jd-marker", "note-marker", "Edited title",
		"I led a team of 25 engineers", "Short version", "Ayu Lestari")
}

func TestCoverLetterValidationEmptyStatesIsolationAndErrors(t *testing.T) {
	ai := &fakeCoverLetterAI{}
	env := newTestEnv(t, func(o *testOptions) { o.coverLetterAI = ai })
	alice := env.createUser("alice-cover2@example.test")
	bob := env.createUser("bob-cover2@example.test")

	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusBadRequest)

	fact := createFactAPI(t, env, alice, map[string]any{"kind": "skill", "title": "SQL", "skills": []string{"SQL"}})
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve", nil), http.StatusOK)

	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"facts": []any{},
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
		"tone":         "chaotic",
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot":       map[string]any{"title": "Data Analyst"},
		"tailored_resume_id": "00000000-0000-4000-8000-000000000000",
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
		"custom_jd":    strings.Repeat("x", 20001),
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusBadRequest)

	manual := env.do(&alice, http.MethodPost, "/v1/me/cover-letters", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
		"title":        "Manual draft",
		"content":      "Dear Hiring Manager,\n\nI know SQL.\n\nSincerely,\nAlice",
	})
	requireStatus(t, manual, http.StatusCreated)
	letter := decodeBody[CoverLetter](t, manual)
	if letter.Version != 1 || letter.Status != "draft" || letter.GeneratedAt != nil {
		t.Fatalf("unexpected manual cover letter: %+v", letter)
	}

	paths := []struct {
		method string
		path   string
		body   any
	}{
		{http.MethodGet, "/v1/me/cover-letters/" + letter.ID, nil},
		{http.MethodPatch, "/v1/me/cover-letters/" + letter.ID, map[string]any{"title": "Hijack"}},
		{http.MethodDelete, "/v1/me/cover-letters/" + letter.ID, nil},
		{http.MethodGet, "/v1/me/cover-letters/" + letter.ID + "/versions", nil},
		{http.MethodPost, "/v1/me/cover-letters/" + letter.ID + "/restore", map[string]any{"version": 1}},
		{http.MethodPost, "/v1/me/cover-letters/" + letter.ID + "/regenerate", map[string]any{"instructions": "Hijack"}},
		{http.MethodPost, "/v1/me/cover-letters/" + letter.ID + "/approve", nil},
		{http.MethodGet, "/v1/me/cover-letters/" + letter.ID + "/export", nil},
	}
	for _, tc := range paths {
		rec := env.do(&bob, tc.method, tc.path, tc.body)
		requireError(t, rec, http.StatusNotFound)
	}
	requireStatus(t, env.do(&bob, http.MethodGet, "/v1/me/cover-letters", nil), http.StatusOK)
	if bobPage := decodeBody[ListResponse[CoverLetter]](t, env.do(&bob, http.MethodGet, "/v1/me/cover-letters", nil)); bobPage.Total != 0 {
		t.Fatalf("bob saw alice cover letters: %+v", bobPage)
	}
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters?job_key=bad", nil), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters/not-a-uuid", nil), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/cover-letters/"+letter.ID, map[string]any{
		"version": 1, "title": strings.Repeat("t", 161),
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/cover-letters/"+letter.ID, map[string]any{
		"version": 1, "content": strings.Repeat("c", 12001),
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodDelete, "/v1/me/cover-letters/"+letter.ID+"?version=2", nil), http.StatusConflict)

	// AI service error mapping.
	ai.setGenerate(func(aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error) {
		return aiclient.CoverLetterDraft{}, &aiclient.APIError{
			StatusCode: http.StatusUnprocessableEntity,
			Code:       "unsupported_claims",
			FactCheck:  json.RawMessage(`{"ok":false,"flagged_claims":[{"text":"x","reason":"number_not_in_facts","fact_ids":[]}]}`),
		}
	})
	flagged := env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	})
	requireStatus(t, flagged, http.StatusUnprocessableEntity)
	flaggedBody := decodeBody[map[string]json.RawMessage](t, flagged)
	if !strings.Contains(string(flaggedBody["error"]), "unsupported claims flagged") ||
		!strings.Contains(string(flaggedBody["fact_check"]), "number_not_in_facts") {
		t.Fatalf("ai flagged error missing details: %s", flagged.Body.String())
	}
	ai.setGenerate(func(aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error) {
		return aiclient.CoverLetterDraft{}, &aiclient.APIError{StatusCode: 503, Code: "llm_kill_switch"}
	})
	if msg := requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusServiceUnavailable); msg != "AI service disabled" {
		t.Fatalf("kill switch message = %q", msg)
	}
	ai.setGenerate(func(aiclient.CoverLetterGenerateRequest) (aiclient.CoverLetterDraft, error) {
		return aiclient.CoverLetterDraft{}, &aiclient.APIError{StatusCode: 429, Code: "llm_user_quota"}
	})
	if msg := requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusTooManyRequests); msg != "quota exceeded" {
		t.Fatalf("quota message = %q", msg)
	}

	// Rate limit and AI-disabled behavior.
	rateAI := &fakeCoverLetterAI{}
	rateEnv := newTestEnv(t, func(o *testOptions) {
		o.coverLetterAI = rateAI
		o.limits.CoverLetterLimit = 1
	})
	alice = rateEnv.createUser("alice-cover3@example.test")
	fact = createFactAPI(t, rateEnv, alice, map[string]any{"kind": "skill", "title": "SQL", "skills": []string{"SQL"}})
	requireStatus(t, rateEnv.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve", nil), http.StatusOK)
	requireStatus(t, rateEnv.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusCreated)
	limited := rateEnv.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	})
	requireError(t, limited, http.StatusTooManyRequests)
	if limited.Header().Get("Retry-After") == "" {
		t.Fatal("rate-limited cover letter missing Retry-After")
	}

	disabled := newTestEnv(t)
	alice = disabled.createUser("alice-cover4@example.test")
	fact = createFactAPI(t, disabled, alice, map[string]any{"kind": "skill", "title": "SQL", "skills": []string{"SQL"}})
	requireStatus(t, disabled.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve", nil), http.StatusOK)
	if msg := requireError(t, disabled.do(&alice, http.MethodPost, "/v1/me/cover-letters/generate", map[string]any{
		"job_snapshot": map[string]any{"title": "Data Analyst"},
	}), http.StatusServiceUnavailable); msg != "AI service unavailable" {
		t.Fatalf("ai disabled message = %q", msg)
	}
	disabled.assertLogsSafe(t, alice.Email, "Hijack")
}

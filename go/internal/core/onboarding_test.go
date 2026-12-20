package core

import (
	"archive/zip"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/evanhfw/loker/go/internal/storage"
)

type fakeCVStorage struct {
	mu      sync.Mutex
	objects map[string][]byte
	types   map[string]string
	deleted []string
	putErr  error
}

func newFakeCVStorage() *fakeCVStorage {
	return &fakeCVStorage{objects: map[string][]byte{}, types: map[string]string{}}
}

func (f *fakeCVStorage) Put(_ context.Context, _ string, key string, data []byte, contentType string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.putErr != nil {
		return f.putErr
	}
	cp := append([]byte(nil), data...)
	f.objects[key] = cp
	f.types[key] = contentType
	return nil
}

func (f *fakeCVStorage) Delete(_ context.Context, _ string, key string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	delete(f.objects, key)
	f.deleted = append(f.deleted, key)
	return nil
}

func (f *fakeCVStorage) PresignPut(
	context.Context, string, string, string, string, int64, time.Duration,
) (storage.PresignedRequest, error) {
	return storage.PresignedRequest{}, errors.New("not implemented")
}

func (f *fakeCVStorage) PresignGet(
	context.Context, string, string, string, time.Duration,
) (storage.PresignedRequest, error) {
	return storage.PresignedRequest{}, errors.New("not implemented")
}

func multipartCVRequest(t *testing.T, env *testEnv, user testUser, fileName string, data []byte, include string) *httptest.ResponseRecorder {
	t.Helper()
	var body bytes.Buffer
	writer := multipart.NewWriter(&body)
	if fileName != "" {
		part, err := writer.CreateFormFile("file", fileName)
		if err != nil {
			t.Fatalf("create form file: %v", err)
		}
		if _, err := part.Write(data); err != nil {
			t.Fatalf("write form file: %v", err)
		}
	}
	if include != "" {
		if err := writer.WriteField("include_in_ai_memory", include); err != nil {
			t.Fatalf("write field: %v", err)
		}
	}
	if err := writer.Close(); err != nil {
		t.Fatalf("close multipart: %v", err)
	}
	req := httptest.NewRequest(http.MethodPost, "http://api.example.test/v1/me/cvs/upload", &body)
	req.Header.Set("Content-Type", writer.FormDataContentType())
	req.AddCookie(&http.Cookie{Name: "loker_session", Value: user.SessionToken})
	req.AddCookie(&http.Cookie{Name: "loker_csrf", Value: user.CSRFValue})
	req.Header.Set("X-CSRF-Token", user.CSRFValue)
	rec := httptest.NewRecorder()
	env.mux.ServeHTTP(rec, req)
	return rec
}

func minimalDOCX(t *testing.T) []byte {
	t.Helper()
	var buf bytes.Buffer
	zw := zip.NewWriter(&buf)
	file, err := zw.Create("word/document.xml")
	if err != nil {
		t.Fatalf("zip create: %v", err)
	}
	if _, err := file.Write([]byte(`<w:document></w:document>`)); err != nil {
		t.Fatalf("zip write: %v", err)
	}
	if err := zw.Close(); err != nil {
		t.Fatalf("zip close: %v", err)
	}
	return buf.Bytes()
}

func TestCVUploadValidatesStoresAndEnqueues(t *testing.T) {
	storage := newFakeCVStorage()
	env := newTestEnv(t, func(o *testOptions) {
		o.storage = storage
		o.parserVersion = "rules-v9"
	})
	alice := env.createUser("alice@example.test")
	pdf := []byte("%PDF-1.4\n1 0 obj\n<<>>\nendobj\n")

	missing := multipartCVRequest(t, env, alice, "", nil, "")
	if msg := requireError(t, missing, http.StatusBadRequest); msg != "file is required" {
		t.Fatalf("missing file error = %q", msg)
	}
	empty := multipartCVRequest(t, env, alice, "empty.pdf", nil, "")
	if msg := requireError(t, empty, http.StatusBadRequest); msg != "file is empty" {
		t.Fatalf("empty file error = %q", msg)
	}
	unsupported := multipartCVRequest(t, env, alice, "cv.txt", []byte("hello"), "")
	if msg := requireError(t, unsupported, http.StatusBadRequest); !strings.Contains(msg, "PDF and DOCX") {
		t.Fatalf("unsupported file error = %q", msg)
	}
	badMagic := multipartCVRequest(t, env, alice, "fake.pdf", []byte("not a pdf"), "")
	if msg := requireError(t, badMagic, http.StatusBadRequest); !strings.Contains(msg, "content") {
		t.Fatalf("bad magic error = %q", msg)
	}
	tooLarge := multipartCVRequest(t, env, alice, "big.pdf", append([]byte("%PDF-"), bytes.Repeat([]byte("a"), 2*1024*1024)...), "")
	requireStatus(t, tooLarge, http.StatusRequestEntityTooLarge)

	success := multipartCVRequest(t, env, alice, "Ayu_CV.pdf", pdf, "false")
	requireStatus(t, success, http.StatusCreated)
	cv := decodeBody[CV](t, success)
	if cv.Status != "uploaded" || cv.FileName != "Ayu_CV.pdf" || cv.IncludeInAIMemory || cv.SHA256 == nil {
		t.Fatalf("unexpected uploaded cv: %+v", cv)
	}
	if cv.R2ObjectKey == nil || !strings.HasPrefix(*cv.R2ObjectKey, "cvs/"+alice.ID+"/") || !strings.HasSuffix(*cv.R2ObjectKey, ".pdf") {
		t.Fatalf("unexpected object key: %+v", cv.R2ObjectKey)
	}
	if len(storage.objects) != 1 || storage.types[*cv.R2ObjectKey] != "application/pdf" {
		t.Fatalf("storage objects=%d types=%v", len(storage.objects), storage.types)
	}
	if !bytes.Equal(storage.objects[*cv.R2ObjectKey], pdf) {
		t.Fatal("stored bytes differ from upload")
	}
	var kind, status, payloadText string
	if err := env.db.QueryRow(`
		SELECT kind, status, payload::text FROM app.queue_job WHERE user_id = $1::uuid`,
		alice.ID).Scan(&kind, &status, &payloadText); err != nil {
		t.Fatalf("query queue job: %v", err)
	}
	if kind != "cv_parse" || status != "queued" {
		t.Fatalf("queue job kind=%q status=%q", kind, status)
	}
	var payload map[string]any
	if err := json.Unmarshal([]byte(payloadText), &payload); err != nil {
		t.Fatalf("decode payload: %v", err)
	}
	if payload["cv_document_id"] != cv.ID || payload["user_id"] != alice.ID ||
		payload["r2_object_key"] != *cv.R2ObjectKey || payload["parser_version"] != "rules-v9" ||
		payload["sha256"] != *cv.SHA256 {
		t.Fatalf("unexpected queue payload: %v", payload)
	}

	docx := multipartCVRequest(t, env, alice, "Ayu_CV.docx", minimalDOCX(t), "")
	requireStatus(t, docx, http.StatusCreated)
	docxCV := decodeBody[CV](t, docx)
	if docxCV.MimeType == nil || !strings.HasSuffix(*docxCV.MimeType, "wordprocessingml.document") {
		t.Fatalf("unexpected docx mime: %+v", docxCV)
	}

	badInclude := multipartCVRequest(t, env, alice, "Ayu_CV.pdf", pdf, "maybe")
	requireError(t, badInclude, http.StatusBadRequest)
	env.assertLogsSafe(t, alice.Email, "Ayu_CV.pdf", "%PDF-")
}

func TestCVUploadStorageFailuresAndDisabled(t *testing.T) {
	storage := newFakeCVStorage()
	env := newTestEnv(t, func(o *testOptions) { o.storage = storage })
	alice := env.createUser("alice@example.test")
	storage.putErr = errors.New("boom")
	rec := multipartCVRequest(t, env, alice, "cv.pdf", []byte("%PDF-1.4"), "")
	if msg := requireError(t, rec, http.StatusServiceUnavailable); msg != "cv storage unavailable" {
		t.Fatalf("storage failure error = %q", msg)
	}
	var cvCount, jobCount int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.cv_document WHERE user_id = $1::uuid`, alice.ID).Scan(&cvCount); err != nil {
		t.Fatalf("count cv: %v", err)
	}
	if err := env.db.QueryRow(`SELECT count(*) FROM app.queue_job WHERE user_id = $1::uuid`, alice.ID).Scan(&jobCount); err != nil {
		t.Fatalf("count jobs: %v", err)
	}
	if cvCount != 0 || jobCount != 0 {
		t.Fatalf("failed upload left rows: cv=%d jobs=%d", cvCount, jobCount)
	}

	disabled := newTestEnv(t, func(o *testOptions) { o.disableStorage = true })
	alice = disabled.createUser("alice@example.test")
	rec = multipartCVRequest(t, disabled, alice, "cv.pdf", []byte("%PDF-1.4"), "")
	if msg := requireError(t, rec, http.StatusServiceUnavailable); msg != "cv storage unavailable" {
		t.Fatalf("disabled storage error = %q", msg)
	}
}

func insertProposal(t *testing.T, env *testEnv, userID, sourceCV, kind string, fields map[string]any) string {
	t.Helper()
	sha := strings.Repeat("a", 64)
	org, _ := fields["organization"].(string)
	title, _ := fields["title"].(string)
	bullets := []string{}
	if raw, ok := fields["bullets"].([]string); ok {
		bullets = raw
	}
	skills := []string{}
	if raw, ok := fields["skills"].([]string); ok {
		skills = raw
	}
	bulletsJSON, _ := json.Marshal(bullets)
	snippet, _ := fields["snippet"].(string)
	var id string
	if err := env.db.QueryRow(`
		INSERT INTO app.fact_proposal (
			id, user_id, source_cv_id, cv_sha256, parser_version, kind,
			organization, title, bullets, skills, source_snippet, confidence
		) VALUES (
			gen_random_uuid(), $1::uuid, $2::uuid, $3, 'rules-v1', $4,
			NULLIF($5, ''), NULLIF($6, ''), $7::jsonb,
			ARRAY(SELECT jsonb_array_elements_text($8::jsonb)), $9, 0.85
		) RETURNING id::text`,
		userID, sourceCV, sha, kind, org, title, string(bulletsJSON), jsonList(skills), snippet,
	).Scan(&id); err != nil {
		t.Fatalf("insert proposal: %v", err)
	}
	return id
}

func TestFactProposalsReviewApproveRejectAndOnboarding(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	bob := env.createUser("bob@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))

	expID := insertProposal(t, env, alice.ID, cv.ID, "experience", map[string]any{
		"organization": "Example Co", "title": "Data Analyst",
		"bullets": []string{"Built SQL dashboards"}, "skills": []string{"SQL"},
		"snippet": "Data Analyst | Example Co | Built SQL dashboards",
	})
	skillID := insertProposal(t, env, alice.ID, cv.ID, "skill", map[string]any{
		"title": "Go", "skills": []string{"Go"}, "snippet": "Go, Python",
	})
	placeholderID := insertProposal(t, env, alice.ID, cv.ID, "achievement", map[string]any{
		"title": "Sales award", "bullets": []string{"Improved sales by [X]%"}, "snippet": "Improved sales by [X]%",
	})
	emptyID := insertProposal(t, env, alice.ID, cv.ID, "achievement", map[string]any{})
	rejectID := insertProposal(t, env, alice.ID, cv.ID, "summary", map[string]any{
		"bullets": []string{"Engineer summary"}, "snippet": "Engineer summary",
	})

	list := env.do(&alice, http.MethodGet, "/v1/me/fact-proposals", nil)
	requireStatus(t, list, http.StatusOK)
	page := decodeBody[ListResponse[FactProposal]](t, list)
	if page.Total != 5 || len(page.Items) != 5 {
		t.Fatalf("unexpected proposal page: %+v", page)
	}
	if page.Items[0].Confidence <= 0 || page.Items[0].Status != "pending" {
		t.Fatalf("unexpected proposal item: %+v", page.Items[0])
	}
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/fact-proposals?status=nope", nil), http.StatusBadRequest)
	requireError(t, env.doNoCSRF(nil, http.MethodGet, "/v1/me/fact-proposals", nil), http.StatusUnauthorized)

	emptyList := env.do(&bob, http.MethodGet, "/v1/me/fact-proposals", nil)
	requireStatus(t, emptyList, http.StatusOK)
	if bobPage := decodeBody[ListResponse[FactProposal]](t, emptyList); bobPage.Total != 0 {
		t.Fatalf("bob saw proposals: %+v", bobPage)
	}
	requireError(t, env.do(&bob, http.MethodPost, "/v1/me/fact-proposals/"+expID+"/approve", map[string]any{}), http.StatusNotFound)

	approved := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+expID+"/approve", nil)
	requireStatus(t, approved, http.StatusOK)
	result := decodeBody[FactProposalReviewResult](t, approved)
	if result.Fact == nil || !result.Fact.Verified || result.Fact.Source != "cv" ||
		result.Fact.Organization == nil || *result.Fact.Organization != "Example Co" ||
		result.Fact.SourceCVID == nil || *result.Fact.SourceCVID != cv.ID ||
		result.Proposal.Status != "approved" || result.Proposal.FactBankItemID == nil ||
		*result.Proposal.FactBankItemID != result.Fact.ID || result.Proposal.ReviewedAt == nil {
		t.Fatalf("unexpected approval result: %+v", result)
	}
	var meta map[string]any
	if err := json.Unmarshal(result.Fact.Metadata, &meta); err != nil || meta["proposal_id"] != expID {
		t.Fatalf("unexpected fact metadata: %s err=%v", result.Fact.Metadata, err)
	}
	again := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+expID+"/approve", map[string]any{})
	requireStatus(t, again, http.StatusOK)
	againResult := decodeBody[FactProposalReviewResult](t, again)
	if againResult.Fact == nil || againResult.Fact.ID != result.Fact.ID {
		t.Fatalf("approve should be idempotent: %+v", againResult)
	}
	var factCount int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.fact_bank_item WHERE user_id = $1::uuid`, alice.ID).Scan(&factCount); err != nil || factCount != 1 {
		t.Fatalf("fact count=%d err=%v", factCount, err)
	}
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+expID+"/reject", nil), http.StatusConflict)

	edited := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+skillID+"/approve", map[string]any{
		"title":  "Advanced Go",
		"skills": []string{"Go", "gRPC"},
	})
	requireStatus(t, edited, http.StatusOK)
	editedResult := decodeBody[FactProposalReviewResult](t, edited)
	if editedResult.Fact == nil || editedResult.Fact.Title == nil || *editedResult.Fact.Title != "Advanced Go" ||
		len(editedResult.Fact.Skills) != 2 || !editedResult.Fact.Verified {
		t.Fatalf("unexpected edited approval: %+v", editedResult)
	}

	blocked := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+placeholderID+"/approve", map[string]any{})
	if msg := requireError(t, blocked, http.StatusBadRequest); !strings.Contains(msg, "placeholder") {
		t.Fatalf("placeholder error = %q", msg)
	}
	placeholderFixed := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+placeholderID+"/approve", map[string]any{
		"bullets": []string{"Improved sales by 35%"},
	})
	requireStatus(t, placeholderFixed, http.StatusOK)
	fixed := decodeBody[FactProposalReviewResult](t, placeholderFixed)
	if fixed.Fact == nil || len(fixed.Fact.Bullets) != 1 || fixed.Fact.Bullets[0] != "Improved sales by 35%" {
		t.Fatalf("unexpected edited placeholder fact: %+v", fixed)
	}
	emptyApprove := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+emptyID+"/approve", map[string]any{})
	if msg := requireError(t, emptyApprove, http.StatusBadRequest); !strings.Contains(msg, "no content") {
		t.Fatalf("empty fact error = %q", msg)
	}

	rejected := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+rejectID+"/reject", nil)
	requireStatus(t, rejected, http.StatusOK)
	if proposal := decodeBody[FactProposal](t, rejected); proposal.Status != "rejected" || proposal.ReviewedAt == nil {
		t.Fatalf("unexpected rejected proposal: %+v", proposal)
	}
	repeatReject := env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+rejectID+"/reject", nil)
	requireStatus(t, repeatReject, http.StatusOK)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/"+rejectID+"/approve", map[string]any{}), http.StatusConflict)
	requireError(t, env.doNoCSRF(&alice, http.MethodPost, "/v1/me/fact-proposals/"+rejectID+"/approve", map[string]any{}), http.StatusForbidden)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/fact-proposals/not-a-uuid/approve", nil), http.StatusBadRequest)

	meRec := env.do(&alice, http.MethodGet, "/v1/me", nil)
	requireStatus(t, meRec, http.StatusOK)
	me := decodeBody[MeResponse](t, meRec)
	if me.Profile.OnboardingCompletedAt != nil {
		t.Fatalf("new profile should not be onboarded: %+v", me.Profile)
	}
	onboarded := env.do(&alice, http.MethodPost, "/v1/me/onboarding/complete", nil)
	requireStatus(t, onboarded, http.StatusOK)
	profile := decodeBody[Profile](t, onboarded)
	if profile.OnboardingCompletedAt == nil || profile.Version != me.Profile.Version+1 {
		t.Fatalf("unexpected completed profile: %+v", profile)
	}
	repeatOnboard := env.do(&alice, http.MethodPost, "/v1/me/onboarding/complete", nil)
	requireStatus(t, repeatOnboard, http.StatusOK)
	againProfile := decodeBody[Profile](t, repeatOnboard)
	if againProfile.OnboardingCompletedAt == nil || againProfile.Version != profile.Version {
		t.Fatalf("onboarding completion should be idempotent: %+v", againProfile)
	}
	requireError(t, env.doNoCSRF(&alice, http.MethodPost, "/v1/me/onboarding/complete", nil), http.StatusForbidden)
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/fact-proposals?status=approved", nil), http.StatusOK)
	env.assertLogsSafe(t, alice.Email, "Example Co", "Built SQL dashboards", "Improved sales")
}

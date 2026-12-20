package core

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func createFactAPI(t *testing.T, env *testEnv, user testUser, body map[string]any) Fact {
	t.Helper()
	rec := env.do(&user, http.MethodPost, "/v1/me/facts", body)
	requireStatus(t, rec, http.StatusCreated)
	return decodeBody[Fact](t, rec)
}

func createCVAPI(t *testing.T, env *testEnv, user testUser, body map[string]any) CV {
	t.Helper()
	rec := env.do(&user, http.MethodPost, "/v1/me/cvs", body)
	requireStatus(t, rec, http.StatusCreated)
	return decodeBody[CV](t, rec)
}

func validCVBody(userID, name string) map[string]any {
	return map[string]any{
		"file_name":            name,
		"mime_type":            "application/pdf",
		"size_bytes":           12345,
		"sha256":               strings.Repeat("a", 64),
		"r2_object_key":        "cvs/" + userID + "/" + name,
		"include_in_ai_memory": true,
	}
}

func TestProfileAndPreferencesOptimisticConcurrency(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")

	rec := env.do(&alice, http.MethodGet, "/v1/me", nil)
	requireStatus(t, rec, http.StatusOK)
	me := decodeBody[MeResponse](t, rec)
	if me.Profile.Version != 1 || me.Profile.Skills == nil || me.User.Email != alice.Email {
		t.Fatalf("unexpected default profile: %+v", me)
	}

	rec = env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{
		"version":          1,
		"display_name":     " Alice ",
		"full_name":        "Alice Doe",
		"headline":         "Data Analyst",
		"phone":            "+62 812 0000",
		"location":         "Jakarta",
		"portfolio_url":    "https://alice.example.test",
		"linkedin_url":     "https://linkedin.example.test/in/alice",
		"summary":          "Analyst with SQL experience.",
		"skills":           []string{"SQL", "Python", "sql"},
		"years_experience": 3,
	})
	requireStatus(t, rec, http.StatusOK)
	me = decodeBody[MeResponse](t, rec)
	if me.Profile.Version != 2 || me.Profile.FullName == nil || *me.Profile.FullName != "Alice Doe" ||
		me.User.DisplayName != "Alice" || len(me.Profile.Skills) != 2 ||
		me.Profile.Skills[0] != "SQL" || me.Profile.Skills[1] != "Python" ||
		me.Profile.YearsExperience == nil || *me.Profile.YearsExperience != 3 {
		t.Fatalf("unexpected profile update: %+v", me)
	}

	stale := env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 1, "headline": "Old"})
	if msg := requireError(t, stale, http.StatusConflict); msg != "version conflict" {
		t.Fatalf("conflict message = %q", msg)
	}
	invalidURL := env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 2, "portfolio_url": "javascript:alert(1)"})
	requireError(t, invalidURL, http.StatusBadRequest)
	unknown := env.do(&alice, http.MethodPatch, "/v1/me", []byte(`{"version":2,"unknown":true}`))
	requireError(t, unknown, http.StatusBadRequest)
	noFields := env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 2})
	requireError(t, noFields, http.StatusBadRequest)
	nullClear := env.do(&alice, http.MethodPatch, "/v1/me", []byte(`{"version":2,"headline":null}`))
	requireStatus(t, nullClear, http.StatusOK)
	me = decodeBody[MeResponse](t, nullClear)
	if me.Profile.Version != 3 || me.Profile.Headline != nil {
		t.Fatalf("null clear failed: %+v", me.Profile)
	}
	noVersion := env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"location": "Surabaya"})
	requireStatus(t, noVersion, http.StatusOK)
	me = decodeBody[MeResponse](t, noVersion)
	if me.Profile.Version != 4 || me.Profile.Location == nil || *me.Profile.Location != "Surabaya" {
		t.Fatalf("optional-version profile patch failed: %+v", me.Profile)
	}

	prefsRec := env.do(&alice, http.MethodGet, "/v1/me/preferences", nil)
	requireStatus(t, prefsRec, http.StatusOK)
	prefs := decodeBody[Preferences](t, prefsRec)
	if prefs.Version != 1 || prefs.SalaryCurrency != "IDR" || prefs.DailyPicksCadence != "daily" {
		t.Fatalf("unexpected default preferences: %+v", prefs)
	}

	prefsRec = env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{
		"version":             1,
		"preferred_functions": []string{"Data Analytics"},
		"role_families":       []string{"data_ai"},
		"preferred_location":  "Jakarta",
		"work_setups":         []string{"Remote", "Hybrid", "remote"},
		"preferred_level":     "Senior",
		"skills":              []string{"SQL"},
		"min_salary":          10000000,
		"salary_currency":     "idr",
		"daily_picks_cadence": "weekly",
	})
	requireStatus(t, prefsRec, http.StatusOK)
	prefs = decodeBody[Preferences](t, prefsRec)
	if prefs.Version != 2 || prefs.PreferredLevel == nil || *prefs.PreferredLevel != "senior" ||
		prefs.SalaryCurrency != "IDR" || prefs.DailyPicksCadence != "weekly" ||
		len(prefs.WorkSetups) != 2 || prefs.WorkSetups[0] != "remote" ||
		prefs.MinSalary == nil || *prefs.MinSalary != 10000000 {
		t.Fatalf("unexpected preference update: %+v", prefs)
	}
	stalePrefs := env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{"version": 1, "min_salary": 1})
	requireError(t, stalePrefs, http.StatusConflict)
	badCadence := env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{"version": 2, "daily_picks_cadence": "hourly"})
	requireError(t, badCadence, http.StatusBadRequest)
	badCurrency := env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{"version": 2, "salary_currency": "rupiah"})
	requireError(t, badCurrency, http.StatusBadRequest)
	env.assertLogsSafe(t, alice.Email, "Alice Doe", alice.SessionToken)
}

func TestFactsCRUDApproveAndSoftDelete(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))

	fact := createFactAPI(t, env, alice, map[string]any{
		"kind":         "experience",
		"organization": "Example Co",
		"title":        "Data Analyst",
		"location":     "Jakarta",
		"start_date":   "2024-01-01",
		"is_current":   true,
		"bullets":      []string{"Built SQL dashboards"},
		"skills":       []string{"SQL", "Python"},
		"source_cv_id": cv.ID,
		"source":       "cv",
		"metadata":     map[string]any{"confidence": 0.9},
	})
	if fact.Verified || fact.Source != "cv" || fact.Version != 1 || len(fact.Bullets) != 1 || len(fact.Skills) != 2 {
		t.Fatalf("unexpected created fact: %+v", fact)
	}
	if fact.VerifiedAt != nil || fact.SourceCVID == nil || *fact.SourceCVID != cv.ID {
		t.Fatalf("unexpected fact provenance: %+v", fact)
	}

	invalidBodies := []map[string]any{
		{"kind": "unknown"},
		{"kind": "experience", "start_date": "2024-13-01"},
		{"kind": "experience", "start_date": "2024-02-01", "end_date": "2024-01-01"},
		{"kind": "experience", "is_current": true, "end_date": "2024-01-01"},
		{"kind": "experience", "bullets": []string{""}},
		{"kind": "experience", "source": "magic"},
		{"kind": "experience", "metadata": []string{"not-object"}},
		{"kind": "experience", "source_cv_id": "not-a-uuid"},
	}
	for _, body := range invalidBodies {
		rec := env.do(&alice, http.MethodPost, "/v1/me/facts", body)
		requireError(t, rec, http.StatusBadRequest)
	}
	secondary := createFactAPI(t, env, alice, map[string]any{"kind": "skill", "title": "Go", "skills": []string{"Go"}})

	list := env.do(&alice, http.MethodGet, "/v1/me/facts?limit=1&offset=0", nil)
	requireStatus(t, list, http.StatusOK)
	page1 := decodeBody[ListResponse[Fact]](t, list)
	if page1.Total != 2 || len(page1.Items) != 1 || !page1.HasMore || page1.Limit != 1 {
		t.Fatalf("unexpected fact page1: %+v", page1)
	}
	list = env.do(&alice, http.MethodGet, "/v1/me/facts?limit=1&offset=1", nil)
	requireStatus(t, list, http.StatusOK)
	page2 := decodeBody[ListResponse[Fact]](t, list)
	if page2.Total != 2 || len(page2.Items) != 1 || page2.HasMore {
		t.Fatalf("unexpected fact page2: %+v", page2)
	}
	if page2.Items[0].ID != fact.ID && page2.Items[0].ID != secondary.ID {
		t.Fatalf("unexpected fact page2 item: %+v", page2)
	}
	filtered := env.do(&alice, http.MethodGet, "/v1/me/facts?kind=experience&verified=false", nil)
	requireStatus(t, filtered, http.StatusOK)
	filteredPage := decodeBody[ListResponse[Fact]](t, filtered)
	if filteredPage.Total != 1 || len(filteredPage.Items) != 1 || filteredPage.Items[0].ID != fact.ID {
		t.Fatalf("unexpected fact filter: %+v", filteredPage)
	}
	for _, path := range []string{"/v1/me/facts?limit=0", "/v1/me/facts?limit=101", "/v1/me/facts?offset=-1", "/v1/me/facts?kind=bad", "/v1/me/facts?verified=maybe"} {
		rec := env.do(&alice, http.MethodGet, path, nil)
		requireError(t, rec, http.StatusBadRequest)
	}

	patched := env.do(&alice, http.MethodPatch, "/v1/me/facts/"+fact.ID, map[string]any{
		"version": 1,
		"title":   "Senior Data Analyst",
		"bullets": []string{"Built SQL dashboards", "Automated reporting"},
	})
	requireStatus(t, patched, http.StatusOK)
	fact = decodeBody[Fact](t, patched)
	if fact.Version != 2 || fact.Title == nil || *fact.Title != "Senior Data Analyst" || len(fact.Bullets) != 2 {
		t.Fatalf("unexpected fact patch: %+v", fact)
	}
	stale := env.do(&alice, http.MethodPatch, "/v1/me/facts/"+fact.ID, map[string]any{"version": 1, "title": "Stale"})
	requireError(t, stale, http.StatusConflict)
	badPatch := env.do(&alice, http.MethodPatch, "/v1/me/facts/"+fact.ID, map[string]any{"version": 2, "metadata": []int{1}})
	requireError(t, badPatch, http.StatusBadRequest)

	approved := env.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve?version=2", nil)
	requireStatus(t, approved, http.StatusOK)
	fact = decodeBody[Fact](t, approved)
	if !fact.Verified || fact.VerifiedAt == nil || fact.Version != 3 {
		t.Fatalf("unexpected approved fact: %+v", fact)
	}
	idempotent := env.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve", nil)
	requireStatus(t, idempotent, http.StatusOK)
	again := decodeBody[Fact](t, idempotent)
	if again.Version != 3 || !again.Verified {
		t.Fatalf("approve must be idempotent: %+v", again)
	}
	staleApprove := env.do(&alice, http.MethodPost, "/v1/me/facts/"+fact.ID+"/approve?version=2", nil)
	requireError(t, staleApprove, http.StatusConflict)

	verifiedList := env.do(&alice, http.MethodGet, "/v1/me/facts?verified=true", nil)
	requireStatus(t, verifiedList, http.StatusOK)
	verifiedPage := decodeBody[ListResponse[Fact]](t, verifiedList)
	if verifiedPage.Total != 1 || verifiedPage.Items[0].ID != fact.ID {
		t.Fatalf("unexpected verified list: %+v", verifiedPage)
	}

	badDelete := env.do(&alice, http.MethodDelete, "/v1/me/facts/"+secondary.ID+"?version=99", nil)
	requireError(t, badDelete, http.StatusConflict)
	deleted := env.do(&alice, http.MethodDelete, "/v1/me/facts/"+fact.ID+"?version=3", nil)
	requireStatus(t, deleted, http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/facts/"+fact.ID, nil), http.StatusNotFound)
	requireError(t, env.do(&alice, http.MethodDelete, "/v1/me/facts/"+fact.ID, nil), http.StatusNotFound)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/facts/not-a-uuid", nil), http.StatusBadRequest)
	finalList := env.do(&alice, http.MethodGet, "/v1/me/facts", nil)
	requireStatus(t, finalList, http.StatusOK)
	finalPage := decodeBody[ListResponse[Fact]](t, finalList)
	if finalPage.Total != 1 || finalPage.Items[0].ID != secondary.ID {
		t.Fatalf("soft-deleted fact still listed: %+v", finalPage)
	}
	var deletedAt *time.Time
	if err := env.db.QueryRow(`SELECT deleted_at FROM app.fact_bank_item WHERE id = $1::uuid`, fact.ID).Scan(&deletedAt); err != nil || deletedAt == nil {
		t.Fatalf("fact not soft-deleted in db: err=%v deletedAt=%v", err, deletedAt)
	}
	env.assertLogsSafe(t, alice.Email, "Example Co", "Senior Data Analyst")
}

func TestCVStoragePresignDeleteAndAccountDeletion(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice-storage@example.test")
	bob := env.createUser("bob-storage@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))
	key := "cvs/" + alice.ID + "/alice.pdf"
	if err := env.storage.Put(t.Context(), "cvs", key, []byte("%PDF-1.4 sample"), "application/pdf"); err != nil {
		t.Fatalf("put fixture object: %v", err)
	}

	upload := env.do(&alice, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/upload-url", nil)
	requireStatus(t, upload, http.StatusOK)
	uploadReq := decodeBody[struct {
		URL       string            `json:"url"`
		Method    string            `json:"method"`
		Headers   map[string]string `json:"headers"`
		ExpiresIn int               `json:"expires_in"`
	}](t, upload)
	if uploadReq.Method != http.MethodPut || uploadReq.ExpiresIn != 300 ||
		uploadReq.Headers["If-None-Match"] != "*" || uploadReq.Headers["Content-Type"] != "application/pdf" {
		t.Fatalf("unexpected upload presign: %+v", uploadReq)
	}
	if strings.Contains(uploadReq.URL, "official-secret") {
		t.Fatalf("unexpected secret in URL: %s", uploadReq.URL)
	}

	download := env.do(&alice, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/download-url", nil)
	requireStatus(t, download, http.StatusOK)
	downloadReq := decodeBody[struct {
		URL    string `json:"url"`
		Method string `json:"method"`
	}](t, download)
	if downloadReq.Method != http.MethodGet || downloadReq.URL == "" {
		t.Fatalf("unexpected download presign: %+v", downloadReq)
	}

	// Another user cannot obtain signed URLs for Alice's CV.
	requireError(t, env.do(&bob, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/upload-url", nil), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/download-url", nil), http.StatusNotFound)
	// Unauthenticated requests are rejected by auth middleware.
	requireStatus(t, env.do(nil, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/download-url", nil), http.StatusUnauthorized)

	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/cvs/"+cv.ID, nil), http.StatusNoContent)
	if _, err := env.storage.Get(t.Context(), "cvs", key, 0); err == nil {
		t.Fatal("CV delete did not remove R2 object")
	}
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cvs/"+cv.ID+"/upload-url", nil), http.StatusNotFound)

	// Account deletion also removes all remaining user-owned objects.
	secondKey := "cvs/" + alice.ID + "/second.pdf"
	if err := env.storage.Put(t.Context(), "cvs", secondKey, []byte("%PDF-1.4"), "application/pdf"); err != nil {
		t.Fatalf("put second object: %v", err)
	}
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/auth/account/delete", nil), http.StatusAccepted)
	if _, err := env.storage.Get(t.Context(), "cvs", secondKey, 0); err == nil {
		t.Fatal("account delete did not remove user CV objects")
	}
	env.assertLogsSafe(t, alice.Email, bob.Email, key, secondKey)
}

func TestAccountDeletionPurgesAllUserRows(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("purge-alice@example.test")
	bob := env.createUser("purge-bob@example.test")
	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))
	createFactAPI(t, env, alice, map[string]any{"kind": "skill", "title": "SQL", "skills": []string{"SQL"}})
	insertProposal(t, env, alice.ID, cv.ID, "skill", map[string]any{"title": "Go"})
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 1, "full_name": "Alice Purge"}), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{"version": 1, "preferred_location": "Jakarta"}), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{"job_key": 7}), http.StatusCreated)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{"job_key": 7}), http.StatusCreated)
	insertTailoredResume(t, env, alice.ID, "Tailored")
	createFactAPI(t, env, bob, map[string]any{"kind": "skill", "title": "Bob SQL", "skills": []string{"SQL"}})

	statements := []string{
		`INSERT INTO app.cover_letter (user_id, job_key, content) VALUES ($1::uuid, 7, 'Letter')`,
		`INSERT INTO app.cover_letter_version (cover_letter_id, user_id, version, content)
		 SELECT id, $1::uuid, 1, content FROM app.cover_letter WHERE user_id = $1::uuid`,
		`INSERT INTO app.daily_pick (user_id, job_key, pick_date) VALUES ($1::uuid, 7, '2026-12-19')`,
		`INSERT INTO app.queue_job (user_id, kind, payload) VALUES ($1::uuid, 'cv_parse', '{"cv_document_id":"x"}'::jsonb)`,
		`INSERT INTO app.llm_usage (user_id, provider, model, operation, cost_micros) VALUES ($1::uuid, 'test', 'test-model', 'chat', 10)`,
		`INSERT INTO app.email_outbox (user_id, to_email, template, subject, payload) VALUES ($1::uuid, 'purge-alice@example.test', 'magic_link', 'subject', '{"to":"purge-alice@example.test"}'::jsonb)`,
		`INSERT INTO app.email_suppression (email, reason, user_id) VALUES ('purge-alice@example.test', 'manual', $1::uuid)`,
		`INSERT INTO app.close_report (user_id, job_key, reason) VALUES ($1::uuid, 7, 'closed')`,
	}
	for _, stmt := range statements {
		if _, err := env.db.Exec(stmt, alice.ID); err != nil {
			t.Fatalf("seed %q: %v", stmt, err)
		}
	}
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/auth/account/delete", nil), http.StatusAccepted)

	for _, table := range []string{
		"users", "sessions", "user_profile", "job_preference", "cv_document",
		"fact_bank_item", "fact_proposal", "tailored_resume", "cover_letter",
		"cover_letter_version", "saved_job", "application", "daily_pick", "queue_job", "llm_usage",
		"close_report",
	} {
		column := "user_id"
		if table == "users" {
			column = "id"
		}
		var count int
		if err := env.db.QueryRow(
			`SELECT count(*) FROM app.`+table+` WHERE `+column+` = $1::uuid`, alice.ID,
		).Scan(&count); err != nil {
			t.Fatalf("count %s: %v", table, err)
		}
		if count != 0 {
			t.Fatalf("%s still has %d rows for deleted user", table, count)
		}
	}
	for table, column := range map[string]string{
		"email_outbox":      "to_email",
		"email_suppression": "email",
	} {
		var count int
		if err := env.db.QueryRow(
			`SELECT count(*) FROM app.`+table+` WHERE lower(`+column+`) = lower($1)`,
			alice.Email,
		).Scan(&count); err != nil {
			t.Fatalf("count %s by email: %v", table, err)
		}
		if count != 0 {
			t.Fatalf("%s still has %d rows for deleted email", table, count)
		}
	}
	var bobFacts int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.fact_bank_item WHERE user_id = $1::uuid`, bob.ID).Scan(&bobFacts); err != nil || bobFacts != 1 {
		t.Fatalf("bob data affected: count=%d err=%v", bobFacts, err)
	}
	env.assertLogsSafe(t, alice.Email, bob.Email, "Alice Purge", "Tailored")
}

func TestCVMetadataQuotaRateLimitAndSoftDelete(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")

	cv := createCVAPI(t, env, alice, validCVBody(alice.ID, "alice.pdf"))
	if cv.Version != 1 || cv.Status != "uploaded" || cv.R2ObjectKey == nil || cv.SizeBytes == nil ||
		*cv.SizeBytes != 12345 || !cv.IncludeInAIMemory {
		t.Fatalf("unexpected cv: %+v", cv)
	}
	if strings.Contains(strings.ToLower(strings.Join([]string{cv.FileName, *cv.R2ObjectKey}, " ")), "bytes") {
		t.Fatalf("unexpected cv payload: %+v", cv)
	}

	invalidBodies := []map[string]any{
		{},
		{"file_name": "a/b.pdf", "mime_type": "application/pdf", "size_bytes": 10, "r2_object_key": "cvs/" + alice.ID + "/a.pdf"},
		{"file_name": "a.pdf", "mime_type": "text/plain", "size_bytes": 10, "r2_object_key": "cvs/" + alice.ID + "/a.pdf"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 0, "r2_object_key": "cvs/" + alice.ID + "/a.pdf"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 3 * 1024 * 1024, "r2_object_key": "cvs/" + alice.ID + "/a.pdf"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 10, "r2_object_key": "cvs/other/a.pdf"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 10, "r2_object_key": "cvs/" + alice.ID + "/../a.pdf"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 10, "r2_object_key": "cvs/" + alice.ID + "/a.pdf", "sha256": "short"},
		{"file_name": "a.pdf", "mime_type": "application/pdf", "size_bytes": 10, "r2_object_key": "cvs/" + alice.ID + "/a.pdf", "unknown": true},
	}
	for _, body := range invalidBodies {
		requireError(t, env.do(&alice, http.MethodPost, "/v1/me/cvs", body), http.StatusBadRequest)
	}

	patched := env.do(&alice, http.MethodPatch, "/v1/me/cvs/"+cv.ID, map[string]any{
		"version":              1,
		"role_tag":             "data",
		"include_in_ai_memory": false,
		"file_name":            "alice-data.pdf",
	})
	requireStatus(t, patched, http.StatusOK)
	cv = decodeBody[CV](t, patched)
	if cv.Version != 2 || cv.RoleTag == nil || *cv.RoleTag != "data" || cv.IncludeInAIMemory || cv.FileName != "alice-data.pdf" {
		t.Fatalf("unexpected cv patch: %+v", cv)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/cvs/"+cv.ID, map[string]any{"version": 1, "role_tag": "old"}), http.StatusConflict)
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/cvs/"+cv.ID, map[string]any{"version": 2, "file_name": "../bad.pdf"}), http.StatusBadRequest)

	requireError(t, env.do(&alice, http.MethodDelete, "/v1/me/cvs/"+cv.ID+"?version=1", nil), http.StatusConflict)
	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/cvs/"+cv.ID+"?version=2", nil), http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/cvs/"+cv.ID, nil), http.StatusNotFound)
	list := env.do(&alice, http.MethodGet, "/v1/me/cvs", nil)
	requireStatus(t, list, http.StatusOK)
	page := decodeBody[ListResponse[CV]](t, list)
	if page.Total != 0 || len(page.Items) != 0 {
		t.Fatalf("deleted cv still listed: %+v", page)
	}
	var status string
	var deletedAt *time.Time
	var version int
	if err := env.db.QueryRow(`SELECT status, deleted_at, version FROM app.cv_document WHERE id = $1::uuid`, cv.ID).Scan(&status, &deletedAt, &version); err != nil {
		t.Fatalf("query soft deleted cv: %v", err)
	}
	if status != "deleted" || deletedAt == nil || version != 3 {
		t.Fatalf("cv not soft deleted: status=%s deleted=%v version=%d", status, deletedAt, version)
	}

	quotaEnv := newTestEnv(t, func(o *testOptions) {
		o.limits.CVActiveQuota = 2
		o.limits.CVUploadLimit = 10
	})
	alice = quotaEnv.createUser("alice@example.test")
	createCVAPI(t, quotaEnv, alice, validCVBody(alice.ID, "one.pdf"))
	createCVAPI(t, quotaEnv, alice, validCVBody(alice.ID, "two.pdf"))
	third := quotaEnv.do(&alice, http.MethodPost, "/v1/me/cvs", validCVBody(alice.ID, "three.pdf"))
	if msg := requireError(t, third, http.StatusTooManyRequests); msg != "cv quota exceeded" {
		t.Fatalf("quota error = %q", msg)
	}

	rateEnv := newTestEnv(t, func(o *testOptions) {
		o.limits.CVActiveQuota = 10
		o.limits.CVUploadLimit = 1
	})
	alice = rateEnv.createUser("alice@example.test")
	createCVAPI(t, rateEnv, alice, validCVBody(alice.ID, "one.pdf"))
	limited := rateEnv.do(&alice, http.MethodPost, "/v1/me/cvs", validCVBody(alice.ID, "two.pdf"))
	requireError(t, limited, http.StatusTooManyRequests)
	if limited.Header().Get("Retry-After") == "" {
		t.Fatal("rate-limited cv upload missing Retry-After")
	}
	rateEnv.assertLogsSafe(t, alice.Email, "alice.pdf", "data")
}

func insertTailoredResume(t *testing.T, env *testEnv, userID, title string) string {
	t.Helper()
	var id string
	if err := env.db.QueryRow(`
		INSERT INTO app.tailored_resume (user_id, job_key, target_title, content)
		VALUES ($1::uuid, 7, $2, '{"summary":"safe"}'::jsonb)
		RETURNING id::text`, userID, title).Scan(&id); err != nil {
		t.Fatalf("insert tailored resume: %v", err)
	}
	return id
}

func insertCoverLetter(t *testing.T, env *testEnv, userID, title string) string {
	t.Helper()
	var id string
	if err := env.db.QueryRow(`
		INSERT INTO app.cover_letter (user_id, job_key, title, content)
		VALUES ($1::uuid, 7, $2, 'hello')
		RETURNING id::text`, userID, title).Scan(&id); err != nil {
		t.Fatalf("insert cover letter: %v", err)
	}
	return id
}

func TestSavedJobsAndApplicationStages(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	bob := env.createUser("bob@example.test")

	saved := env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{
		"job_key":      7,
		"job_snapshot": map[string]any{"title": "Data Analyst", "company": "Example"},
		"note":         "alice-private-note",
	})
	requireStatus(t, saved, http.StatusCreated)
	job := decodeBody[SavedJob](t, saved)
	if job.JobKey != 7 || job.Version != 1 || job.Note == nil || *job.Note != "alice-private-note" || len(job.JobSnapshot) == 0 {
		t.Fatalf("unexpected saved job: %+v", job)
	}
	updated := env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{
		"job_key":      7,
		"job_snapshot": map[string]any{"title": "Data Analyst"},
		"note":         "alice-private-note-2",
	})
	requireStatus(t, updated, http.StatusOK)
	job = decodeBody[SavedJob](t, updated)
	if job.Version != 2 || job.Note == nil || *job.Note != "alice-private-note-2" {
		t.Fatalf("unexpected saved job upsert: %+v", job)
	}
	patched := env.do(&alice, http.MethodPatch, "/v1/me/saved-jobs/7", map[string]any{"version": 2, "note": "updated"})
	requireStatus(t, patched, http.StatusOK)
	job = decodeBody[SavedJob](t, patched)
	if job.Version != 3 || job.Note == nil || *job.Note != "updated" {
		t.Fatalf("unexpected saved job patch: %+v", job)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/saved-jobs/7", map[string]any{"version": 2, "note": "stale"}), http.StatusConflict)
	noVersionJob := env.do(&alice, http.MethodPatch, "/v1/me/saved-jobs/7", map[string]any{"note": "no version"})
	requireStatus(t, noVersionJob, http.StatusOK)
	if job = decodeBody[SavedJob](t, noVersionJob); job.Version != 4 || job.Note == nil || *job.Note != "no version" {
		t.Fatalf("optional-version saved job patch failed: %+v", job)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/saved-jobs/99", map[string]any{"version": 1, "note": "missing"}), http.StatusNotFound)
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/saved-jobs/notnum", map[string]any{"version": 1}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{"job_key": 0}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{"job_key": 7, "job_snapshot": []int{1}}), http.StatusBadRequest)
	list := env.do(&alice, http.MethodGet, "/v1/me/saved-jobs?limit=10", nil)
	requireStatus(t, list, http.StatusOK)
	savedPage := decodeBody[ListResponse[SavedJob]](t, list)
	if savedPage.Total != 1 || savedPage.Items[0].JobKey != 7 {
		t.Fatalf("unexpected saved jobs list: %+v", savedPage)
	}
	bobList := env.do(&bob, http.MethodGet, "/v1/me/saved-jobs", nil)
	requireStatus(t, bobList, http.StatusOK)
	if bobPage := decodeBody[ListResponse[SavedJob]](t, bobList); bobPage.Total != 0 {
		t.Fatalf("bob saw alice saved jobs: %+v", bobPage)
	}
	requireError(t, env.do(&bob, http.MethodPatch, "/v1/me/saved-jobs/7", map[string]any{"version": 1, "note": "steal"}), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodDelete, "/v1/me/saved-jobs/7", nil), http.StatusNotFound)
	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/saved-jobs/7", nil), http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodDelete, "/v1/me/saved-jobs/7", nil), http.StatusNotFound)

	appRec := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key":      7,
		"job_snapshot": map[string]any{"title": "Data Analyst"},
		"stage":        "saved",
		"note":         "alice-app-note",
	})
	requireStatus(t, appRec, http.StatusCreated)
	app := decodeBody[Application](t, appRec)
	if app.Version != 1 || app.Stage != "saved" || app.AppliedAt != nil {
		t.Fatalf("unexpected application: %+v", app)
	}
	dup := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{"job_key": 7})
	if msg := requireError(t, dup, http.StatusConflict); msg != "application already exists" {
		t.Fatalf("duplicate application message = %q", msg)
	}
	appliedRec := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{"job_key": 9, "stage": "applied"})
	requireStatus(t, appliedRec, http.StatusCreated)
	applied := decodeBody[Application](t, appliedRec)
	if applied.Stage != "applied" || applied.AppliedAt == nil {
		t.Fatalf("applied stage should stamp applied_at: %+v", applied)
	}
	for _, body := range []map[string]any{
		{"job_key": 11, "stage": "bad"},
		{"job_key": 11, "applied_at": "not-a-time"},
		{"job_key": 11, "tailored_resume_id": "not-a-uuid"},
		{"job_key": 11, "tailored_resume_id": "00000000-0000-4000-8000-000000000000"},
	} {
		requireError(t, env.do(&alice, http.MethodPost, "/v1/me/applications", body), http.StatusBadRequest)
	}

	bobResume := insertTailoredResume(t, env, bob.ID, "Bob Resume")
	bobCover := insertCoverLetter(t, env, bob.ID, "Bob Cover")
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key": 11, "tailored_resume_id": bobResume,
	}), http.StatusBadRequest)
	requireError(t, env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key": 11, "cover_letter_id": bobCover,
	}), http.StatusBadRequest)
	aliceResume := insertTailoredResume(t, env, alice.ID, "Alice Resume")
	aliceCover := insertCoverLetter(t, env, alice.ID, "Alice Cover")
	withRefs := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key":            11,
		"tailored_resume_id": aliceResume,
		"cover_letter_id":    aliceCover,
	})
	requireStatus(t, withRefs, http.StatusCreated)
	refApp := decodeBody[Application](t, withRefs)
	if refApp.TailoredResumeID == nil || *refApp.TailoredResumeID != aliceResume ||
		refApp.CoverLetterID == nil || *refApp.CoverLetterID != aliceCover {
		t.Fatalf("unexpected application refs: %+v", refApp)
	}

	patch := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+refApp.ID, map[string]any{
		"version":           1,
		"stage":             "interview",
		"note":              "interview scheduled",
		"next_follow_up_at": "2026-12-25T09:00:00Z",
	})
	requireStatus(t, patch, http.StatusOK)
	refApp = decodeBody[Application](t, patch)
	if refApp.Version != 2 || refApp.Stage != "interview" || refApp.Note == nil ||
		*refApp.Note != "interview scheduled" || refApp.NextFollowUpAt == nil {
		t.Fatalf("unexpected application patch: %+v", refApp)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/applications/"+refApp.ID, map[string]any{"version": 1, "stage": "offer"}), http.StatusConflict)
	noVersionApp := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+refApp.ID, map[string]any{"note": "no version"})
	requireStatus(t, noVersionApp, http.StatusOK)
	if refApp = decodeBody[Application](t, noVersionApp); refApp.Version != 3 || refApp.Note == nil || *refApp.Note != "no version" {
		t.Fatalf("optional-version application patch failed: %+v", refApp)
	}
	invalidPatch := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+refApp.ID, map[string]any{"version": 2, "stage": "bad"})
	requireError(t, invalidPatch, http.StatusBadRequest)

	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/applications/"+refApp.ID, nil), http.StatusOK)
	requireError(t, env.do(&bob, http.MethodGet, "/v1/me/applications/"+refApp.ID, nil), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodPatch, "/v1/me/applications/"+refApp.ID, map[string]any{"version": 2, "stage": "offer"}), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodDelete, "/v1/me/applications/"+refApp.ID, nil), http.StatusNotFound)
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/applications/"+app.ID, nil), http.StatusOK)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/applications/not-a-uuid", nil), http.StatusBadRequest)

	apps := env.do(&alice, http.MethodGet, "/v1/me/applications?stage=saved&limit=1", nil)
	requireStatus(t, apps, http.StatusOK)
	appPage := decodeBody[ListResponse[Application]](t, apps)
	if appPage.Total != 1 || len(appPage.Items) != 1 || appPage.Items[0].ID != app.ID {
		t.Fatalf("unexpected application filter: %+v", appPage)
	}
	allApps := env.do(&alice, http.MethodGet, "/v1/me/applications?limit=1&offset=1", nil)
	requireStatus(t, allApps, http.StatusOK)
	allPage := decodeBody[ListResponse[Application]](t, allApps)
	if allPage.Total != 3 || len(allPage.Items) != 1 || !allPage.HasMore {
		t.Fatalf("unexpected application pagination: %+v", allPage)
	}
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/applications?stage=nope", nil), http.StatusBadRequest)
	bobApps := env.do(&bob, http.MethodGet, "/v1/me/applications", nil)
	requireStatus(t, bobApps, http.StatusOK)
	if bobPage := decodeBody[ListResponse[Application]](t, bobApps); bobPage.Total != 0 {
		t.Fatalf("bob saw alice applications: %+v", bobPage)
	}
	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/applications/"+refApp.ID, nil), http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/applications/"+refApp.ID, nil), http.StatusNotFound)
	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/applications/"+app.ID, nil), http.StatusNoContent)
	env.assertLogsSafe(t, alice.Email, bob.Email, "alice-private-note", "alice-app-note", "interview scheduled")
}

func TestCloseReportExportIsolationAndSecurity(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice@example.test")
	bob := env.createUser("bob@example.test")

	// Unauthenticated requests are rejected.
	unauth := env.doNoCSRF(nil, http.MethodGet, "/v1/me", nil)
	requireError(t, unauth, http.StatusUnauthorized)
	unauthReport := env.doNoCSRF(nil, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "closed"})
	requireError(t, unauthReport, http.StatusUnauthorized)

	// Writes require CSRF and an allowed origin.
	noCSRF := env.doNoCSRF(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 1, "headline": "X"})
	requireError(t, noCSRF, http.StatusForbidden)
	badOrigin := httptest.NewRequest(http.MethodPatch, "http://api.example.test/v1/me", bytes.NewReader([]byte(`{"version":1,"headline":"X"}`)))
	badOrigin.Header.Set("Content-Type", "application/json")
	badOrigin.Header.Set("Origin", "https://evil.example.test")
	badOrigin.AddCookie(&http.Cookie{Name: "loker_session", Value: alice.SessionToken})
	badOrigin.AddCookie(&http.Cookie{Name: "loker_csrf", Value: alice.CSRFValue})
	badOrigin.Header.Set("X-CSRF-Token", alice.CSRFValue)
	badRec := httptest.NewRecorder()
	env.mux.ServeHTTP(badRec, badOrigin)
	requireError(t, badRec, http.StatusForbidden)

	preflight := httptest.NewRequest(http.MethodOptions, "http://api.example.test/v1/me", nil)
	preflight.Header.Set("Origin", "https://app.example.test")
	preflightRec := httptest.NewRecorder()
	env.mux.ServeHTTP(preflightRec, preflight)
	requireStatus(t, preflightRec, http.StatusNoContent)
	if preflightRec.Header().Get("Access-Control-Allow-Origin") != "https://app.example.test" ||
		preflightRec.Header().Get("Access-Control-Allow-Credentials") != "true" {
		t.Fatalf("unexpected preflight headers: %v", preflightRec.Header())
	}
	preflightBad := httptest.NewRequest(http.MethodOptions, "http://api.example.test/v1/me", nil)
	preflightBad.Header.Set("Origin", "https://evil.example.test")
	preflightBadRec := httptest.NewRecorder()
	env.mux.ServeHTTP(preflightBadRec, preflightBad)
	requireError(t, preflightBadRec, http.StatusForbidden)

	// Close report flow (auth cookie without CSRF header, matching web SSR proxy).
	report := env.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "closed"})
	requireStatus(t, report, http.StatusAccepted)
	var reportBody struct {
		OK     bool        `json:"ok"`
		Report CloseReport `json:"report"`
	}
	if err := json.Unmarshal(report.Body.Bytes(), &reportBody); err != nil {
		t.Fatalf("decode report: %v", err)
	}
	if !reportBody.OK || reportBody.Report.JobKey != 7 || reportBody.Report.Status != "open" ||
		reportBody.Report.Reason == nil || *reportBody.Report.Reason != "closed" {
		t.Fatalf("unexpected report: %+v", reportBody)
	}
	repeat := env.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "closed"})
	requireStatus(t, repeat, http.StatusAccepted)
	requireStatus(t, env.doNoCSRF(&bob, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "closed"}), http.StatusAccepted)
	requireError(t, env.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "spam"}), http.StatusBadRequest)
	requireError(t, env.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/missing-job/report", map[string]any{"reason": "closed"}), http.StatusNotFound)
	var count int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.close_report WHERE job_key = 7`).Scan(&count); err != nil || count != 2 {
		t.Fatalf("close reports count=%d err=%v want 2", count, err)
	}
	evilOriginReport := httptest.NewRequest(http.MethodPost, "http://api.example.test/v1/jobs/data-analyst-7/report", bytes.NewReader([]byte(`{"reason":"closed"}`)))
	evilOriginReport.Header.Set("Content-Type", "application/json")
	evilOriginReport.Header.Set("Origin", "https://evil.example.test")
	evilOriginReport.AddCookie(&http.Cookie{Name: "loker_session", Value: alice.SessionToken})
	evilRec := httptest.NewRecorder()
	env.mux.ServeHTTP(evilRec, evilOriginReport)
	requireError(t, evilRec, http.StatusForbidden)

	// Seed user data for export and cross-user isolation.
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me", map[string]any{"version": 1, "full_name": "Alice Doe"}), http.StatusOK)
	createCVAPI(t, env, alice, validCVBody(alice.ID, "alice-export.pdf"))
	aliceFact := createFactAPI(t, env, alice, map[string]any{"kind": "experience", "title": "Alice Fact", "organization": "Alice Org"})
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{"version": 1, "preferred_location": "Bandung"}), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{"job_key": 7, "note": "alice-export-note"}), http.StatusCreated)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{"job_key": 7, "note": "alice-app-note"}), http.StatusCreated)
	insertTailoredResume(t, env, alice.ID, "Alice Tailored")
	createFactAPI(t, env, bob, map[string]any{"kind": "skill", "title": "Bob Fact"})
	requireStatus(t, env.do(&bob, http.MethodPost, "/v1/me/saved-jobs", map[string]any{"job_key": 7, "note": "bob-private-note"}), http.StatusCreated)
	requireStatus(t, env.do(&bob, http.MethodPatch, "/v1/me", map[string]any{"version": 1, "full_name": "Bob Private"}), http.StatusOK)

	requireError(t, env.do(&bob, http.MethodGet, "/v1/me/facts/"+aliceFact.ID, nil), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodPatch, "/v1/me/facts/"+aliceFact.ID, map[string]any{"version": 1, "title": "Hijack"}), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodDelete, "/v1/me/facts/"+aliceFact.ID, nil), http.StatusNotFound)

	export := env.do(&alice, http.MethodGet, "/v1/me/export", nil)
	requireStatus(t, export, http.StatusOK)
	data := decodeBody[ExportResponse](t, export)
	if data.User.ID != alice.ID || data.Profile.FullName == nil || *data.Profile.FullName != "Alice Doe" ||
		data.Profile.Headline != nil || len(data.Facts) != 1 || len(data.CVs) != 1 ||
		len(data.SavedJobs) != 1 || len(data.Applications) != 1 || len(data.TailoredResumes) != 1 ||
		len(data.CloseReports) != 1 || data.Preferences.PreferredLocation == nil ||
		*data.Preferences.PreferredLocation != "Bandung" {
		t.Fatalf("unexpected export: %+v", data)
	}
	raw := export.Body.String()
	for _, forbidden := range []string{bob.Email, "Bob Private", "bob-private-note", "Bob Fact"} {
		if strings.Contains(raw, forbidden) {
			t.Fatalf("export leaked another user's data %q", forbidden)
		}
	}
	for _, expected := range []string{"alice-export-note", "alice-app-note", "Alice Fact", "alice-export.pdf"} {
		if !strings.Contains(raw, expected) {
			t.Fatalf("export missing own data %q", expected)
		}
	}
	env.assertLogsSafe(t, alice.Email, bob.Email, "Alice Doe", "Bob Private", "alice-export-note", "bob-private-note", alice.SessionToken, bob.SessionToken)

	// Report rate limiting.
	rateEnv := newTestEnv(t, func(o *testOptions) { o.limits.ReportLimit = 1 })
	alice = rateEnv.createUser("alice@example.test")
	requireStatus(t, rateEnv.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/data-analyst-7/report", map[string]any{"reason": "closed"}), http.StatusAccepted)
	limited := rateEnv.doNoCSRF(&alice, http.MethodPost, "/v1/jobs/backend-dev-9/report", map[string]any{"reason": "closed"})
	requireError(t, limited, http.StatusTooManyRequests)
	if limited.Header().Get("Retry-After") == "" {
		t.Fatal("report rate limit missing Retry-After")
	}
}

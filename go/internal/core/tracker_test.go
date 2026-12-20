package core

import (
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestApplicationTimelineRemindersIsolationExportAndDeletion(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice-tracker@example.test")
	bob := env.createUser("bob-tracker@example.test")

	// Defaults: reminders stay off until explicitly enabled.
	prefsRec := env.do(&alice, http.MethodGet, "/v1/me/preferences", nil)
	requireStatus(t, prefsRec, http.StatusOK)
	prefs := decodeBody[Preferences](t, prefsRec)
	if prefs.EmailReminders || prefs.Version != 1 {
		t.Fatalf("unexpected default preferences: %+v", prefs)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{
		"version": 1, "email_reminders": "yes",
	}), http.StatusBadRequest)

	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/saved-jobs", map[string]any{
		"job_key":      7,
		"job_snapshot": map[string]any{"title": "Data Analyst", "company": "Example"},
		"note":         "alice-saved-note",
	}), http.StatusCreated)
	requireStatus(t, env.do(&bob, http.MethodPost, "/v1/me/saved-jobs", map[string]any{
		"job_key": 7, "note": "bob-saved-note",
	}), http.StatusCreated)

	appRec := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key":           7,
		"job_snapshot":      map[string]any{"title": "Data Analyst", "company": "Example"},
		"note":              "alice-app-note",
		"next_follow_up_at": "2026-12-25T09:00:00Z",
	})
	requireStatus(t, appRec, http.StatusCreated)
	app := decodeBody[Application](t, appRec)

	eventsRec := env.do(&alice, http.MethodGet, "/v1/me/applications/"+app.ID+"/events", nil)
	requireStatus(t, eventsRec, http.StatusOK)
	eventsPage := decodeBody[ListResponse[ApplicationEvent]](t, eventsRec)
	if eventsPage.Total != 1 || eventsPage.Items[0].Kind != "created" ||
		eventsPage.Items[0].ToStage == nil || *eventsPage.Items[0].ToStage != "saved" ||
		eventsPage.Items[0].Note == nil || *eventsPage.Items[0].Note != "alice-app-note" {
		t.Fatalf("unexpected initial timeline: %+v", eventsPage)
	}
	if n := applicationReminderCount(t, env, alice.ID, ""); n != 0 {
		t.Fatalf("reminders should be off by default, got %d rows", n)
	}

	// Enabling the preference schedules one reminder for the existing future follow-up.
	prefsRec = env.do(&alice, http.MethodPatch, "/v1/me/preferences", map[string]any{
		"version": 1, "email_reminders": true,
	})
	requireStatus(t, prefsRec, http.StatusOK)
	prefs = decodeBody[Preferences](t, prefsRec)
	if !prefs.EmailReminders || prefs.Version != 2 {
		t.Fatalf("unexpected enabled preferences: %+v", prefs)
	}
	var (
		status    string
		scheduled time.Time
		key       string
		payload   string
	)
	if err := env.db.QueryRow(`
		SELECT status, scheduled_at, idempotency_key, payload::text
		FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder'`, alice.ID,
	).Scan(&status, &scheduled, &key, &payload); err != nil {
		t.Fatalf("query reminder outbox: %v", err)
	}
	wantFollowUp := time.Date(2026, 12, 25, 9, 0, 0, 0, time.UTC)
	if status != "pending" || !scheduled.UTC().Equal(wantFollowUp) ||
		!strings.HasPrefix(key, "application_reminder:"+app.ID+":") {
		t.Fatalf("unexpected reminder row: status=%q scheduled=%s key=%q", status, scheduled, key)
	}
	if !strings.Contains(payload, "Data Analyst") || !strings.Contains(payload, "Example") ||
		!strings.Contains(payload, "/tracker#application-"+app.ID) {
		t.Fatalf("unexpected reminder payload: %s", payload)
	}

	// Stage update is recorded; retrying the same stage (even with the old
	// version) is idempotent and does not duplicate events or bump versions.
	patch := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 1, "stage": "applied",
	})
	requireStatus(t, patch, http.StatusOK)
	app = decodeBody[Application](t, patch)
	if app.Version != 2 || app.Stage != "applied" || app.AppliedAt == nil {
		t.Fatalf("unexpected applied patch: %+v", app)
	}
	repeat := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 1, "stage": "applied",
	})
	requireStatus(t, repeat, http.StatusOK)
	again := decodeBody[Application](t, repeat)
	if again.Version != 2 || again.Stage != "applied" {
		t.Fatalf("idempotent stage retry changed application: %+v", again)
	}
	eventsRec = env.do(&alice, http.MethodGet, "/v1/me/applications/"+app.ID+"/events", nil)
	requireStatus(t, eventsRec, http.StatusOK)
	eventsPage = decodeBody[ListResponse[ApplicationEvent]](t, eventsRec)
	if eventsPage.Total != 2 || eventsPage.Items[0].Kind != "stage_changed" ||
		eventsPage.Items[0].FromStage == nil || *eventsPage.Items[0].FromStage != "saved" ||
		eventsPage.Items[0].ToStage == nil || *eventsPage.Items[0].ToStage != "applied" {
		t.Fatalf("unexpected timeline after stage change: %+v", eventsPage)
	}
	requireError(t, env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 1, "stage": "interview",
	}), http.StatusConflict)

	// Note update and follow-up change append events and move the single pending reminder.
	noteRec := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 2, "note": "recruiter screen booked",
	})
	requireStatus(t, noteRec, http.StatusOK)
	app = decodeBody[Application](t, noteRec)
	if app.Version != 3 || app.Note == nil || *app.Note != "recruiter screen booked" {
		t.Fatalf("unexpected note patch: %+v", app)
	}
	followRec := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 3, "next_follow_up_at": "2026-12-28T09:00:00Z",
	})
	requireStatus(t, followRec, http.StatusOK)
	app = decodeBody[Application](t, followRec)
	if app.Version != 4 || app.NextFollowUpAt == nil {
		t.Fatalf("unexpected follow-up patch: %+v", app)
	}
	var pending int
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder' AND status = 'pending'`,
		alice.ID).Scan(&pending); err != nil || pending != 1 {
		t.Fatalf("pending reminders = %d err=%v, want 1", pending, err)
	}
	var latestScheduled time.Time
	if err := env.db.QueryRow(`
		SELECT scheduled_at FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder' AND status = 'pending'`,
		alice.ID).Scan(&latestScheduled); err != nil {
		t.Fatalf("query latest reminder: %v", err)
	}
	if !latestScheduled.UTC().Equal(time.Date(2026, 12, 28, 9, 0, 0, 0, time.UTC)) {
		t.Fatalf("rescheduled reminder = %s", latestScheduled)
	}

	// Terminal stages cancel the pending reminder; moving back reschedules it.
	rejectRec := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 4, "stage": "rejected",
	})
	requireStatus(t, rejectRec, http.StatusOK)
	app = decodeBody[Application](t, rejectRec)
	if n := applicationReminderCount(t, env, alice.ID, "pending"); n != 0 {
		t.Fatalf("rejected stage left %d pending reminders", n)
	}
	reapply := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 5, "stage": "applied",
	})
	requireStatus(t, reapply, http.StatusOK)
	app = decodeBody[Application](t, reapply)
	if n := applicationReminderCount(t, env, alice.ID, "pending"); n != 1 {
		t.Fatalf("reapplied stage pending reminders = %d, want 1", n)
	}

	// Suppressed addresses never get reminders; removing suppression allows a new schedule.
	if _, err := env.db.Exec(`
		INSERT INTO app.email_suppression (email, reason, source)
		VALUES (lower($1), 'unsubscribe', 'test')`, alice.Email); err != nil {
		t.Fatalf("insert suppression: %v", err)
	}
	suppressedRec := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 6, "note": "suppressed",
	})
	requireStatus(t, suppressedRec, http.StatusOK)
	app = decodeBody[Application](t, suppressedRec)
	if n := applicationReminderCount(t, env, alice.ID, "pending"); n != 0 {
		t.Fatalf("suppressed address left %d pending reminders", n)
	}
	if _, err := env.db.Exec(`DELETE FROM app.email_suppression WHERE email = lower($1)`, alice.Email); err != nil {
		t.Fatalf("delete suppression: %v", err)
	}
	resumeRec := env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 7, "next_follow_up_at": "2026-12-30T09:00:00Z",
	})
	requireStatus(t, resumeRec, http.StatusOK)
	app = decodeBody[Application](t, resumeRec)
	if n := applicationReminderCount(t, env, alice.ID, "pending"); n != 1 {
		t.Fatalf("updated follow-up pending reminders = %d, want 1", n)
	}

	// Cross-user isolation for timeline, artifacts, updates, and deletes.
	requireError(t, env.do(&bob, http.MethodGet, "/v1/me/applications/"+app.ID+"/events", nil), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version": 1, "note": "steal",
	}), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodDelete, "/v1/me/applications/"+app.ID, nil), http.StatusNotFound)

	resumeID := insertTailoredResume(t, env, alice.ID, "Alice Tailored")
	coverID := insertCoverLetter(t, env, alice.ID, "Alice Cover")
	requireStatus(t, env.do(&alice, http.MethodPatch, "/v1/me/applications/"+app.ID, map[string]any{
		"version":            8,
		"tailored_resume_id": resumeID,
		"cover_letter_id":    coverID,
	}), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/tailored-resumes/"+resumeID, nil), http.StatusOK)
	requireStatus(t, env.do(&alice, http.MethodGet, "/v1/me/cover-letters/"+coverID, nil), http.StatusOK)
	requireError(t, env.do(&bob, http.MethodGet, "/v1/me/tailored-resumes/"+resumeID, nil), http.StatusNotFound)
	requireError(t, env.do(&bob, http.MethodGet, "/v1/me/cover-letters/"+coverID, nil), http.StatusNotFound)

	// Export includes tracker data, timeline history, and cover letters without Bob's data.
	exportRec := env.do(&alice, http.MethodGet, "/v1/me/export", nil)
	requireStatus(t, exportRec, http.StatusOK)
	exported := decodeBody[ExportResponse](t, exportRec)
	if len(exported.SavedJobs) != 1 || len(exported.Applications) != 1 ||
		len(exported.ApplicationEvents) < 6 || len(exported.TailoredResumes) != 1 ||
		len(exported.CoverLetters) != 1 || !exported.Preferences.EmailReminders {
		t.Fatalf("unexpected tracker export: %+v", exported)
	}
	rawExport := exportRec.Body.String()
	for _, forbidden := range []string{bob.Email, "bob-saved-note"} {
		if strings.Contains(rawExport, forbidden) {
			t.Fatalf("export leaked %q", forbidden)
		}
	}
	bobExport := env.do(&bob, http.MethodGet, "/v1/me/export", nil)
	requireStatus(t, bobExport, http.StatusOK)
	bobData := decodeBody[ExportResponse](t, bobExport)
	if len(bobData.SavedJobs) != 1 || len(bobData.Applications) != 0 ||
		len(bobData.ApplicationEvents) != 0 || len(bobData.CoverLetters) != 0 {
		t.Fatalf("unexpected bob export: %+v", bobData)
	}

	// Deleting one application cascades its timeline and cancels pending reminders.
	requireStatus(t, env.do(&alice, http.MethodDelete, "/v1/me/applications/"+app.ID, nil), http.StatusNoContent)
	requireError(t, env.do(&alice, http.MethodGet, "/v1/me/applications/"+app.ID+"/events", nil), http.StatusNotFound)
	var eventCount, reminderCount int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.application_event WHERE application_id = $1::uuid`, app.ID).Scan(&eventCount); err != nil || eventCount != 0 {
		t.Fatalf("application events after delete = %d err=%v", eventCount, err)
	}
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder' AND status = 'pending'`,
		alice.ID).Scan(&reminderCount); err != nil || reminderCount != 0 {
		t.Fatalf("pending reminders after delete = %d err=%v", reminderCount, err)
	}

	// Account deletion removes tracker data immediately and leaves other users intact.
	second := env.do(&alice, http.MethodPost, "/v1/me/applications", map[string]any{
		"job_key": 9, "next_follow_up_at": "2026-12-31T09:00:00Z",
	})
	requireStatus(t, second, http.StatusCreated)
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/auth/account/delete", nil), http.StatusAccepted)
	var aliceSaved, aliceApps, aliceEvents, bobSaved int
	if err := env.db.QueryRow(`SELECT count(*) FROM app.saved_job WHERE user_id = $1::uuid`, alice.ID).Scan(&aliceSaved); err != nil || aliceSaved != 0 {
		t.Fatalf("alice saved jobs after delete = %d err=%v", aliceSaved, err)
	}
	if err := env.db.QueryRow(`SELECT count(*) FROM app.application WHERE user_id = $1::uuid`, alice.ID).Scan(&aliceApps); err != nil || aliceApps != 0 {
		t.Fatalf("alice applications after delete = %d err=%v", aliceApps, err)
	}
	if err := env.db.QueryRow(`SELECT count(*) FROM app.application_event WHERE user_id = $1::uuid`, alice.ID).Scan(&aliceEvents); err != nil || aliceEvents != 0 {
		t.Fatalf("alice events after delete = %d err=%v", aliceEvents, err)
	}
	if err := env.db.QueryRow(`SELECT count(*) FROM app.saved_job WHERE user_id = $1::uuid`, bob.ID).Scan(&bobSaved); err != nil || bobSaved != 1 {
		t.Fatalf("bob saved jobs after alice delete = %d err=%v", bobSaved, err)
	}
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder' AND status = 'pending'`,
		alice.ID).Scan(&reminderCount); err != nil || reminderCount != 0 {
		t.Fatalf("alice pending reminders after delete = %d err=%v", reminderCount, err)
	}
	env.assertLogsSafe(t, alice.Email, bob.Email, "alice-saved-note", "bob-saved-note",
		"alice-app-note", "recruiter screen booked", alice.SessionToken, bob.SessionToken)
}

func applicationReminderCount(t *testing.T, env *testEnv, userID, status string) int {
	t.Helper()
	query := `SELECT count(*) FROM app.email_outbox
		WHERE user_id = $1::uuid AND template = 'application_reminder'`
	args := []any{userID}
	if status != "" {
		query += ` AND status = $2`
		args = append(args, status)
	}
	var n int
	if err := env.db.QueryRow(query, args...).Scan(&n); err != nil {
		t.Fatalf("count reminders: %v", err)
	}
	return n
}

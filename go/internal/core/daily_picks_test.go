package core

import (
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"
)

const testPickDate = "2026-12-19"

func insertDailyPick(
	t *testing.T,
	env *testEnv,
	userID string,
	jobKey int64,
	pickDate string,
	rank int,
	status string,
	expiresAt time.Time,
	options ...func(*dailyPickSeed),
) string {
	t.Helper()
	seed := dailyPickSeed{
		reason:      "Skills: sql, python; Role: Data Analyst",
		skills:      []string{"sql", "python"},
		details:     `{"skills":["sql","python"],"role":"Data Analyst","location":"Jakarta","level":"mid"}`,
		snapshot:    fmt.Sprintf(`{"job_key":%d,"slug":"role-%d","title":"Data Analyst","company":"Example %d","location":"Jakarta"}`, jobKey, jobKey, jobKey),
		expiresAt:   expiresAt,
		dismissedAt: nil,
	}
	for _, opt := range options {
		opt(&seed)
	}
	var id string
	var viewedAt, dismissedAt any
	if seed.viewedAt != nil {
		viewedAt = *seed.viewedAt
	}
	if seed.dismissedAt != nil {
		dismissedAt = *seed.dismissedAt
	}
	if err := env.db.QueryRow(`
		INSERT INTO app.daily_pick (
			user_id, job_key, pick_date, rank, score, reason, matched_skills,
			reason_details, status, dismissed_reason, job_snapshot,
			viewed_at, dismissed_at, expires_at
		)
		VALUES (
			$1::uuid, $2, $3::date, $4, 0.8123, $5,
			ARRAY(SELECT jsonb_array_elements_text($6::jsonb)),
			$7::jsonb, $8, $9, $10::jsonb, $11::timestamptz, $12::timestamptz,
			$13::timestamptz
		)
		RETURNING id::text`,
		userID, jobKey, pickDate, rank, seed.reason,
		jsonList(seed.skills), seed.details, status, seed.dismissedReason,
		seed.snapshot, viewedAt, dismissedAt, seed.expiresAt.UTC(),
	).Scan(&id); err != nil {
		t.Fatalf("insert daily_pick: %v", err)
	}
	return id
}

type dailyPickSeed struct {
	reason          string
	skills          []string
	details         string
	snapshot        string
	expiresAt       time.Time
	dismissedReason *string
	viewedAt        *time.Time
	dismissedAt     *time.Time
}

func TestDailyPicksFeedReviewDismissSaveAndIsolation(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice-picks@example.test")
	bob := env.createUser("bob-picks@example.test")
	now := env.clock.now
	future := now.Add(7 * 24 * time.Hour)
	expired := now.Add(-time.Minute)

	newID := insertDailyPick(t, env, alice.ID, 7, testPickDate, 1, "new", future)
	viewedID := insertDailyPick(t, env, alice.ID, 8, testPickDate, 2, "viewed", future, func(s *dailyPickSeed) {
		viewedAt := now.Add(-time.Hour)
		s.viewedAt = &viewedAt
	})
	expiredID := insertDailyPick(t, env, alice.ID, 9, testPickDate, 3, "new", expired)
	dismissedReason := "wrong_role"
	dismissedID := insertDailyPick(t, env, alice.ID, 10, testPickDate, 4, "dismissed", future, func(s *dailyPickSeed) {
		dismissedAt := now.Add(-30 * time.Minute)
		s.dismissedReason = &dismissedReason
		s.dismissedAt = &dismissedAt
	})
	_ = expiredID
	_ = dismissedID
	yesterdayID := insertDailyPick(t, env, alice.ID, 11, "2026-12-18", 1, "new", future)
	_ = yesterdayID
	// Bob's own pick must never leak into Alice's feed.
	insertDailyPick(t, env, bob.ID, 12, testPickDate, 1, "new", future)

	rec := env.do(&alice, http.MethodGet, "/v1/me/daily-picks", nil)
	requireStatus(t, rec, http.StatusOK)
	// Score is internal and must not be exposed as an opaque percentage.
	if strings.Contains(rec.Body.String(), `"score"`) {
		t.Fatalf("feed leaked score field: %s", rec.Body.String())
	}
	feed := decodeBody[DailyPicksFeed](t, rec)
	if feed.PickDate != testPickDate || feed.Timezone != "Asia/Jakarta" {
		t.Fatalf("unexpected feed date/timezone: %+v", feed)
	}
	if feed.Total != 2 || len(feed.Items) != 2 || feed.UnreviewedCount != 1 || feed.Reviewed {
		t.Fatalf("unexpected feed counts: %+v", feed)
	}
	got := feed.Items[0]
	if got.ID != newID || got.JobKey != 7 || got.Rank != 1 || len(got.MatchedSkills) != 2 ||
		got.Why.Role == nil || *got.Why.Role != "Data Analyst" || got.Why.Location == nil ||
		*got.Why.Location != "Jakarta" || got.Why.Level == nil || *got.Why.Level != "mid" ||
		!got.ExpiresAt.Equal(future) {
		t.Fatalf("unexpected pick payload: %+v", got)
	}
	if !strings.Contains(got.Reason, "Data Analyst") {
		t.Fatalf("unexpected reason: %q", got.Reason)
	}

	// Bob sees only his own pick and cannot mutate Alice's pick.
	bobFeed := decodeBody[DailyPicksFeed](t, env.do(&bob, http.MethodGet, "/v1/me/daily-picks", nil))
	if bobFeed.Total != 1 || bobFeed.Items[0].JobKey != 12 {
		t.Fatalf("bob feed leaked or missing: %+v", bobFeed)
	}
	for _, path := range []string{
		"/v1/me/daily-picks/" + newID + "/viewed",
		"/v1/me/daily-picks/" + newID + "/save",
	} {
		requireError(t, env.do(&bob, http.MethodPost, path, nil), http.StatusNotFound)
	}
	requireError(t, env.do(&bob, http.MethodPost, "/v1/me/daily-picks/"+newID+"/dismiss", map[string]any{"reason": "not_relevant"}), http.StatusNotFound)

	// Mark one pick viewed, then review all remaining new picks.
	viewed := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+newID+"/viewed", nil)
	requireStatus(t, viewed, http.StatusOK)
	pick := decodeBody[DailyPick](t, viewed)
	if pick.Status != "viewed" || pick.ViewedAt == nil {
		t.Fatalf("unexpected viewed pick: %+v", pick)
	}
	// Repeated/other viewed id is idempotent.
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+newID+"/viewed", nil), http.StatusOK)

	// Seed one more new pick so bulk review has work.
	extraID := insertDailyPick(t, env, alice.ID, 13, testPickDate, 5, "new", future)
	reviewedRec := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/review", nil)
	requireStatus(t, reviewedRec, http.StatusOK)
	reviewedFeed := decodeBody[DailyPicksFeed](t, reviewedRec)
	if reviewedFeed.UnreviewedCount != 0 || !reviewedFeed.Reviewed {
		t.Fatalf("bulk review did not clear unreviewed: %+v", reviewedFeed)
	}
	for _, item := range reviewedFeed.Items {
		if item.Status == "new" || item.ViewedAt == nil {
			t.Fatalf("unreviewed item left after bulk review: %+v", item)
		}
	}

	// Dismiss validates reason chips, hides the job, and persists reason fields.
	bad := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+extraID+"/dismiss", map[string]any{"reason": "boring"})
	requireError(t, bad, http.StatusBadRequest)
	dismissedRec := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+extraID+"/dismiss", map[string]any{"reason": "not_relevant"})
	requireStatus(t, dismissedRec, http.StatusOK)
	dismissedPick := decodeBody[DailyPick](t, dismissedRec)
	if dismissedPick.Status != "dismissed" || dismissedPick.DismissedReason == nil ||
		*dismissedPick.DismissedReason != "not_relevant" || dismissedPick.DismissedAt == nil {
		t.Fatalf("unexpected dismissed pick: %+v", dismissedPick)
	}
	afterDismiss := decodeBody[DailyPicksFeed](t, env.do(&alice, http.MethodGet, "/v1/me/daily-picks", nil))
	if afterDismiss.Total != 2 {
		t.Fatalf("dismissed pick still visible: %+v", afterDismiss)
	}
	for _, item := range afterDismiss.Items {
		if item.JobKey == 13 {
			t.Fatalf("dismissed job visible in feed: %+v", item)
		}
	}
	// Expired and previously dismissed rows stay hidden.
	for _, item := range afterDismiss.Items {
		if item.JobKey == 9 || item.JobKey == 10 {
			t.Fatalf("hidden pick visible: %+v", item)
		}
	}

	// Save upserts a saved job and marks the pick saved.
	savedRec := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+viewedID+"/save", nil)
	requireStatus(t, savedRec, http.StatusOK)
	savedPick := decodeBody[DailyPick](t, savedRec)
	if savedPick.Status != "saved" {
		t.Fatalf("unexpected saved status: %q", savedPick.Status)
	}
	var savedCount int
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.saved_job
		WHERE user_id = $1::uuid AND job_key = 8
		  AND job_snapshot->>'slug' = 'role-8'`, alice.ID).Scan(&savedCount); err != nil || savedCount != 1 {
		t.Fatalf("saved_job count=%d err=%v", savedCount, err)
	}
	requireStatus(t, env.do(&alice, http.MethodPost, "/v1/me/daily-picks/"+viewedID+"/save", nil), http.StatusOK)
	if err := env.db.QueryRow(`
		SELECT count(*) FROM app.saved_job WHERE user_id = $1::uuid AND job_key = 8`,
		alice.ID).Scan(&savedCount); err != nil || savedCount != 1 {
		t.Fatalf("duplicate saved_job count=%d err=%v", savedCount, err)
	}

	// Yesterday feed returns yesterday's picks only.
	yRec := env.do(&alice, http.MethodGet, "/v1/me/daily-picks/yesterday", nil)
	requireStatus(t, yRec, http.StatusOK)
	yFeed := decodeBody[DailyPicksFeed](t, yRec)
	if yFeed.PickDate != "2026-12-18" || yFeed.Total != 1 || yFeed.Items[0].JobKey != 11 {
		t.Fatalf("unexpected yesterday feed: %+v", yFeed)
	}
	if !strings.Contains(env.logs.String(), "daily picks") && strings.Contains(env.logs.String(), alice.Email) {
		t.Fatalf("logs leaked email: %s", env.logs.String())
	}
	env.assertLogsSafe(t, alice.Email, bob.Email)
}

func TestDailyPicksUsesWIBDateAndExpiryFilter(t *testing.T) {
	lateUTC := time.Date(2026, 12, 19, 17, 30, 0, 0, time.UTC) // 2026-12-20 00:30 WIB
	env := newTestEnv(t, func(o *testOptions) { o.clock.now = lateUTC })
	alice := env.createUser("alice-wib@example.test")
	// 2026-12-19 is yesterday in WIB at this instant; 2026-12-20 is today.
	insertDailyPick(t, env, alice.ID, 20, "2026-12-20", 1, "new", lateUTC.Add(time.Hour))
	insertDailyPick(t, env, alice.ID, 21, "2026-12-19", 1, "new", lateUTC.Add(time.Hour))
	// Expires exactly at now is expired (strict > filter).
	insertDailyPick(t, env, alice.ID, 22, "2026-12-20", 2, "new", lateUTC)

	today := decodeBody[DailyPicksFeed](t, env.do(&alice, http.MethodGet, "/v1/me/daily-picks", nil))
	if today.PickDate != "2026-12-20" || today.Total != 1 || today.Items[0].JobKey != 20 {
		t.Fatalf("unexpected WIB today feed: %+v", today)
	}
	yesterday := decodeBody[DailyPicksFeed](t, env.do(&alice, http.MethodGet, "/v1/me/daily-picks/yesterday", nil))
	if yesterday.PickDate != "2026-12-19" || yesterday.Total != 1 || yesterday.Items[0].JobKey != 21 {
		t.Fatalf("unexpected WIB yesterday feed: %+v", yesterday)
	}
}

func TestDailyPicksRouteRequirements(t *testing.T) {
	env := newTestEnv(t)
	alice := env.createUser("alice-picks-auth@example.test")
	unauth := env.request(nil, http.MethodGet, "/v1/me/daily-picks", nil, false)
	if unauth.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated feed status = %d", unauth.Code)
	}
	badID := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/not-a-uuid/viewed", nil)
	requireError(t, badID, http.StatusBadRequest)
	missing := env.do(&alice, http.MethodPost, "/v1/me/daily-picks/00000000-0000-4000-8000-000000000099/viewed", nil)
	requireError(t, missing, http.StatusNotFound)
	missingDismiss := env.do(&alice, http.MethodPost,
		"/v1/me/daily-picks/00000000-0000-4000-8000-000000000099/dismiss",
		map[string]any{"reason": "other"})
	requireError(t, missingDismiss, http.StatusNotFound)
	invalidBody := env.do(&alice, http.MethodPost,
		"/v1/me/daily-picks/00000000-0000-4000-8000-000000000099/dismiss",
		map[string]any{"reason": "other", "extra": true})
	requireError(t, invalidBody, http.StatusBadRequest)
}

package jobs

import (
	"strings"
	"testing"
	"time"
)

func TestThresholdMet(t *testing.T) {
	now := time.Date(2026, 12, 19, 9, 0, 0, 0, time.UTC)
	fresh := now.Add(-24 * time.Hour)
	old := now.Add(-4 * 24 * time.Hour)
	cases := []struct {
		name   string
		count  int
		ref    *time.Time
		expect bool
	}{
		{"two fresh reports", 2, &fresh, true},
		{"one old report", 1, &old, true},
		{"one fresh report", 1, &fresh, false},
		{"no reports", 0, &old, false},
		{"never verified", 1, nil, true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ThresholdMet(tc.count, tc.ref, now); got != tc.expect {
				t.Fatalf("ThresholdMet = %v, want %v", got, tc.expect)
			}
		})
	}
}

func TestHashReporterIsOpaque(t *testing.T) {
	h1 := HashReporter("user@example.com")
	h2 := HashReporter("user@example.com")
	if h1 != h2 || len(h1) != 64 {
		t.Fatalf("unexpected hash %q / %q", h1, h2)
	}
	if strings.Contains(h1, "example.com") {
		t.Fatalf("hash leaked raw identity: %q", h1)
	}
	t.Setenv("LOKER_REPORT_HASH_SALT", "other-salt")
	if HashReporter("user@example.com") == h1 {
		t.Fatal("salt did not change reporter hash")
	}
}

func TestNormalizeReportReason(t *testing.T) {
	if got := NormalizeReportReason("closed"); got != "closed" {
		t.Fatalf("NormalizeReportReason(closed) = %v", got)
	}
	if got := NormalizeReportReason("call me at 0812"); got != nil {
		t.Fatalf("unexpected free-text reason stored: %v", got)
	}
}

func TestJobRowLastCheckedFallback(t *testing.T) {
	now := time.Now()
	r := JobRow{LastSeen: &now}
	if r.LastChecked() == nil || !r.LastChecked().Equal(now) {
		t.Fatal("expected fallback to last_seen")
	}
	r.LastVerifiedAt = &now
	if r.LastChecked() == nil || !r.LastChecked().Equal(now) {
		t.Fatal("expected last_verified_at preference")
	}
}

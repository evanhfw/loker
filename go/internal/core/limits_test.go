package core

import (
	"testing"
	"time"
)

func TestLimiterActionsAndWindowReset(t *testing.T) {
	limiter := NewLimiter(Limits{
		Window:        time.Minute,
		CVUploadLimit: 2,
		TailorLimit:   1,
		ReportLimit:   1,
	})
	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)
	if !limiter.Allow("user-1", actionCVUpload, now) || !limiter.Allow("user-1", actionCVUpload, now) {
		t.Fatal("first two CV uploads should be allowed")
	}
	if limiter.Allow("user-1", actionCVUpload, now) {
		t.Fatal("third CV upload in the window should be limited")
	}
	if !limiter.Allow("user-2", actionCVUpload, now) {
		t.Fatal("limits must be per user")
	}
	if !limiter.AllowTailor("user-1", now) {
		t.Fatal("first tailor action should be allowed")
	}
	if limiter.AllowTailor("user-1", now) {
		t.Fatal("second tailor action in the window should be limited")
	}
	if !limiter.Allow("user-1", actionReport, now) || limiter.Allow("user-1", actionReport, now) {
		t.Fatal("report limit hook should enforce one per window")
	}
	if !limiter.AllowParse("user-1", now) || !limiter.AllowChat("user-1", now) {
		t.Fatal("parse/chat limits should allow first action")
	}
	if !limiter.AllowCoverLetter("user-1", now) {
		t.Fatal("first cover letter action should be allowed")
	}
	chatLimiter := NewLimiter(Limits{Window: time.Minute, BankProfileChatLimit: 1})
	if !chatLimiter.Allow("user-1", actionBankProfileChat, now) ||
		chatLimiter.Allow("user-1", actionBankProfileChat, now) {
		t.Fatal("bank profile chat limit should enforce one per window")
	}
	later := now.Add(2 * time.Minute)
	if !limiter.Allow("user-1", actionCVUpload, later) {
		t.Fatal("new window should allow CV upload again")
	}
	if limiter.Allow("", actionCVUpload, later) {
		t.Fatal("empty user must never be allowed")
	}
	if limiter.Allow("user-1", "unknown", later) {
		t.Fatal("unknown action must not be allowed")
	}
	if limiter.RetryAfter() != 60 {
		t.Fatalf("RetryAfter = %d, want 60", limiter.RetryAfter())
	}
}

func TestLoadLimitsDefaultsAndOverrides(t *testing.T) {
	t.Setenv("CORE_RATE_WINDOW_SECONDS", "")
	t.Setenv("CV_UPLOAD_LIMIT", "")
	t.Setenv("CV_PARSE_LIMIT", "")
	t.Setenv("TAILOR_LIMIT", "")
	t.Setenv("COVER_LETTER_LIMIT", "")
	t.Setenv("CHAT_LIMIT", "")
	t.Setenv("REPORT_LIMIT", "")
	t.Setenv("CV_ACTIVE_QUOTA", "")
	t.Setenv("BANK_PROFILE_CHAT_LIMIT", "")
	defaults := LoadLimits()
	if defaults.Window != time.Hour || defaults.CVUploadLimit != 10 ||
		defaults.CVParseLimit != 10 || defaults.TailorLimit != 20 ||
		defaults.CoverLetterLimit != 20 ||
		defaults.ChatLimit != 60 || defaults.ReportLimit != 20 ||
		defaults.CVActiveQuota != 20 || defaults.BankProfileChatLimit != 30 {
		t.Fatalf("unexpected default limits: %+v", defaults)
	}
	t.Setenv("CORE_RATE_WINDOW_SECONDS", "120")
	t.Setenv("CV_UPLOAD_LIMIT", "3")
	t.Setenv("CV_PARSE_LIMIT", "7")
	t.Setenv("TAILOR_LIMIT", "4")
	t.Setenv("COVER_LETTER_LIMIT", "9")
	t.Setenv("CHAT_LIMIT", "8")
	t.Setenv("REPORT_LIMIT", "5")
	t.Setenv("CV_ACTIVE_QUOTA", "6")
	t.Setenv("BANK_PROFILE_CHAT_LIMIT", "7")
	overridden := LoadLimits()
	if overridden.Window != 2*time.Minute || overridden.CVUploadLimit != 3 ||
		overridden.CVParseLimit != 7 || overridden.TailorLimit != 4 ||
		overridden.CoverLetterLimit != 9 ||
		overridden.ChatLimit != 8 || overridden.ReportLimit != 5 ||
		overridden.CVActiveQuota != 6 || overridden.BankProfileChatLimit != 7 {
		t.Fatalf("unexpected overridden limits: %+v", overridden)
	}
}

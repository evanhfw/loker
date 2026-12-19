package core

import (
	"os"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	actionCVUpload        = "cv_upload"
	actionCVParse         = "cv_parse"
	actionTailor          = "tailor"
	actionCoverLetter     = "cover_letter"
	actionChat            = "chat"
	actionReport          = "report"
	actionBankProfileChat = "bank_profile_chat"
)

// Limits controls per-user rate limits and CV quota.
type Limits struct {
	Window               time.Duration
	CVUploadLimit        int
	CVParseLimit         int
	TailorLimit          int
	CoverLetterLimit     int
	ChatLimit            int
	TailorDailyLimit     int
	TailorDailyWindow    time.Duration
	TailorGlobalDailyCap int
	ReportLimit          int
	CVActiveQuota        int
	BankProfileChatLimit int
}

// DefaultLimits returns the built-in limits (one-hour window; tailor quota is
// 5 tailored resumes per rolling 24h per user).
func DefaultLimits() Limits {
	return Limits{
		Window:               time.Hour,
		CVUploadLimit:        10,
		CVParseLimit:         10,
		TailorLimit:          20,
		CoverLetterLimit:     20,
		ChatLimit:            60,
		TailorDailyLimit:     5,
		TailorDailyWindow:    24 * time.Hour,
		TailorGlobalDailyCap: 0,
		ReportLimit:          20,
		CVActiveQuota:        20,
		BankProfileChatLimit: 30,
	}
}

// LoadLimits reads optional environment overrides and applies defaults.
func LoadLimits() Limits {
	limits := DefaultLimits()
	if raw := strings.TrimSpace(os.Getenv("CORE_RATE_WINDOW_SECONDS")); raw != "" {
		if seconds, err := strconv.Atoi(raw); err == nil && seconds > 0 {
			limits.Window = time.Duration(seconds) * time.Second
		}
	}
	if raw := strings.TrimSpace(os.Getenv("CV_UPLOAD_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.CVUploadLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("CV_PARSE_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.CVParseLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("TAILOR_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.TailorLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("COVER_LETTER_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.CoverLetterLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("CHAT_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.ChatLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("TAILOR_DAILY_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.TailorDailyLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("TAILOR_DAILY_WINDOW_SECONDS")); raw != "" {
		if seconds, err := strconv.Atoi(raw); err == nil && seconds > 0 {
			limits.TailorDailyWindow = time.Duration(seconds) * time.Second
		}
	}
	if raw := strings.TrimSpace(os.Getenv("TAILOR_GLOBAL_DAILY_CAP")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n >= 0 {
			limits.TailorGlobalDailyCap = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("REPORT_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.ReportLimit = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("CV_ACTIVE_QUOTA")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.CVActiveQuota = n
		}
	}
	if raw := strings.TrimSpace(os.Getenv("BANK_PROFILE_CHAT_LIMIT")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil && n > 0 {
			limits.BankProfileChatLimit = n
		}
	}
	return limits
}

func (l Limits) withDefaults() Limits {
	defaults := DefaultLimits()
	if l.Window <= 0 {
		l.Window = defaults.Window
	}
	if l.CVUploadLimit <= 0 {
		l.CVUploadLimit = defaults.CVUploadLimit
	}
	if l.CVParseLimit <= 0 {
		l.CVParseLimit = defaults.CVParseLimit
	}
	if l.TailorLimit <= 0 {
		l.TailorLimit = defaults.TailorLimit
	}
	if l.CoverLetterLimit <= 0 {
		l.CoverLetterLimit = defaults.CoverLetterLimit
	}
	if l.ChatLimit <= 0 {
		l.ChatLimit = defaults.ChatLimit
	}
	if l.TailorDailyLimit <= 0 {
		l.TailorDailyLimit = defaults.TailorDailyLimit
	}
	if l.TailorDailyWindow <= 0 {
		l.TailorDailyWindow = defaults.TailorDailyWindow
	}
	if l.TailorGlobalDailyCap < 0 {
		l.TailorGlobalDailyCap = 0
	}
	if l.ReportLimit <= 0 {
		l.ReportLimit = defaults.ReportLimit
	}
	if l.CVActiveQuota <= 0 {
		l.CVActiveQuota = defaults.CVActiveQuota
	}
	if l.BankProfileChatLimit <= 0 {
		l.BankProfileChatLimit = defaults.BankProfileChatLimit
	}
	return l
}

type limitBucket struct {
	count int
	reset time.Time
}

// Limiter is a fixed-window in-memory per-user limiter.
// shortcut: per-process counters; replace with shared storage before running multiple API replicas.
type Limiter struct {
	mu      sync.Mutex
	window  time.Duration
	limits  map[string]int
	buckets map[string]*limitBucket
}

// NewLimiter builds a limiter from Limits.
func NewLimiter(limits Limits) *Limiter {
	limits = limits.withDefaults()
	return &Limiter{
		window: limits.Window,
		limits: map[string]int{
			actionCVUpload:        limits.CVUploadLimit,
			actionCVParse:         limits.CVParseLimit,
			actionTailor:          limits.TailorLimit,
			actionCoverLetter:     limits.CoverLetterLimit,
			actionChat:            limits.ChatLimit,
			actionReport:          limits.ReportLimit,
			actionBankProfileChat: limits.BankProfileChatLimit,
		},
		buckets: make(map[string]*limitBucket),
	}
}

// Allow checks and consumes one unit for user/action.
func (l *Limiter) Allow(userID, action string, now time.Time) bool {
	limit := l.limits[action]
	if limit <= 0 || userID == "" {
		return false
	}
	key := userID + ":" + action
	l.mu.Lock()
	defer l.mu.Unlock()
	for k, b := range l.buckets {
		if !b.reset.After(now) {
			delete(l.buckets, k)
		}
	}
	b, ok := l.buckets[key]
	if !ok || !b.reset.After(now) {
		b = &limitBucket{reset: now.Add(l.window)}
		l.buckets[key] = b
	}
	if b.count >= limit {
		return false
	}
	b.count++
	return true
}

// RetryAfter returns the configured window in seconds for Retry-After headers.
func (l *Limiter) RetryAfter() int {
	seconds := int(l.window / time.Second)
	if seconds < 1 {
		seconds = 1
	}
	return seconds
}

// AllowTailor is the hook used by tailoring endpoints (wired with the AI workflow issue).
func (l *Limiter) AllowTailor(userID string, now time.Time) bool {
	return l.Allow(userID, actionTailor, now)
}

// AllowCoverLetter is the hook used by cover letter generation/regeneration routes.
func (l *Limiter) AllowCoverLetter(userID string, now time.Time) bool {
	return l.Allow(userID, actionCoverLetter, now)
}

// AllowParse is the hook used by CV parse enqueue/upload routes.
func (l *Limiter) AllowParse(userID string, now time.Time) bool {
	return l.Allow(userID, actionCVParse, now)
}

// AllowChat is the hook used by AI chat routes (wired with the AI workflow issue).
func (l *Limiter) AllowChat(userID string, now time.Time) bool {
	return l.Allow(userID, actionChat, now)
}

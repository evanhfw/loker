package telemetry

import (
	"log/slog"
	"regexp"
	"strings"
)

// Redaction patterns shared conceptually with the Python AI service and the
// web/app telemetry helpers. Logs/traces must never contain emails, tokens,
// cookies, prompts, CV content, or raw request bodies.
var (
	redactEmailRE = regexp.MustCompile(`[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}`)
	redactAuthRE  = regexp.MustCompile(`(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}`)
	redactTokenRE = regexp.MustCompile(`\b(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{10,}|xox[baprs]-[A-Za-z0-9-]{10,})\b`)
	redactJWTRE   = regexp.MustCompile(`\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b`)
	redactKVRE    = regexp.MustCompile(`(?i)\b(password|passwd|secret|token|api[_-]?key|authorization|cookie)=([^&\s]+)`)
)

const redacted = "[redacted]"

// Redact removes common PII and credential forms from free-form text.
func Redact(value string) string {
	if value == "" {
		return value
	}
	out := redactEmailRE.ReplaceAllString(value, "[email]")
	out = redactAuthRE.ReplaceAllString(out, "$1 "+redacted)
	out = redactTokenRE.ReplaceAllString(out, redacted)
	out = redactJWTRE.ReplaceAllString(out, redacted)
	out = redactKVRE.ReplaceAllString(out, "$1="+redacted)
	return out
}

// SensitiveLogKey reports whether a structured log key may carry PII or secrets.
func SensitiveLogKey(key string) bool {
	normalized := strings.ToLower(strings.TrimSpace(key))
	for _, part := range []string{
		"email", "phone", "token", "secret", "password", "passwd", "authorization",
		"cookie", "prompt", "cv_text", "cv_content", "resume_text", "payload", "body",
		"dsn", "object_key", "file_name", "snippet", "response",
	} {
		if strings.Contains(normalized, part) {
			return true
		}
	}
	return false
}

func redactAttr(attr slog.Attr) (slog.Attr, bool) {
	if SensitiveLogKey(attr.Key) {
		return slog.Attr{}, false
	}
	value := attr.Value.Resolve()
	if value.Kind() == slog.KindString {
		return slog.String(attr.Key, Redact(value.String())), true
	}
	if value.Kind() == slog.KindGroup {
		group := make([]slog.Attr, 0, len(value.Group()))
		for _, item := range value.Group() {
			if safe, ok := redactAttr(item); ok {
				group = append(group, safe)
			}
		}
		return slog.Attr{Key: attr.Key, Value: slog.GroupValue(group...)}, true
	}
	return attr, true
}

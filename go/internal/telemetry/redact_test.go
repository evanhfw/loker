package telemetry

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestRedactAndLoggerSanitizePII(t *testing.T) {
	email := "alice" + "@" + "example.test"
	token := strings.Join([]string{"sk", strings.Repeat("a", 24)}, "-")
	if got := Redact("contact " + email); strings.Contains(got, email) || !strings.Contains(got, "[email]") {
		t.Fatalf("email not redacted: %q", got)
	}
	if got := Redact("Authorization: Bearer topsecretvalue"); strings.Contains(got, "topsecretvalue") {
		t.Fatalf("bearer token not redacted: %q", got)
	}
	if got := Redact("key " + token); strings.Contains(got, token) || !strings.Contains(got, "[redacted]") {
		t.Fatalf("token not redacted: %q", got)
	}
	if got := Redact("token=abc123&password=secret"); strings.Contains(got, "abc123") || strings.Contains(got, "secret") {
		t.Fatalf("kv secrets not redacted: %q", got)
	}

	cfg := Config{Service: "loker-api", Env: "test", Version: "dev"}
	var buf bytes.Buffer
	logger := NewLoggerWithWriter(cfg, &buf)
	logger.InfoContext(context.Background(), "contact "+email,
		"detail", "Bearer abcdef123456",
		"email", email,
		"cv_text", "private CV body",
		"route", "/v1/me",
	)
	var entry map[string]any
	if err := json.Unmarshal(bytes.TrimSpace(buf.Bytes()), &entry); err != nil {
		t.Fatalf("log json: %v %s", err, buf.String())
	}
	if strings.Contains(buf.String(), email) || strings.Contains(buf.String(), "abcdef123456") ||
		strings.Contains(buf.String(), "private CV body") {
		t.Fatalf("logger leaked PII/secrets: %s", buf.String())
	}
	if entry["route"] != "/v1/me" || entry["service"] != "loker-api" {
		t.Fatalf("safe fields lost: %v", entry)
	}
	if _, ok := entry["email"]; ok {
		t.Fatalf("sensitive key kept: %v", entry)
	}
	if _, ok := entry["cv_text"]; ok {
		t.Fatalf("cv key kept: %v", entry)
	}
}

func TestMetricsRecordAbuse(t *testing.T) {
	m := NewMetrics(Config{Service: "loker-api", Env: "test"})
	m.RecordAbuse("cv_upload", "rate_limited")
	m.RecordAbuse("", "")
	rec := httptest.NewRecorder()
	m.Handler().ServeHTTP(rec, httptest.NewRequest("GET", "/metrics", nil))
	text := rec.Body.String()
	if !strings.Contains(text, `loker_abuse_events_total{env="test",guardrail="cv_upload",outcome="rate_limited",service="loker-api"} 1`) {
		t.Fatalf("missing abuse metric: %s", text)
	}
	if !strings.Contains(text, `guardrail="unknown",outcome="blocked"`) {
		t.Fatalf("missing default abuse labels: %s", text)
	}
}

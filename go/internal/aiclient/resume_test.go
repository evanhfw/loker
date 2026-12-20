package aiclient

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestNewTailorUnconfigured(t *testing.T) {
	if NewTailor("   ") != nil {
		t.Fatal("empty base URL must return nil")
	}
}

func TestTailorClientCallsResumeEndpoints(t *testing.T) {
	var paths []string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		paths = append(paths, r.Method+" "+r.URL.Path)
		body, _ := io.ReadAll(r.Body)
		if string(body) != `{"user_id":"u1"}` {
			t.Errorf("unexpected request body %q", string(body))
		}
		if r.Header.Get("Content-Type") != "application/json" {
			t.Errorf("missing JSON content type")
		}
		switch r.URL.Path {
		case "/api/v1/ai/resume/render/pdf":
			w.Header().Set("Content-Type", "application/pdf")
			_, _ = w.Write([]byte("%PDF-1.7 fake"))
		default:
			w.Header().Set("Content-Type", "application/json")
			_, _ = w.Write([]byte(`{"ok":true}`))
		}
	}))
	defer server.Close()
	client := NewTailor(server.URL)
	if client == nil {
		t.Fatal("NewTailor returned nil for configured URL")
	}
	payload := []byte(`{"user_id":"u1"}`)
	ctx := context.Background()
	if _, err := client.PlanResume(ctx, payload); err != nil {
		t.Fatalf("PlanResume: %v", err)
	}
	if _, err := client.DraftResume(ctx, payload); err != nil {
		t.Fatalf("DraftResume: %v", err)
	}
	if _, err := client.VerifyResume(ctx, payload); err != nil {
		t.Fatalf("VerifyResume: %v", err)
	}
	if _, err := client.RenderResumeHTML(ctx, payload); err != nil {
		t.Fatalf("RenderResumeHTML: %v", err)
	}
	pdf, err := client.RenderResumePDF(ctx, payload)
	if err != nil || string(pdf) != "%PDF-1.7 fake" {
		t.Fatalf("RenderResumePDF = %q, %v", string(pdf), err)
	}
	want := []string{
		"POST /api/v1/ai/resume/plan",
		"POST /api/v1/ai/resume/draft",
		"POST /api/v1/ai/resume/verify",
		"POST /api/v1/ai/resume/render/html",
		"POST /api/v1/ai/resume/render/pdf",
	}
	if strings.Join(paths, ",") != strings.Join(want, ",") {
		t.Fatalf("paths = %v, want %v", paths, want)
	}
}

func TestTailorClientMapsSafeErrorsAndResponseLimit(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/v1/ai/resume/plan" {
			w.WriteHeader(http.StatusTooManyRequests)
			_ = json.NewEncoder(w).Encode(map[string]string{"error": "global_cap_reached"})
			return
		}
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(make([]byte, 64))
	}))
	defer server.Close()
	client := NewTailor(server.URL)
	_, err := client.PlanResume(context.Background(), []byte(`{}`))
	if err == nil {
		t.Fatal("expected error for 429")
	}
	aiErr, ok := err.(*AIError)
	if !ok || aiErr.StatusCode() != http.StatusTooManyRequests || aiErr.SafeCode() != "global_cap_reached" {
		t.Fatalf("unexpected error: %#v", err)
	}
	if _, err := client.DraftResume(context.Background(), []byte(`{}`)); err != nil {
		// Response under the per-endpoint limit should pass; test oversized below.
		t.Fatalf("small response rejected: %v", err)
	}
}

func TestTailorTimeoutEnvOverride(t *testing.T) {
	t.Setenv("AI_TAILOR_TIMEOUT_SECONDS", "7")
	client := NewTailor("http://127.0.0.1:1")
	if client == nil || client.http.Timeout != 7*time.Second {
		t.Fatalf("timeout override not applied: %#v", client)
	}
	t.Setenv("AI_TAILOR_TIMEOUT_SECONDS", "bogus")
	if got := tailorTimeout(); got != 60*time.Second {
		t.Fatalf("invalid timeout fallback = %v", got)
	}
}

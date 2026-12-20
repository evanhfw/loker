package aiclient

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestDoJSONForwardsRequestAndReturnsUpstreamStatus(t *testing.T) {
	var seenMethod, seenPath, seenAccept, seenType string
	var seenBody map[string]any
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seenMethod = r.Method
		seenPath = r.URL.Path
		seenAccept = r.Header.Get("Accept")
		seenType = r.Header.Get("Content-Type")
		if err := json.NewDecoder(r.Body).Decode(&seenBody); err != nil {
			t.Errorf("decode body: %v", err)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusTooManyRequests)
		_, _ = w.Write([]byte(`{"error":"llm_spend_capped"}`))
	}))
	defer server.Close()

	client := New(server.URL + "/")
	if client == nil {
		t.Fatal("client not created")
	}
	status, body, err := client.DoJSON(
		context.Background(),
		http.MethodPost,
		"/api/v1/ai/bank-profile/chat",
		map[string]any{"user_id": "user-1", "scope": "profile", "message": "hello"},
	)
	if err != nil {
		t.Fatalf("DoJSON: %v", err)
	}
	if status != http.StatusTooManyRequests {
		t.Fatalf("status = %d", status)
	}
	if string(body) != `{"error":"llm_spend_capped"}` {
		t.Fatalf("body = %s", body)
	}
	if seenMethod != http.MethodPost || seenPath != "/api/v1/ai/bank-profile/chat" {
		t.Fatalf("method/path = %s %s", seenMethod, seenPath)
	}
	if seenAccept != "application/json" || seenType != "application/json" {
		t.Fatalf("headers accept=%q type=%q", seenAccept, seenType)
	}
	if seenBody["message"] != "hello" || seenBody["scope"] != "profile" {
		t.Fatalf("unexpected body: %v", seenBody)
	}
}

func TestDoJSONRejectsInvalidAndEmptyResponses(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/empty" {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte("not-json"))
	}))
	defer server.Close()

	client := New(server.URL)
	status, body, err := client.DoJSON(context.Background(), http.MethodGet, "/empty", nil)
	if err != nil || status != http.StatusNoContent || string(body) != "{}" {
		t.Fatalf("empty response status=%d body=%s err=%v", status, body, err)
	}
	if _, _, err := client.DoJSON(context.Background(), http.MethodGet, "/bad", nil); err == nil {
		t.Fatal("expected invalid JSON error")
	}
	if New("   ") != nil {
		t.Fatal("blank base URL should return nil")
	}
}

package core

import (
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/evanhfw/loker/go/internal/auth"
)

func TestUnavailableDependenciesAndPreflight(t *testing.T) {
	mux := http.NewServeMux()
	RegisterRoutes(mux, Deps{Logger: slog.New(slog.NewTextHandler(io.Discard, nil))})
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "http://api.example.test/v1/me", nil))
	requireStatus(t, rec, http.StatusServiceUnavailable)
	var body map[string]string
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil || body["error"] == "" {
		t.Fatalf("unexpected unavailable body: %s err=%v", rec.Body.String(), err)
	}

	authMux := http.NewServeMux()
	authHandler := auth.RegisterRoutes(authMux, auth.Deps{
		Config: auth.Config{
			SessionSecret:   "offline-session-secret",
			MagicLinkSecret: "offline-magic-secret",
			AllowedOrigins:  []string{"https://app.example.test"},
		},
		Logger: slog.New(slog.NewTextHandler(io.Discard, nil)),
	})
	RegisterRoutes(authMux, Deps{Auth: authHandler, Logger: slog.New(slog.NewTextHandler(io.Discard, nil))})
	preflight := httptest.NewRequest(http.MethodOptions, "http://api.example.test/v1/me/facts", nil)
	preflight.Header.Set("Origin", "https://app.example.test")
	preflightRec := httptest.NewRecorder()
	authMux.ServeHTTP(preflightRec, preflight)
	requireStatus(t, preflightRec, http.StatusNoContent)
	if preflightRec.Header().Get("Access-Control-Allow-Origin") != "https://app.example.test" {
		t.Fatalf("preflight headers = %v", preflightRec.Header())
	}
}

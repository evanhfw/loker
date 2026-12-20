package main

import (
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/evanhfw/loker/go/internal/auth"
	"github.com/evanhfw/loker/go/internal/core"
	"github.com/evanhfw/loker/go/internal/email"
	"github.com/evanhfw/loker/go/internal/server"
	"github.com/evanhfw/loker/go/internal/telemetry"
)

func TestOpenAPIMatchesHandlers(t *testing.T) {
	raw, err := os.ReadFile("../../../docs/openapi.json")
	if err != nil {
		t.Fatalf("read OpenAPI spec: %v", err)
	}
	var doc struct {
		OpenAPI string `json:"openapi"`
		Info    struct {
			Title string `json:"title"`
		} `json:"info"`
		Paths map[string]map[string]json.RawMessage `json:"paths"`
	}
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatalf("parse OpenAPI spec: %v", err)
	}
	if !strings.HasPrefix(doc.OpenAPI, "3.1") || doc.Info.Title == "" {
		t.Fatalf("unexpected OpenAPI header: %+v", doc)
	}

	cfg := telemetry.Config{Service: "loker-api", Env: "test", Version: "test"}
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	metrics := telemetry.NewMetrics(cfg)
	var mux *http.ServeMux
	_ = server.NewHandler(server.Deps{
		Config:  cfg,
		Logger:  logger,
		Metrics: metrics,
		RegisterRoutes: func(m *http.ServeMux) {
			mux = m
			registerJobRoutes(m, nil, logger)
			authHandler := auth.RegisterRoutes(m, auth.Deps{
				Config: auth.Config{
					SessionSecret:   "openapi-session-secret",
					MagicLinkSecret: "openapi-magic-secret",
				},
				Logger: logger,
			})
			core.RegisterRoutes(m, core.Deps{
				Auth:               authHandler,
				Logger:             logger,
				DisableReportRoute: true,
			})
			(&email.UnsubscribeHandler{}).RegisterRoutes(m)
			(&email.ResendWebhookHandler{}).RegisterRoutes(m)
		},
	})
	if mux == nil {
		t.Fatal("mux was not registered")
	}

	replacer := strings.NewReplacer(
		"{slug}", "data-analyst-7",
		"{id}", "00000000-0000-4000-8000-000000000001",
		"{job_key}", "7",
	)
	documented := make(map[string]bool)
	methods := map[string]bool{
		"get": true, "post": true, "patch": true, "delete": true, "put": true,
	}
	for path, item := range doc.Paths {
		for method := range item {
			if !methods[method] {
				continue
			}
			upper := strings.ToUpper(method)
			documented[upper+" "+path] = true
			req := httptest.NewRequest(upper, "http://api.example.test"+replacer.Replace(path), nil)
			_, pattern := mux.Handler(req)
			want := upper + " " + path
			if pattern != want {
				t.Errorf("OpenAPI %s matched mux pattern %q, want %q", want, pattern, want)
			}
		}
	}

	for _, route := range core.Routes() {
		key := route.Method + " " + route.Path
		if !documented[key] {
			t.Errorf("core route %s is missing from docs/openapi.json", key)
		}
	}
	existing := []string{
		"GET /healthz", "GET /readyz", "GET /metrics", "GET /api/v1/status", "GET /",
		"GET /v1/auth/csrf", "GET /v1/auth/session",
		"POST /v1/auth/magic-link", "POST /v1/auth/magic-link/verify",
		"GET /v1/auth/google/start", "GET /v1/auth/google/callback",
		"POST /v1/auth/logout", "POST /v1/auth/logout-all",
		"POST /v1/auth/session/rotate", "POST /v1/auth/account/delete",
		"GET /v1/jobs", "GET /v1/jobs/{slug}", "POST /v1/jobs/{slug}/report",
		"GET /v1/email/unsubscribe", "POST /v1/email/unsubscribe",
		"POST /v1/email/providers/resend/webhook",
	}
	for _, key := range existing {
		if !documented[key] {
			t.Errorf("existing route %s is missing from docs/openapi.json", key)
		}
	}
}

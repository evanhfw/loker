package server

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"go.opentelemetry.io/otel/sdk/trace/tracetest"
	"go.opentelemetry.io/otel/trace"

	"github.com/evanhfw/loker/go/internal/aiclient"
	"github.com/evanhfw/loker/go/internal/database"
	"github.com/evanhfw/loker/go/internal/telemetry"
)

const (
	incomingTraceID = "4bf92f3577b34da6a3ce929d0e0e4736"
	incomingSpanID  = "00f067aa0ba902b7"
)

func setupTestServer(t *testing.T, aiURL string) (http.Handler, *telemetry.Telemetry, *tracetest.InMemoryExporter, *bytes.Buffer) {
	t.Helper()
	cfg := telemetry.Config{
		Service:    "loker-api",
		Env:        "staging",
		Version:    "test",
		TracesURL:  "http://127.0.0.1:1",
		ExporterOn: true,
	}
	exporter := tracetest.NewInMemoryExporter()
	tel, err := telemetry.Setup(context.Background(), cfg, telemetry.WithSpanExporter(exporter))
	if err != nil {
		t.Fatalf("setup telemetry: %v", err)
	}
	t.Cleanup(func() { _ = tel.Shutdown(context.Background()) })
	var logs bytes.Buffer
	logger := telemetry.NewLoggerWithWriter(cfg, &logs)
	metrics := telemetry.NewMetrics(cfg)
	handler := NewHandler(Deps{
		Config:  cfg,
		Logger:  logger,
		Metrics: metrics,
		AI:      aiclient.New(aiURL),
	})
	return handler, tel, exporter, &logs
}

func TestStatusPropagatesTraceAndAvoidsPII(t *testing.T) {
	var aiTraceparent string
	aiServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		aiTraceparent = r.Header.Get("Traceparent")
		if r.URL.RawQuery != "" {
			t.Errorf("unexpected query sent to AI: %q", r.URL.RawQuery)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"service":"loker-ai","status":"ok"}`)
	}))
	defer aiServer.Close()

	handler, tel, exporter, logs := setupTestServer(t, aiServer.URL)
	req := httptest.NewRequest(http.MethodGet, "http://api.internal/api/v1/status?email=secret%40example.com&cv=private-cv", nil)
	req.Header.Set("Traceparent", "00-"+incomingTraceID+"-"+incomingSpanID+"-01")
	req.Header.Set("Authorization", "Bearer super-secret-token")
	req.Header.Set("User-Agent", "private-agent")
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d body=%s", rec.Code, rec.Body.String())
	}
	var body map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode body: %v", err)
	}
	if body["status"] != "ok" {
		t.Fatalf("unexpected body: %v", body)
	}
	aiInfo, _ := body["ai"].(map[string]any)
	if aiInfo["service"] != "loker-ai" || aiInfo["status"] != "ok" {
		t.Fatalf("unexpected ai info: %v", body)
	}

	parts := strings.Split(aiTraceparent, "-")
	if len(parts) != 4 || parts[1] != incomingTraceID {
		t.Fatalf("AI did not receive trace parent: %q", aiTraceparent)
	}
	if parts[2] == incomingSpanID {
		t.Fatalf("AI parent span should be a new child span, got %q", aiTraceparent)
	}

	if err := tel.ForceFlush(context.Background()); err != nil {
		t.Fatalf("flush: %v", err)
	}
	spans := exporter.GetSpans()
	if len(spans) < 2 {
		t.Fatalf("expected server and client spans, got %d: %+v", len(spans), spans)
	}
	var serverSpan, clientSpan *tracetest.SpanStub
	for i := range spans {
		s := &spans[i]
		switch s.SpanKind {
		case trace.SpanKindServer:
			serverSpan = s
		case trace.SpanKindClient:
			clientSpan = s
		}
	}
	if serverSpan == nil || clientSpan == nil {
		t.Fatalf("missing spans: %+v", spans)
	}
	if serverSpan.Name != "GET /api/v1/status" {
		t.Fatalf("server span name = %q", serverSpan.Name)
	}
	if got := serverSpan.SpanContext.TraceID().String(); got != incomingTraceID {
		t.Fatalf("server trace id = %q", got)
	}
	if got := serverSpan.Parent.SpanID().String(); got != incomingSpanID {
		t.Fatalf("server parent span id = %q", got)
	}
	if clientSpan.Parent.SpanID() != serverSpan.SpanContext.SpanID() {
		t.Fatalf("client span not child of server span: %+v", clientSpan.Parent)
	}
	if aiTraceparent != "00-"+incomingTraceID+"-"+clientSpan.SpanContext.SpanID().String()+"-"+strings.Split(aiTraceparent, "-")[3] {
		t.Fatalf("client span id not propagated: header=%q client=%s", aiTraceparent, clientSpan.SpanContext.SpanID())
	}
	for _, span := range []*tracetest.SpanStub{serverSpan, clientSpan} {
		attrs := serializedAttrs(*span)
		for _, forbidden := range []string{"secret", "private-cv", "Bearer", "private-agent", "email="} {
			if strings.Contains(attrs, forbidden) {
				t.Fatalf("span %q leaked %q in attrs %s", span.Name, forbidden, attrs)
			}
		}
	}

	// /metrics is excluded from spans and request logs, but exposes HTTP metrics.
	metricsReq := httptest.NewRequest(http.MethodGet, "http://api.internal/metrics", nil)
	metricsRec := httptest.NewRecorder()
	handler.ServeHTTP(metricsRec, metricsReq)
	if metricsRec.Code != http.StatusOK {
		t.Fatalf("metrics status = %d", metricsRec.Code)
	}
	metricsBody := metricsRec.Body.String()
	if !strings.Contains(metricsBody, `loker_http_requests_total{env="staging",method="GET",route="/api/v1/status",service="loker-api",status="200"} 1`) {
		t.Fatalf("missing HTTP metric: %s", metricsBody)
	}
	if strings.Contains(metricsBody, `route="/metrics"`) {
		t.Fatalf("metrics endpoint should not count itself: %s", metricsBody)
	}

	logText := logs.String()
	if strings.Contains(logText, "secret") || strings.Contains(logText, "private") || strings.Contains(logText, "Bearer") {
		t.Fatalf("logs leaked PII/secrets: %s", logText)
	}
	lines := strings.Split(strings.TrimSpace(logText), "\n")
	if len(lines) != 1 {
		t.Fatalf("expected only one request log, got %d: %s", len(lines), logText)
	}
	var entry map[string]any
	if err := json.Unmarshal([]byte(lines[0]), &entry); err != nil {
		t.Fatalf("log line not JSON: %v", err)
	}
	if entry["service"] != "loker-api" || entry["env"] != "staging" || entry["version"] != "test" {
		t.Fatalf("missing log labels: %v", entry)
	}
	if entry["route"] != "/api/v1/status" || entry["method"] != "GET" || entry["status"] != float64(200) {
		t.Fatalf("unexpected log fields: %v", entry)
	}
	if entry["trace_id"] != incomingTraceID || entry["span_id"] != serverSpan.SpanContext.SpanID().String() {
		t.Fatalf("log trace correlation mismatch: %v vs %s/%s", entry, incomingTraceID, serverSpan.SpanContext.SpanID())
	}
}

func TestStatusHandlesAIUnavailable(t *testing.T) {
	aiServer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer aiServer.Close()
	handler, _, _, _ := setupTestServer(t, aiServer.URL)
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "http://api.internal/api/v1/status", nil))
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("status = %d body=%s", rec.Code, rec.Body.String())
	}
	if !strings.Contains(rec.Body.String(), `"unavailable"`) {
		t.Fatalf("unexpected body: %s", rec.Body.String())
	}
}

func TestStatusWithoutAIConfigAndHealthEndpoints(t *testing.T) {
	handler, _, exporter, _ := setupTestServer(t, "")
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "http://api.internal/api/v1/status", nil))
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"not_configured"`) {
		t.Fatalf("status = %d body=%s", rec.Code, rec.Body.String())
	}
	health := httptest.NewRecorder()
	handler.ServeHTTP(health, httptest.NewRequest(http.MethodGet, "http://api.internal/healthz", nil))
	if health.Code != http.StatusOK {
		t.Fatalf("healthz = %d", health.Code)
	}
	ready := httptest.NewRecorder()
	handler.ServeHTTP(ready, httptest.NewRequest(http.MethodGet, "http://api.internal/readyz", nil))
	if ready.Code != http.StatusOK {
		t.Fatalf("readyz = %d", ready.Code)
	}
	_ = exporter.GetSpans()
}

func TestDBStatsCollectorWithoutConnection(t *testing.T) {
	cfg := telemetry.Config{Service: "loker-api", Env: "staging", Version: "test"}
	metrics := telemetry.NewMetrics(cfg)
	db, err := database.Open("postgres://user:pass@127.0.0.1:1/loker?sslmode=disable")
	if err != nil {
		t.Fatalf("open config: %v", err)
	}
	defer db.Close()
	metrics.RegisterDBStats(db, cfg)
	rec := httptest.NewRecorder()
	handler := NewHandler(Deps{Config: cfg, Logger: telemetry.NewLoggerWithWriter(cfg, io.Discard), Metrics: metrics})
	handler.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "http://api.internal/metrics", nil))
	body := rec.Body.String()
	for _, name := range []string{
		"loker_db_connections_open",
		"loker_db_connections_in_use",
		"loker_db_connections_idle",
		"loker_db_connections_max",
	} {
		if !strings.Contains(body, name) {
			t.Fatalf("missing %s in metrics:\n%s", name, body)
		}
	}
}

func serializedAttrs(span tracetest.SpanStub) string {
	var b strings.Builder
	for _, attr := range span.Attributes {
		b.WriteString(string(attr.Key))
		b.WriteString("=")
		b.WriteString(attr.Value.Emit())
		b.WriteString(" ")
	}
	for _, event := range span.Events {
		b.WriteString(event.Name)
		for _, attr := range event.Attributes {
			b.WriteString(" ")
			b.WriteString(string(attr.Key))
			b.WriteString("=")
			b.WriteString(attr.Value.Emit())
		}
	}
	return b.String()
}

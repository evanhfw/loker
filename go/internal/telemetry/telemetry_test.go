package telemetry

import (
	"bytes"
	"context"
	"encoding/json"
	"testing"

	"go.opentelemetry.io/otel/sdk/trace/tracetest"
)

func clearTelemetryEnv(t *testing.T) {
	t.Helper()
	for _, key := range []string{
		"OTEL_SERVICE_NAME",
		"OTEL_EXPORTER_OTLP_ENDPOINT",
		"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
		"OTEL_SDK_DISABLED",
		"OTEL_TRACES_EXPORTER",
		"APP_ENV",
		"DEPLOY_ENV",
		"APP_VERSION",
		"SERVICE_VERSION",
	} {
		t.Setenv(key, "")
	}
}

func TestLoadConfig(t *testing.T) {
	clearTelemetryEnv(t)
	t.Setenv("APP_ENV", "prod")
	t.Setenv("SERVICE_VERSION", "1.4.2")
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://alloy:4318/")
	cfg := LoadConfig("loker-api")
	if cfg.Service != "loker-api" || cfg.Env != "production" || cfg.Version != "1.4.2" {
		t.Fatalf("unexpected config: %+v", cfg)
	}
	if cfg.TracesURL != "http://alloy:4318/v1/traces" || !cfg.ExporterOn {
		t.Fatalf("unexpected traces config: %+v", cfg)
	}

	t.Setenv("OTEL_SERVICE_NAME", "loker-api-canary")
	t.Setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://alloy:4318/custom")
	cfg = LoadConfig("loker-api")
	if cfg.Service != "loker-api-canary" || cfg.TracesURL != "http://alloy:4318/custom" {
		t.Fatalf("override not applied: %+v", cfg)
	}
}

func TestLoadConfigDisablesExporters(t *testing.T) {
	cases := []map[string]string{
		{},
		{"OTEL_EXPORTER_OTLP_ENDPOINT": "http://alloy:4318", "OTEL_SDK_DISABLED": "true"},
		{"OTEL_EXPORTER_OTLP_ENDPOINT": "http://alloy:4318", "OTEL_TRACES_EXPORTER": "none"},
	}
	for _, env := range cases {
		clearTelemetryEnv(t)
		for k, v := range env {
			t.Setenv(k, v)
		}
		cfg := LoadConfig("loker-api")
		if cfg.ExporterOn {
			t.Fatalf("expected exporter disabled for env %v, got %+v", env, cfg)
		}
	}
}

func TestLoggerInjectsServiceEnvVersionAndTraceIDs(t *testing.T) {
	exporter := tracetest.NewInMemoryExporter()
	cfg := Config{Service: "loker-api", Env: "staging", Version: "test", TracesURL: "http://127.0.0.1:1", ExporterOn: true}
	tel, err := Setup(context.Background(), cfg, WithSpanExporter(exporter))
	if err != nil {
		t.Fatalf("setup: %v", err)
	}
	defer func() { _ = tel.Shutdown(context.Background()) }()

	var buf bytes.Buffer
	logger := NewLoggerWithWriter(cfg, &buf)
	ctx, span := tel.Provider.Tracer("test").Start(context.Background(), "operation")
	spanID := span.SpanContext().SpanID().String()
	traceID := span.SpanContext().TraceID().String()
	logger.InfoContext(ctx, "did work", "method", "GET")
	span.End()
	_ = tel.ForceFlush(context.Background())

	var entry map[string]any
	if err := json.Unmarshal(bytes.TrimSpace(buf.Bytes()), &entry); err != nil {
		t.Fatalf("log not json: %v: %s", err, buf.String())
	}
	if entry["service"] != "loker-api" || entry["env"] != "staging" || entry["version"] != "test" {
		t.Fatalf("missing labels: %v", entry)
	}
	if entry["trace_id"] != traceID || entry["span_id"] != spanID {
		t.Fatalf("trace correlation mismatch: %v want %s/%s", entry, traceID, spanID)
	}
	if entry["msg"] != "did work" || entry["method"] != "GET" {
		t.Fatalf("unexpected fields: %v", entry)
	}
	spans := exporter.GetSpans()
	if len(spans) != 1 || spans[0].Name != "operation" {
		t.Fatalf("unexpected spans: %+v", spans)
	}
}

func TestSetupDisabledIsNoop(t *testing.T) {
	cfg := Config{Service: "loker-api", Env: "development", Version: "dev"}
	tel, err := Setup(context.Background(), cfg)
	if err != nil {
		t.Fatalf("setup: %v", err)
	}
	if tel.Enabled || tel.Provider != nil {
		t.Fatalf("expected disabled telemetry, got %+v", tel)
	}
	if err := tel.Shutdown(context.Background()); err != nil {
		t.Fatalf("shutdown: %v", err)
	}
}

func TestRoutePattern(t *testing.T) {
	if got := RoutePattern("GET /api/v1/status", "/api/v1/status"); got != "/api/v1/status" {
		t.Fatalf("got %q", got)
	}
	if got := RoutePattern("", "/something"); got != "unmatched" {
		t.Fatalf("got %q", got)
	}
	if got := RoutePattern("", "/"); got != "/" {
		t.Fatalf("got %q", got)
	}
}

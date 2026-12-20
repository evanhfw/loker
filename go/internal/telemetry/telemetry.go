// Package telemetry configures OpenTelemetry tracing, structured JSON logging,
// and Prometheus metrics for Loker services.
package telemetry

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"os"
	"strings"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.45.0"
	"go.opentelemetry.io/otel/trace"
)

// Config holds telemetry settings derived from the service environment.
type Config struct {
	Service    string
	Env        string
	Version    string
	TracesURL  string
	ExporterOn bool
}

// NormalizeEnv maps common environment names to the Loki label set.
func NormalizeEnv(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "prod", "production":
		return "production"
	case "stage", "staging":
		return "staging"
	case "test", "testing":
		return "test"
	default:
		return "development"
	}
}

// LoadConfig reads standard Loker and OpenTelemetry environment variables.
// If defaultService is non-empty, OTEL_SERVICE_NAME may override it.
func LoadConfig(defaultService string) Config {
	service := strings.TrimSpace(os.Getenv("OTEL_SERVICE_NAME"))
	if service == "" {
		service = defaultService
	}
	version := firstNonEmpty(os.Getenv("APP_VERSION"), os.Getenv("SERVICE_VERSION"), "dev")
	endpoint := strings.TrimSpace(os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
	tracesEndpoint := strings.TrimSpace(os.Getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))
	disabled := envTruthy(os.Getenv("OTEL_SDK_DISABLED")) ||
		strings.EqualFold(strings.TrimSpace(os.Getenv("OTEL_TRACES_EXPORTER")), "none")

	tracesURL := ""
	if tracesEndpoint != "" {
		tracesURL = tracesEndpoint
	} else if endpoint != "" {
		tracesURL = tracesPath(endpoint)
	}
	if tracesURL == "" {
		disabled = true
	}

	return Config{
		Service:    service,
		Env:        NormalizeEnv(firstNonEmpty(os.Getenv("APP_ENV"), os.Getenv("DEPLOY_ENV"), "development")),
		Version:    version,
		TracesURL:  tracesURL,
		ExporterOn: !disabled,
	}
}

func tracesPath(base string) string {
	trimmed := strings.TrimRight(strings.TrimSpace(base), "/")
	if strings.HasSuffix(trimmed, "/v1/traces") {
		return trimmed
	}
	return trimmed + "/v1/traces"
}

func firstNonEmpty(values ...string) string {
	for _, v := range values {
		if s := strings.TrimSpace(v); s != "" {
			return s
		}
	}
	return ""
}

func envTruthy(v string) bool {
	switch strings.ToLower(strings.TrimSpace(v)) {
	case "1", "true", "yes", "on":
		return true
	default:
		return false
	}
}

// Telemetry owns the process tracer provider.
type Telemetry struct {
	Config   Config
	Enabled  bool
	Provider *sdktrace.TracerProvider
}

type setupOptions struct {
	exporter sdktrace.SpanExporter
	logger   *slog.Logger
}

// Option customizes Setup, primarily for tests.
type Option func(*setupOptions)

// WithSpanExporter overrides the OTLP exporter.
func WithSpanExporter(e sdktrace.SpanExporter) Option {
	return func(o *setupOptions) { o.exporter = e }
}

// WithLogger routes OpenTelemetry internal errors to the structured logger.
func WithLogger(l *slog.Logger) Option {
	return func(o *setupOptions) { o.logger = l }
}

// Setup configures W3C trace context propagation and, when enabled, an OTLP
// HTTP trace exporter. Disabled mode leaves OpenTelemetry no-op cleanly.
func Setup(ctx context.Context, cfg Config, opts ...Option) (*Telemetry, error) {
	var options setupOptions
	for _, opt := range opts {
		opt(&options)
	}

	// W3C Trace Context only: do not propagate baggage that could carry user data.
	otel.SetTextMapPropagator(propagation.TraceContext{})
	if options.logger != nil {
		logger := options.logger
		otel.SetErrorHandler(otel.ErrorHandlerFunc(func(err error) {
			logger.Warn("opentelemetry error", "error_type", fmt.Sprintf("%T", err))
		}))
	}

	t := &Telemetry{Config: cfg}
	if !cfg.ExporterOn && options.exporter == nil {
		return t, nil
	}

	res := resource.NewWithAttributes(
		semconv.SchemaURL,
		semconv.ServiceName(cfg.Service),
		semconv.ServiceVersion(cfg.Version),
		semconv.DeploymentEnvironmentNameKey.String(cfg.Env),
	)

	var err error
	exporter := options.exporter
	if exporter == nil {
		exporter, err = otlptracehttp.New(ctx, otlptracehttp.WithEndpointURL(cfg.TracesURL))
		if err != nil {
			return nil, fmt.Errorf("create OTLP trace exporter: %w", err)
		}
	}

	provider := sdktrace.NewTracerProvider(
		sdktrace.WithResource(res),
		sdktrace.WithSampler(sdktrace.ParentBased(sdktrace.AlwaysSample())),
		sdktrace.WithBatcher(exporter),
	)
	otel.SetTracerProvider(provider)
	t.Provider = provider
	t.Enabled = true
	return t, nil
}

// Shutdown flushes pending spans and stops exporters.
func (t *Telemetry) Shutdown(ctx context.Context) error {
	if t == nil || t.Provider == nil {
		return nil
	}
	return t.Provider.Shutdown(ctx)
}

// ForceFlush flushes pending spans without shutting down.
func (t *Telemetry) ForceFlush(ctx context.Context) error {
	if t == nil || t.Provider == nil {
		return nil
	}
	return t.Provider.ForceFlush(ctx)
}

// NewLogger returns a JSON slog logger carrying service, env, version, and
// trace correlation fields. Only explicitly provided fields are logged.
func NewLogger(cfg Config) *slog.Logger {
	return NewLoggerWithWriter(cfg, os.Stdout)
}

// NewLoggerWithWriter is NewLogger with a caller-supplied output writer.
func NewLoggerWithWriter(cfg Config, w io.Writer) *slog.Logger {
	inner := slog.NewJSONHandler(w, &slog.HandlerOptions{Level: slog.LevelInfo})
	return slog.New(&logHandler{
		inner:   inner,
		service: cfg.Service,
		env:     cfg.Env,
		version: cfg.Version,
	})
}

type logHandler struct {
	inner   slog.Handler
	service string
	env     string
	version string
}

func (h *logHandler) Enabled(ctx context.Context, level slog.Level) bool {
	return h.inner.Enabled(ctx, level)
}

func (h *logHandler) Handle(ctx context.Context, record slog.Record) error {
	safe := slog.NewRecord(record.Time, record.Level, Redact(record.Message), record.PC)
	record.Attrs(func(attr slog.Attr) bool {
		if item, ok := redactAttr(attr); ok {
			safe.AddAttrs(item)
		}
		return true
	})
	safe.AddAttrs(
		slog.String("service", h.service),
		slog.String("env", h.env),
		slog.String("version", h.version),
	)
	if sc := trace.SpanContextFromContext(ctx); sc.IsValid() {
		safe.AddAttrs(
			slog.String("trace_id", sc.TraceID().String()),
			slog.String("span_id", sc.SpanID().String()),
		)
	}
	return h.inner.Handle(ctx, safe)
}

func (h *logHandler) WithAttrs(attrs []slog.Attr) slog.Handler {
	safe := make([]slog.Attr, 0, len(attrs))
	for _, attr := range attrs {
		if item, ok := redactAttr(attr); ok {
			safe = append(safe, item)
		}
	}
	return &logHandler{
		inner:   h.inner.WithAttrs(safe),
		service: h.service,
		env:     h.env,
		version: h.version,
	}
}

func (h *logHandler) WithGroup(name string) slog.Handler {
	return &logHandler{
		inner:   h.inner.WithGroup(name),
		service: h.service,
		env:     h.env,
		version: h.version,
	}
}

// Package server builds the Loker Go API HTTP handler.
package server

import (
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"time"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"

	"github.com/evanhfw/loker/go/internal/aiclient"
	"github.com/evanhfw/loker/go/internal/telemetry"
)

// Deps are the runtime dependencies of the HTTP API.
type Deps struct {
	Config  telemetry.Config
	Logger  *slog.Logger
	Metrics *telemetry.Metrics
	AI      *aiclient.Client
	DB      *sql.DB
	// RegisterRoutes optionally adds extra routes to the instrumented mux.
	RegisterRoutes func(*http.ServeMux)
}

// NewHandler returns the fully instrumented API handler.
func NewHandler(deps Deps) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{
			"status":  "ok",
			"service": deps.Config.Service,
		})
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		if deps.DB != nil {
			ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
			defer cancel()
			var one int
			if err := deps.DB.QueryRowContext(ctx, "SELECT 1").Scan(&one); err != nil {
				deps.Logger.WarnContext(r.Context(), "database readiness check failed",
					"error_type", fmt.Sprintf("%T", err))
				writeJSON(w, http.StatusServiceUnavailable, map[string]string{
					"status":  "unavailable",
					"service": deps.Config.Service,
				})
				return
			}
		}
		writeJSON(w, http.StatusOK, map[string]string{
			"status":  "ok",
			"service": deps.Config.Service,
		})
	})
	mux.HandleFunc("GET /api/v1/status", func(w http.ResponseWriter, r *http.Request) {
		response := map[string]any{
			"status":  "ok",
			"service": deps.Config.Service,
		}
		if deps.AI == nil {
			response["ai"] = map[string]string{"status": "not_configured"}
			writeJSON(w, http.StatusOK, response)
			return
		}
		aiService, err := deps.AI.Ping(r.Context())
		if err != nil {
			deps.Logger.WarnContext(r.Context(), "ai service ping failed",
				"error_type", fmt.Sprintf("%T", err))
			response["status"] = "degraded"
			response["ai"] = map[string]string{"status": "unavailable"}
			writeJSON(w, http.StatusBadGateway, response)
			return
		}
		response["ai"] = map[string]string{"status": "ok", "service": aiService}
		writeJSON(w, http.StatusOK, response)
	})
	mux.HandleFunc("GET /", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			writeJSON(w, http.StatusNotFound, map[string]string{"error": "not found"})
			return
		}
		writeJSON(w, http.StatusOK, map[string]string{
			"name":    deps.Config.Service,
			"version": deps.Config.Version,
		})
	})
	mux.Handle("GET /metrics", deps.Metrics.Handler())
	if deps.RegisterRoutes != nil {
		deps.RegisterRoutes(mux)
	}

	return observe(deps, mux)
}

func writeJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

type statusRecorder struct {
	http.ResponseWriter
	status int
	wrote  bool
}

func (r *statusRecorder) WriteHeader(status int) {
	if !r.wrote {
		r.status = status
		r.wrote = true
	}
	r.ResponseWriter.WriteHeader(status)
}

func (r *statusRecorder) Write(p []byte) (int, error) {
	if !r.wrote {
		r.status = http.StatusOK
		r.wrote = true
	}
	return r.ResponseWriter.Write(p)
}

func (r *statusRecorder) Unwrap() http.ResponseWriter {
	return r.ResponseWriter
}

func observe(deps Deps, next http.Handler) http.Handler {
	tracer := otel.Tracer("loker-api/http")
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/metrics" {
			next.ServeHTTP(w, r)
			return
		}
		ctx := otel.GetTextMapPropagator().Extract(r.Context(), propagation.HeaderCarrier(r.Header))
		ctx, span := tracer.Start(ctx, r.Method+" /", trace.WithSpanKind(trace.SpanKindServer),
			trace.WithAttributes(attribute.String("http.request.method", r.Method)))
		defer span.End()
		r = r.WithContext(ctx)

		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("X-Frame-Options", "DENY")
		w.Header().Set("Referrer-Policy", "no-referrer")
		start := time.Now()
		rec := &statusRecorder{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(rec, r)

		duration := time.Since(start)
		route := telemetry.RoutePattern(r.Pattern, r.URL.Path)
		status := rec.status

		span.SetName(r.Method + " " + route)
		span.SetAttributes(
			attribute.String("http.route", route),
			attribute.Int("http.response.status_code", status),
		)
		if status >= http.StatusInternalServerError {
			span.SetStatus(codes.Error, "")
		}

		deps.Metrics.ObserveHTTP(r.Method, route, status, duration)
		args := []any{
			"method", r.Method,
			"route", route,
			"status", status,
			"duration_ms", float64(duration.Microseconds()) / 1000,
		}
		if status >= http.StatusInternalServerError {
			deps.Logger.ErrorContext(ctx, "http request", args...)
		} else {
			deps.Logger.InfoContext(ctx, "http request", args...)
		}
	})
}

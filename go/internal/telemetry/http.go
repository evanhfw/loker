package telemetry

import (
	"fmt"
	"net/http"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/trace"
)

type tracingTransport struct {
	base   http.RoundTripper
	tracer trace.Tracer
}

// NewHTTPTransport wraps base with W3C trace context propagation and client
// spans. It records only method, host, path, and status (no query/body/PII).
func NewHTTPTransport(base http.RoundTripper) http.RoundTripper {
	if base == nil {
		base = http.DefaultTransport
	}
	return &tracingTransport{
		base:   base,
		tracer: otel.Tracer("loker/http-client"),
	}
}

func (t *tracingTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	ctx := otel.GetTextMapPropagator().Extract(req.Context(), propagation.HeaderCarrier(req.Header))
	path := "/"
	host := ""
	if req.URL != nil {
		if req.URL.Path != "" {
			path = req.URL.Path
		}
		host = req.URL.Hostname()
	}
	ctx, span := t.tracer.Start(ctx, req.Method+" "+path, trace.WithSpanKind(trace.SpanKindClient), trace.WithAttributes(
		attribute.String("http.request.method", req.Method),
		attribute.String("url.path", path),
		attribute.String("server.address", host),
	))
	defer span.End()

	req = req.Clone(ctx)
	otel.GetTextMapPropagator().Inject(ctx, propagation.HeaderCarrier(req.Header))

	resp, err := t.base.RoundTrip(req)
	if err != nil {
		span.SetAttributes(attribute.String("error.type", fmt.Sprintf("%T", err)))
		span.SetStatus(codes.Error, "")
		return nil, err
	}
	span.SetAttributes(attribute.Int("http.response.status_code", resp.StatusCode))
	if resp.StatusCode >= http.StatusInternalServerError {
		span.SetStatus(codes.Error, "")
	}
	return resp, nil
}

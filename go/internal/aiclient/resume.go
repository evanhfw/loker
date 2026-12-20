package aiclient

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/telemetry"
)

// AIError is a safe classified failure from the AI service (never response body).
type AIError struct {
	HTTPStatus int
	ErrorCode  string
}

func (e *AIError) Error() string {
	if e.ErrorCode != "" {
		return fmt.Sprintf("ai service %s (status %d)", e.ErrorCode, e.HTTPStatus)
	}
	return fmt.Sprintf("ai service returned status %d", e.HTTPStatus)
}

func (e *AIError) StatusCode() int { return e.HTTPStatus }

func (e *AIError) SafeCode() string { return e.ErrorCode }

func tailorTimeout() time.Duration {
	raw := strings.TrimSpace(os.Getenv("AI_TAILOR_TIMEOUT_SECONDS"))
	if raw == "" {
		return 60 * time.Second
	}
	seconds, err := strconv.Atoi(raw)
	if err != nil || seconds < 1 {
		return 60 * time.Second
	}
	if seconds > 300 {
		seconds = 300
	}
	return time.Duration(seconds) * time.Second
}

// NewTailor builds a traced client with a longer LLM workload timeout.
func NewTailor(baseURL string) *Client {
	baseURL = strings.TrimSpace(baseURL)
	if baseURL == "" {
		return nil
	}
	return &Client{
		baseURL: strings.TrimRight(baseURL, "/"),
		http: &http.Client{
			Timeout:   tailorTimeout(),
			Transport: telemetry.NewHTTPTransport(http.DefaultTransport),
		},
	}
}

func (c *Client) postResume(ctx context.Context, path string, payload []byte, maxBytes int64) ([]byte, error) {
	if c == nil {
		return nil, &AIError{HTTPStatus: http.StatusServiceUnavailable, ErrorCode: "ai_not_configured"}
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+path, bytes.NewReader(payload))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json")
	resp, err := c.http.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		var errBody struct {
			Error string `json:"error"`
		}
		_ = json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&errBody)
		code := strings.TrimSpace(errBody.Error)
		if len(code) > 80 {
			code = code[:80]
		}
		return nil, &AIError{HTTPStatus: resp.StatusCode, ErrorCode: code}
	}
	limited := io.LimitReader(resp.Body, maxBytes+1)
	body, err := io.ReadAll(limited)
	if err != nil {
		return nil, err
	}
	if int64(len(body)) > maxBytes {
		return nil, &AIError{HTTPStatus: http.StatusBadGateway, ErrorCode: "ai_response_too_large"}
	}
	return body, nil
}

// PlanResume calls the Python LangGraph plan endpoint.
func (c *Client) PlanResume(ctx context.Context, payload []byte) ([]byte, error) {
	return c.postResume(ctx, "/api/v1/ai/resume/plan", payload, 1<<20)
}

// DraftResume calls the Python LangGraph draft + deterministic verify endpoint.
func (c *Client) DraftResume(ctx context.Context, payload []byte) ([]byte, error) {
	return c.postResume(ctx, "/api/v1/ai/resume/draft", payload, 1<<20)
}

// VerifyResume calls the deterministic Python verifier endpoint.
func (c *Client) VerifyResume(ctx context.Context, payload []byte) ([]byte, error) {
	return c.postResume(ctx, "/api/v1/ai/resume/verify", payload, 1<<20)
}

// RenderResumePDF renders an approved resume to an ATS-friendly PDF.
func (c *Client) RenderResumePDF(ctx context.Context, payload []byte) ([]byte, error) {
	return c.postResume(ctx, "/api/v1/ai/resume/render/pdf", payload, 10<<20)
}

// RenderResumeHTML renders an approved resume to sanitized HTML.
func (c *Client) RenderResumeHTML(ctx context.Context, payload []byte) ([]byte, error) {
	return c.postResume(ctx, "/api/v1/ai/resume/render/html", payload, 1<<20)
}

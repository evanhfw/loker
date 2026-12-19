// Package aiclient calls the Loker AI service with OpenTelemetry propagation.
package aiclient

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/telemetry"
)

const (
	pingTimeout = 3 * time.Second
	chatTimeout = 45 * time.Second
	maxAIBody   = 1 << 20
)

// ErrResponseTooLarge means the AI upstream body exceeded the safe limit.
var ErrResponseTooLarge = errors.New("ai response too large")

// Client is a small traced HTTP client for the Python AI service.
type Client struct {
	baseURL string
	http    *http.Client
	chat    *http.Client
	docHTTP *http.Client
}

// New returns nil when baseURL is empty so callers can report "not configured".
func New(baseURL string) *Client {
	baseURL = strings.TrimSpace(baseURL)
	if baseURL == "" {
		return nil
	}
	base := strings.TrimRight(baseURL, "/")
	transport := telemetry.NewHTTPTransport(http.DefaultTransport)
	return &Client{
		baseURL: base,
		http: &http.Client{
			Timeout:   pingTimeout,
			Transport: transport,
		},
		chat: &http.Client{
			Timeout:   chatTimeout,
			Transport: transport,
		},
		docHTTP: &http.Client{
			Timeout:   45 * time.Second,
			Transport: transport,
		},
	}
}

type pingResponse struct {
	Service string `json:"service"`
	Status  string `json:"status"`
}

// DoJSON forwards an authenticated JSON request to the AI service and returns
// the upstream status and raw JSON body. Bodies are never logged.
func (c *Client) DoJSON(
	ctx context.Context,
	method string,
	path string,
	body any,
) (int, json.RawMessage, error) {
	var reader io.Reader
	if body != nil {
		encoded, err := json.Marshal(body)
		if err != nil {
			return 0, nil, fmt.Errorf("encode ai request: %w", err)
		}
		reader = bytes.NewReader(encoded)
	}
	if !strings.HasPrefix(path, "/") {
		path = "/" + path
	}
	req, err := http.NewRequestWithContext(ctx, method, c.baseURL+path, reader)
	if err != nil {
		return 0, nil, err
	}
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	client := c.chat
	if client == nil {
		client = c.http
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	raw, err := io.ReadAll(io.LimitReader(resp.Body, maxAIBody+1))
	if err != nil {
		return 0, nil, err
	}
	if len(raw) > maxAIBody {
		return 0, nil, ErrResponseTooLarge
	}
	if len(bytes.TrimSpace(raw)) == 0 {
		raw = []byte("{}")
	}
	if !json.Valid(raw) {
		return 0, nil, fmt.Errorf("ai response is not valid JSON")
	}
	return resp.StatusCode, json.RawMessage(raw), nil
}

// Ping calls GET /api/v1/ai/ping and returns the upstream service identity.
func (c *Client) Ping(ctx context.Context) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.baseURL+"/api/v1/ai/ping", nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("Accept", "application/json")
	resp, err := c.http.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		return "", fmt.Errorf("ai service returned status %d", resp.StatusCode)
	}
	var body pingResponse
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&body); err != nil {
		return "", err
	}
	if body.Service == "" {
		return "", fmt.Errorf("ai service response missing service")
	}
	return body.Service, nil
}

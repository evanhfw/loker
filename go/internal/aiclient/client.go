// Package aiclient calls the Loker AI service with OpenTelemetry propagation.
package aiclient

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/telemetry"
)

// Client is a small traced HTTP client for the Python AI service.
type Client struct {
	baseURL string
	http    *http.Client
}

// New returns nil when baseURL is empty so callers can report "not configured".
func New(baseURL string) *Client {
	baseURL = strings.TrimSpace(baseURL)
	if baseURL == "" {
		return nil
	}
	return &Client{
		baseURL: strings.TrimRight(baseURL, "/"),
		http: &http.Client{
			Timeout:   3 * time.Second,
			Transport: telemetry.NewHTTPTransport(http.DefaultTransport),
		},
	}
}

type pingResponse struct {
	Service string `json:"service"`
	Status  string `json:"status"`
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

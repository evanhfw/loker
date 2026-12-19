// Package cvstorage uploads and deletes raw CV objects in private R2 storage.
// It never logs object keys, bytes, or credentials.
package cvstorage

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"sort"
	"strings"
	"time"
)

// Config holds R2 S3-compatible settings for the private CV bucket.
type Config struct {
	Endpoint  string
	Bucket    string
	AccessKey string
	SecretKey string
	Timeout   time.Duration
}

// Configured reports whether all required R2 settings are present.
func (c Config) Configured() bool {
	return strings.TrimSpace(c.Endpoint) != "" &&
		strings.TrimSpace(c.Bucket) != "" &&
		strings.TrimSpace(c.AccessKey) != "" &&
		strings.TrimSpace(c.SecretKey) != ""
}

// LoadFromEnv reads R2 settings from the environment. Empty values leave the
// adapter unconfigured so callers can fail closed without external calls.
func LoadFromEnv() Config {
	endpoint := strings.TrimSpace(os.Getenv("R2_ENDPOINT"))
	if endpoint == "" {
		if account := strings.TrimSpace(os.Getenv("R2_ACCOUNT_ID")); account != "" {
			endpoint = "https://" + account + ".r2.cloudflarestorage.com"
		}
	}
	return Config{
		Endpoint:  strings.TrimRight(endpoint, "/"),
		Bucket:    strings.TrimSpace(os.Getenv("R2_BUCKET_CVS")),
		AccessKey: strings.TrimSpace(os.Getenv("R2_ACCESS_KEY_ID")),
		SecretKey: os.Getenv("R2_SECRET_ACCESS_KEY"),
		Timeout:   10 * time.Second,
	}
}

// R2Store writes and deletes objects with AWS Signature V4 (S3 API).
type R2Store struct {
	cfg    Config
	client *http.Client
	now    func() time.Time
}

// NewR2Store builds a store from config. A nil client uses a bounded timeout.
func NewR2Store(cfg Config, client *http.Client) *R2Store {
	timeout := cfg.Timeout
	if timeout <= 0 {
		timeout = 10 * time.Second
	}
	if client == nil {
		client = &http.Client{Timeout: timeout}
	}
	return &R2Store{cfg: cfg, client: client, now: time.Now}
}

// Configured reports whether the store has enough settings to talk to R2.
func (s *R2Store) Configured() bool {
	return s != nil && s.cfg.Configured()
}

// Put uploads one CV object. Content type must be PDF or DOCX MIME.
func (s *R2Store) Put(ctx context.Context, key string, data []byte, contentType string) error {
	if !s.Configured() {
		return fmt.Errorf("cv storage unconfigured")
	}
	objectURL, err := s.objectURL(key)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPut, objectURL, bytes.NewReader(data))
	if err != nil {
		return fmt.Errorf("build storage request: %w", err)
	}
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	signRequest(req, data, s.cfg, s.now())
	resp, err := s.client.Do(req)
	if err != nil {
		return fmt.Errorf("storage request failed: %T", err)
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("storage put failed with status %d", resp.StatusCode)
	}
	return nil
}

// Delete removes one CV object. Missing objects are treated as deleted.
func (s *R2Store) Delete(ctx context.Context, key string) error {
	if !s.Configured() {
		return fmt.Errorf("cv storage unconfigured")
	}
	objectURL, err := s.objectURL(key)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodDelete, objectURL, nil)
	if err != nil {
		return fmt.Errorf("build storage request: %w", err)
	}
	signRequest(req, nil, s.cfg, s.now())
	resp, err := s.client.Do(req)
	if err != nil {
		return fmt.Errorf("storage request failed: %T", err)
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
	if (resp.StatusCode >= 200 && resp.StatusCode < 300) || resp.StatusCode == http.StatusNotFound {
		return nil
	}
	return fmt.Errorf("storage delete failed with status %d", resp.StatusCode)
}

func (s *R2Store) objectURL(key string) (string, error) {
	if key == "" || strings.HasPrefix(key, "/") || strings.Contains(key, "..") {
		return "", fmt.Errorf("invalid object key")
	}
	segments := strings.Split(key, "/")
	for i, segment := range segments {
		if segment == "" {
			return "", fmt.Errorf("invalid object key")
		}
		segments[i] = url.PathEscape(segment)
	}
	return strings.TrimRight(s.cfg.Endpoint, "/") + "/" + url.PathEscape(s.cfg.Bucket) + "/" + strings.Join(segments, "/"), nil
}

func signRequest(req *http.Request, payload []byte, cfg Config, now time.Time) {
	now = now.UTC()
	amzDate := now.Format("20060102T150405Z")
	dateStamp := now.Format("20060102")
	payloadHash := sha256.Sum256(payload)
	payloadHex := hex.EncodeToString(payloadHash[:])

	req.Header.Set("X-Amz-Date", amzDate)
	req.Header.Set("X-Amz-Content-Sha256", payloadHex)
	req.Header.Set("Host", req.URL.Host)

	headers := map[string]string{
		"host":                 req.URL.Host,
		"x-amz-content-sha256": payloadHex,
		"x-amz-date":           amzDate,
	}
	if contentType := req.Header.Get("Content-Type"); contentType != "" {
		headers["content-type"] = contentType
	}
	names := make([]string, 0, len(headers))
	for name := range headers {
		names = append(names, name)
	}
	sort.Strings(names)
	var canonicalHeaders strings.Builder
	for _, name := range names {
		value := strings.Join(strings.Fields(headers[name]), " ")
		canonicalHeaders.WriteString(name)
		canonicalHeaders.WriteString(":")
		canonicalHeaders.WriteString(value)
		canonicalHeaders.WriteString("\n")
	}
	signedHeaders := strings.Join(names, ";")
	canonicalURI := req.URL.EscapedPath()
	if canonicalURI == "" {
		canonicalURI = "/"
	}
	canonicalRequest := strings.Join([]string{
		req.Method,
		canonicalURI,
		req.URL.Query().Encode(),
		canonicalHeaders.String(),
		signedHeaders,
		payloadHex,
	}, "\n")
	scope := dateStamp + "/auto/s3/aws4_request"
	requestHash := sha256.Sum256([]byte(canonicalRequest))
	stringToSign := strings.Join([]string{
		"AWS4-HMAC-SHA256",
		amzDate,
		scope,
		hex.EncodeToString(requestHash[:]),
	}, "\n")
	key := hmacSHA256([]byte("AWS4"+cfg.SecretKey), dateStamp)
	key = hmacSHA256(key, "auto")
	key = hmacSHA256(key, "s3")
	key = hmacSHA256(key, "aws4_request")
	signature := hex.EncodeToString(hmacSHA256(key, stringToSign))
	req.Header.Set("Authorization", fmt.Sprintf(
		"AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s",
		cfg.AccessKey, scope, signedHeaders, signature,
	))
}

func hmacSHA256(key []byte, value string) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(value))
	return mac.Sum(nil)
}

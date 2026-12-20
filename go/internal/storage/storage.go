// Package storage implements private Cloudflare R2 object storage access:
// upload validation, user/kind/UUID object keys, short-lived presigned PUT/GET
// URLs, deletion, and safe test/disabled modes. No credentials or bytes are logged.
package storage

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/google/uuid"
)

const (
	ModeLive     = "live"
	ModeTest     = "test"
	ModeDisabled = "disabled"

	KindCVs     = "cvs"
	KindExports = "exports"
	KindBackups = "backups"

	DefaultSignedURLTTL = 5 * time.Minute
	MinSignedURLTTL     = 30 * time.Second
	MaxSignedURLTTL     = 15 * time.Minute

	MaxCVBytes     int64 = 2 * 1024 * 1024
	MaxExportBytes int64 = 10 * 1024 * 1024
	MaxBackupBytes int64 = 512 * 1024 * 1024
)

var (
	ErrNotFound     = errors.New("object_not_found")
	ErrAccessDenied = errors.New("storage_access_denied")
	ErrUnavailable  = errors.New("storage_unavailable")
	ErrDisabled     = errors.New("storage_disabled")
	ErrUnconfigured = errors.New("storage_unconfigured")
	ErrTooLarge     = errors.New("file_too_large")
)

// ValidationError carries a safe error code for invalid uploads/keys.
type ValidationError struct {
	Code string
}

func (e *ValidationError) Error() string { return e.Code }

var allowedContentTypes = map[string]map[string]string{
	KindCVs: {
		"application/pdf": ".pdf",
		"application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
	},
	KindExports: {
		"application/pdf": ".pdf",
		"application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
		"application/zip":  ".zip",
		"application/json": ".json",
		"text/plain":       ".txt",
	},
	KindBackups: {
		"application/octet-stream": ".age",
		"application/x-age":        ".age",
	},
}

var maxObjectBytes = map[string]int64{
	KindCVs:     MaxCVBytes,
	KindExports: MaxExportBytes,
	KindBackups: MaxBackupBytes,
}

// Config holds R2 settings loaded from the host environment.
type Config struct {
	Mode          string
	Endpoint      string
	AccessKey     string
	SecretKey     string
	Region        string
	BucketCVs     string
	BucketExports string
	BucketBackups string
	SignedURLTTL  time.Duration
}

// LoadConfig reads R2 env variables. Unknown/missing mode fails safe to test.
func LoadConfig() Config {
	return ConfigFromEnv(func(key string) string { return os.Getenv(key) })
}

// ConfigFromEnv builds Config from an env lookup (useful in tests).
func ConfigFromEnv(get func(string) string) Config {
	endpoint := strings.TrimSpace(get("R2_ENDPOINT"))
	if endpoint == "" {
		if accountID := strings.TrimSpace(get("R2_ACCOUNT_ID")); accountID != "" {
			endpoint = "https://" + accountID + ".r2.cloudflarestorage.com"
		}
	}
	ttl := DefaultSignedURLTTL
	if raw := strings.TrimSpace(get("R2_SIGNED_URL_TTL_SECONDS")); raw != "" {
		if seconds, err := strconv.Atoi(raw); err == nil {
			ttl = clampTTL(time.Duration(seconds) * time.Second)
		}
	}
	return Config{
		Mode:          normalizeMode(get("R2_STORAGE_MODE")),
		Endpoint:      endpoint,
		AccessKey:     strings.TrimSpace(get("R2_ACCESS_KEY_ID")),
		SecretKey:     strings.TrimSpace(get("R2_SECRET_ACCESS_KEY")),
		Region:        "auto",
		BucketCVs:     strings.TrimSpace(get("R2_BUCKET_CVS")),
		BucketExports: strings.TrimSpace(get("R2_BUCKET_EXPORTS")),
		BucketBackups: strings.TrimSpace(get("R2_BUCKET_BACKUPS")),
		SignedURLTTL:  ttl,
	}
}

func normalizeMode(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case ModeLive:
		return ModeLive
	case ModeDisabled:
		return ModeDisabled
	default:
		return ModeTest
	}
}

func clampTTL(ttl time.Duration) time.Duration {
	if ttl <= 0 {
		return DefaultSignedURLTTL
	}
	if ttl < MinSignedURLTTL {
		return MinSignedURLTTL
	}
	if ttl > MaxSignedURLTTL {
		return MaxSignedURLTTL
	}
	return ttl
}

func (c Config) configured() bool {
	return c.Endpoint != "" && c.AccessKey != "" && c.SecretKey != ""
}

func (c Config) bucket(kind string) (string, error) {
	switch kind {
	case KindCVs:
		if c.BucketCVs == "" {
			return "", ErrUnconfigured
		}
		return c.BucketCVs, nil
	case KindExports:
		if c.BucketExports == "" {
			return "", ErrUnconfigured
		}
		return c.BucketExports, nil
	case KindBackups:
		if c.BucketBackups == "" {
			return "", ErrUnconfigured
		}
		return c.BucketBackups, nil
	default:
		return "", &ValidationError{Code: "unsupported_object_kind"}
	}
}

// Observer receives safe storage error codes for Prometheus metrics.
type Observer interface {
	RecordStorageError(operation, code string)
}

// Option customizes a Store.
type Option func(*Store)

// WithHTTPClient injects an HTTP client (tests use httptest transports).
func WithHTTPClient(client *http.Client) Option {
	return func(s *Store) {
		if client != nil {
			s.client = client
		}
	}
}

// WithObserver wires storage error metrics.
func WithObserver(observer Observer) Option {
	return func(s *Store) {
		s.observer = observer
	}
}

// WithNow injects a clock for deterministic presigned URL tests.
func WithNow(now func() time.Time) Option {
	return func(s *Store) {
		if now != nil {
			s.now = now
		}
	}
}

type memoryObject struct {
	data        []byte
	contentType string
	modified    time.Time
}

// Store is the R2 object storage adapter.
type Store struct {
	cfg      Config
	client   *http.Client
	observer Observer
	now      func() time.Time
	mu       sync.Mutex
	memory   map[string]memoryObject
}

// New constructs a Store. Mode live validates credentials per operation.
func New(cfg Config, opts ...Option) *Store {
	if cfg.Region == "" {
		cfg.Region = "auto"
	}
	if cfg.SignedURLTTL <= 0 {
		cfg.SignedURLTTL = DefaultSignedURLTTL
	}
	cfg.SignedURLTTL = clampTTL(cfg.SignedURLTTL)
	cfg.Mode = normalizeMode(cfg.Mode)
	s := &Store{
		cfg:    cfg,
		client: &http.Client{Timeout: 15 * time.Second},
		now:    time.Now,
		memory: make(map[string]memoryObject),
	}
	for _, opt := range opts {
		opt(s)
	}
	return s
}

// FromEnv constructs a Store from the process environment.
func FromEnv(opts ...Option) *Store {
	return New(LoadConfig(), opts...)
}

// Mode reports live, test, or disabled.
func (s *Store) Mode() string { return s.cfg.Mode }

// Config returns a copy of the store configuration (contains secrets; never log).
func (s *Store) Config() Config { return s.cfg }

func (s *Store) recordError(operation string, err error) {
	if s.observer == nil || err == nil {
		return
	}
	s.observer.RecordStorageError(operation, ErrorCode(err))
}

// ErrorCode returns a safe code for a storage error.
func ErrorCode(err error) string {
	if err == nil {
		return ""
	}
	var validation *ValidationError
	if errors.As(err, &validation) {
		return validation.Code
	}
	switch {
	case errors.Is(err, ErrNotFound):
		return "object_not_found"
	case errors.Is(err, ErrAccessDenied):
		return "storage_access_denied"
	case errors.Is(err, ErrUnavailable):
		return "storage_unavailable"
	case errors.Is(err, ErrDisabled):
		return "storage_disabled"
	case errors.Is(err, ErrUnconfigured):
		return "storage_unconfigured"
	case errors.Is(err, ErrTooLarge):
		return "file_too_large"
	default:
		return "storage_error"
	}
}

// ValidateUpload validates kind/content type/size and returns normalized MIME.
func ValidateUpload(kind, contentType string, sizeBytes int64) (string, error) {
	normalized := strings.ToLower(strings.TrimSpace(strings.Split(contentType, ";")[0]))
	allowed, ok := allowedContentTypes[kind]
	if !ok {
		return "", &ValidationError{Code: "unsupported_object_kind"}
	}
	if _, ok := allowed[normalized]; !ok {
		return "", &ValidationError{Code: "unsupported_content_type"}
	}
	if sizeBytes <= 0 {
		return "", &ValidationError{Code: "invalid_size"}
	}
	if sizeBytes > maxObjectBytes[kind] {
		return "", ErrTooLarge
	}
	return normalized, nil
}

// BuildObjectKey returns kind/user_id/uuid.ext after validating ids and MIME.
func BuildObjectKey(kind, userID, objectID, contentType string) (string, error) {
	if _, ok := allowedContentTypes[kind]; !ok {
		return "", &ValidationError{Code: "unsupported_object_kind"}
	}
	user, err := uuid.Parse(strings.TrimSpace(userID))
	if err != nil {
		return "", &ValidationError{Code: "invalid_object_ids"}
	}
	object, err := uuid.Parse(strings.TrimSpace(objectID))
	if err != nil {
		return "", &ValidationError{Code: "invalid_object_ids"}
	}
	normalized := strings.ToLower(strings.TrimSpace(strings.Split(contentType, ";")[0]))
	ext, ok := allowedContentTypes[kind][normalized]
	if !ok {
		return "", &ValidationError{Code: "unsupported_content_type"}
	}
	return kind + "/" + user.String() + "/" + object.String() + ext, nil
}

// ValidateOwnedKey checks the key is safe and under kind/userID/.
func ValidateOwnedKey(kind, userID, key string) error {
	if _, ok := allowedContentTypes[kind]; !ok {
		return &ValidationError{Code: "unsupported_object_kind"}
	}
	if err := validateKeySyntax(key); err != nil {
		return err
	}
	prefix := kind + "/" + userID + "/"
	if !strings.HasPrefix(key, prefix) || len(key) == len(prefix) {
		return &ValidationError{Code: "object_key_not_owned"}
	}
	return nil
}

func validateKeySyntax(key string) error {
	if key == "" || len(key) > 1024 || strings.HasPrefix(key, "/") {
		return &ValidationError{Code: "invalid_object_key"}
	}
	for _, part := range strings.Split(key, "/") {
		if part == "" || part == "." || part == ".." {
			return &ValidationError{Code: "invalid_object_key"}
		}
	}
	for _, r := range key {
		if !((r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') ||
			(r >= '0' && r <= '9') || r == '.' || r == '_' || r == '-' || r == '/') {
			return &ValidationError{Code: "invalid_object_key"}
		}
	}
	return nil
}

// ObjectInfo is one listed object (safe metadata only).
type ObjectInfo struct {
	Key          string
	SizeBytes    int64
	LastModified time.Time
}

// PresignedRequest is returned to clients; never log URL or headers.
type PresignedRequest struct {
	URL       string            `json:"url"`
	Method    string            `json:"method"`
	Headers   map[string]string `json:"headers"`
	ExpiresAt time.Time         `json:"expires_at"`
	ExpiresIn int               `json:"expires_in"`
}

func (s *Store) ensureLiveReady(kind string) (string, error) {
	if s.cfg.Mode == ModeDisabled {
		return "", ErrDisabled
	}
	if s.cfg.Mode != ModeLive {
		bucket, err := s.cfg.bucket(kind)
		if err != nil {
			return kind, nil
		}
		return bucket, nil
	}
	if !s.cfg.configured() {
		return "", ErrUnconfigured
	}
	return s.cfg.bucket(kind)
}

func (s *Store) objectURL(bucket, key string) (string, error) {
	parsed, err := url.Parse(s.cfg.Endpoint)
	if err != nil || parsed.Scheme == "" || parsed.Host == "" {
		return "", ErrUnconfigured
	}
	parts := strings.Split(key, "/")
	for i := range parts {
		parts[i] = url.PathEscape(parts[i])
	}
	base := strings.TrimRight(s.cfg.Endpoint, "/")
	return base + "/" + url.PathEscape(bucket) + "/" + strings.Join(parts, "/"), nil
}

// PresignPut returns a short-lived presigned PUT URL requiring content-type and
// If-None-Match: * so an existing object is never overwritten.
func (s *Store) PresignPut(
	ctx context.Context,
	kind, userID, key, contentType string,
	sizeBytes int64,
	ttl time.Duration,
) (PresignedRequest, error) {
	_ = ctx
	req, err := s.presignPut(kind, userID, key, contentType, sizeBytes, ttl)
	if err != nil {
		s.recordError("presign_put", err)
	}
	return req, err
}

func (s *Store) presignPut(
	kind, userID, key, contentType string,
	sizeBytes int64,
	ttl time.Duration,
) (PresignedRequest, error) {
	if err := ValidateOwnedKey(kind, userID, key); err != nil {
		return PresignedRequest{}, err
	}
	normalized, err := ValidateUpload(kind, contentType, sizeBytes)
	if err != nil {
		return PresignedRequest{}, err
	}
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return PresignedRequest{}, err
	}
	if s.cfg.Mode == ModeDisabled {
		return PresignedRequest{}, ErrDisabled
	}
	ttl = s.resolvedTTL(ttl)
	now := s.now().UTC()
	expiresAt := now.Add(ttl)
	headers := map[string]string{"Content-Type": normalized, "If-None-Match": "*"}
	if s.cfg.Mode == ModeTest {
		return PresignedRequest{
			URL:       "memory://" + bucket + "/" + key + "?expires=" + strconv.Itoa(int(ttl.Seconds())),
			Method:    http.MethodPut,
			Headers:   headers,
			ExpiresAt: expiresAt,
			ExpiresIn: int(ttl.Seconds()),
		}, nil
	}
	rawURL, err := s.objectURL(bucket, key)
	if err != nil {
		return PresignedRequest{}, err
	}
	_, signedURL := signV4(sigV4Input{
		method:    http.MethodPut,
		rawURL:    rawURL,
		accessKey: s.cfg.AccessKey,
		secretKey: s.cfg.SecretKey,
		region:    s.cfg.Region,
		service:   "s3",
		now:       now,
		headers:   headers,
		presign:   true,
		expires:   int(ttl.Seconds()),
	})
	if signedURL == "" {
		return PresignedRequest{}, ErrUnavailable
	}
	return PresignedRequest{
		URL:       signedURL,
		Method:    http.MethodPut,
		Headers:   headers,
		ExpiresAt: expiresAt,
		ExpiresIn: int(ttl.Seconds()),
	}, nil
}

// PresignGet returns a short-lived presigned GET URL for an owned key.
func (s *Store) PresignGet(
	ctx context.Context,
	kind, userID, key string,
	ttl time.Duration,
) (PresignedRequest, error) {
	_ = ctx
	req, err := s.presignGet(kind, userID, key, ttl)
	if err != nil {
		s.recordError("presign_get", err)
	}
	return req, err
}

func (s *Store) presignGet(kind, userID, key string, ttl time.Duration) (PresignedRequest, error) {
	if err := ValidateOwnedKey(kind, userID, key); err != nil {
		return PresignedRequest{}, err
	}
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return PresignedRequest{}, err
	}
	ttl = s.resolvedTTL(ttl)
	now := s.now().UTC()
	expiresAt := now.Add(ttl)
	if s.cfg.Mode == ModeTest {
		return PresignedRequest{
			URL:       "memory://" + bucket + "/" + key + "?expires=" + strconv.Itoa(int(ttl.Seconds())),
			Method:    http.MethodGet,
			Headers:   map[string]string{},
			ExpiresAt: expiresAt,
			ExpiresIn: int(ttl.Seconds()),
		}, nil
	}
	rawURL, err := s.objectURL(bucket, key)
	if err != nil {
		return PresignedRequest{}, err
	}
	_, signedURL := signV4(sigV4Input{
		method:    http.MethodGet,
		rawURL:    rawURL,
		accessKey: s.cfg.AccessKey,
		secretKey: s.cfg.SecretKey,
		region:    s.cfg.Region,
		service:   "s3",
		now:       now,
		presign:   true,
		expires:   int(ttl.Seconds()),
	})
	if signedURL == "" {
		return PresignedRequest{}, ErrUnavailable
	}
	return PresignedRequest{
		URL:       signedURL,
		Method:    http.MethodGet,
		Headers:   map[string]string{},
		ExpiresAt: expiresAt,
		ExpiresIn: int(ttl.Seconds()),
	}, nil
}

func (s *Store) resolvedTTL(ttl time.Duration) time.Duration {
	if ttl <= 0 {
		ttl = s.cfg.SignedURLTTL
	}
	return clampTTL(ttl)
}

func (s *Store) signedHeaders(method, rawURL, payloadHash string, contentType string) map[string]string {
	headers := map[string]string{}
	if contentType != "" {
		headers["content-type"] = contentType
	}
	signed, _ := signV4(sigV4Input{
		method:      method,
		rawURL:      rawURL,
		accessKey:   s.cfg.AccessKey,
		secretKey:   s.cfg.SecretKey,
		region:      s.cfg.Region,
		service:     "s3",
		payloadHash: payloadHash,
		now:         s.now().UTC(),
		headers:     headers,
	})
	return signed
}

func (s *Store) httpError(response *http.Response) error {
	if response.StatusCode == http.StatusNotFound {
		return ErrNotFound
	}
	if response.StatusCode == http.StatusUnauthorized || response.StatusCode == http.StatusForbidden {
		return ErrAccessDenied
	}
	if response.StatusCode == http.StatusTooManyRequests || response.StatusCode >= 500 {
		return ErrUnavailable
	}
	if response.StatusCode >= 400 {
		return &ValidationError{Code: "storage_request_failed"}
	}
	return nil
}

// Put uploads bytes (used by staging smoke tooling and tests; not DB data).
func (s *Store) Put(ctx context.Context, kind, key string, data []byte, contentType string) error {
	err := s.put(ctx, kind, key, data, contentType)
	if err != nil {
		s.recordError("put", err)
	}
	return err
}

func (s *Store) put(ctx context.Context, kind, key string, data []byte, contentType string) error {
	if err := validateKeySyntax(key); err != nil {
		return err
	}
	normalized, err := ValidateUpload(kind, contentType, int64(len(data)))
	if err != nil {
		return err
	}
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return err
	}
	if s.cfg.Mode == ModeTest {
		s.mu.Lock()
		defer s.mu.Unlock()
		copied := append([]byte(nil), data...)
		s.memory[kind+"/"+key] = memoryObject{data: copied, contentType: normalized, modified: s.now().UTC()}
		return nil
	}
	rawURL, err := s.objectURL(bucket, key)
	if err != nil {
		return err
	}
	digest := sha256.Sum256(data)
	payloadHash := hex.EncodeToString(digest[:])
	headers := s.signedHeaders(http.MethodPut, rawURL, payloadHash, normalized)
	req, err := http.NewRequestWithContext(ctx, http.MethodPut, rawURL, bytes.NewReader(data))
	if err != nil {
		return ErrUnavailable
	}
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return ErrUnavailable
	}
	defer resp.Body.Close()
	return s.httpError(resp)
}

// Get downloads an object with a bounded size.
func (s *Store) Get(ctx context.Context, kind, key string, maxBytes int64) ([]byte, error) {
	data, err := s.get(ctx, kind, key, maxBytes)
	if err != nil {
		s.recordError("get", err)
	}
	return data, err
}

func (s *Store) get(ctx context.Context, kind, key string, maxBytes int64) ([]byte, error) {
	if err := validateKeySyntax(key); err != nil {
		return nil, err
	}
	if maxBytes <= 0 {
		maxBytes = maxObjectBytes[kind]
	}
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return nil, err
	}
	if s.cfg.Mode == ModeTest {
		s.mu.Lock()
		defer s.mu.Unlock()
		entry, ok := s.memory[kind+"/"+key]
		if !ok {
			return nil, ErrNotFound
		}
		if int64(len(entry.data)) > maxBytes {
			return nil, ErrTooLarge
		}
		return append([]byte(nil), entry.data...), nil
	}
	rawURL, err := s.objectURL(bucket, key)
	if err != nil {
		return nil, err
	}
	headers := s.signedHeaders(http.MethodGet, rawURL, emptySHA256, "")
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
	if err != nil {
		return nil, ErrUnavailable
	}
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return nil, ErrUnavailable
	}
	defer resp.Body.Close()
	if statusErr := s.httpError(resp); statusErr != nil {
		return nil, statusErr
	}
	if resp.ContentLength > maxBytes {
		return nil, ErrTooLarge
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, maxBytes+1))
	if err != nil {
		return nil, ErrUnavailable
	}
	if int64(len(data)) > maxBytes {
		return nil, ErrTooLarge
	}
	return data, nil
}

// Delete removes one object; 404 is treated as already deleted.
func (s *Store) Delete(ctx context.Context, kind, key string) error {
	err := s.delete(ctx, kind, key)
	if err != nil {
		s.recordError("delete", err)
	}
	return err
}

func (s *Store) delete(ctx context.Context, kind, key string) error {
	if err := validateKeySyntax(key); err != nil {
		return err
	}
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return err
	}
	if s.cfg.Mode == ModeTest {
		s.mu.Lock()
		defer s.mu.Unlock()
		delete(s.memory, kind+"/"+key)
		return nil
	}
	rawURL, err := s.objectURL(bucket, key)
	if err != nil {
		return err
	}
	headers := s.signedHeaders(http.MethodDelete, rawURL, emptySHA256, "")
	req, err := http.NewRequestWithContext(ctx, http.MethodDelete, rawURL, nil)
	if err != nil {
		return ErrUnavailable
	}
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return ErrUnavailable
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusNotFound {
		return nil
	}
	return s.httpError(resp)
}

type listBucketResult struct {
	IsTruncated           bool   `xml:"IsTruncated"`
	NextContinuationToken string `xml:"NextContinuationToken"`
	Contents              []struct {
		Key          string `xml:"Key"`
		Size         int64  `xml:"Size"`
		LastModified string `xml:"LastModified"`
	} `xml:"Contents"`
}

// ListObjects lists objects under a prefix (used by cleanup/account deletion).
func (s *Store) ListObjects(ctx context.Context, kind, prefix string) ([]ObjectInfo, error) {
	items, err := s.listObjects(ctx, kind, prefix)
	if err != nil {
		s.recordError("list", err)
	}
	return items, err
}

func (s *Store) listObjects(ctx context.Context, kind, prefix string) ([]ObjectInfo, error) {
	bucket, err := s.ensureLiveReady(kind)
	if err != nil {
		return nil, err
	}
	if s.cfg.Mode == ModeTest {
		s.mu.Lock()
		defer s.mu.Unlock()
		items := make([]ObjectInfo, 0)
		for composite, entry := range s.memory {
			if !strings.HasPrefix(composite, kind+"/") {
				continue
			}
			key := strings.TrimPrefix(composite, kind+"/")
			if strings.HasPrefix(key, prefix) {
				items = append(items, ObjectInfo{
					Key:          key,
					SizeBytes:    int64(len(entry.data)),
					LastModified: entry.modified,
				})
			}
		}
		return items, nil
	}
	items := make([]ObjectInfo, 0)
	token := ""
	for {
		query := url.Values{}
		query.Set("list-type", "2")
		query.Set("max-keys", "1000")
		if prefix != "" {
			query.Set("prefix", prefix)
		}
		if token != "" {
			query.Set("continuation-token", token)
		}
		base := strings.TrimRight(s.cfg.Endpoint, "/") + "/" + url.PathEscape(bucket)
		rawURL := base + "?" + strings.ReplaceAll(query.Encode(), "+", "%20")
		headers := s.signedHeaders(http.MethodGet, rawURL, emptySHA256, "")
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, rawURL, nil)
		if err != nil {
			return nil, ErrUnavailable
		}
		for name, value := range headers {
			req.Header.Set(name, value)
		}
		resp, err := s.client.Do(req)
		if err != nil {
			return nil, ErrUnavailable
		}
		body, readErr := io.ReadAll(io.LimitReader(resp.Body, 4*1024*1024))
		resp.Body.Close()
		if readErr != nil {
			return nil, ErrUnavailable
		}
		if statusErr := s.httpError(resp); statusErr != nil {
			return nil, statusErr
		}
		var page listBucketResult
		if err := xml.Unmarshal(body, &page); err != nil {
			return nil, ErrUnavailable
		}
		for _, entry := range page.Contents {
			modified, _ := time.Parse(time.RFC3339, entry.LastModified)
			items = append(items, ObjectInfo{
				Key:          entry.Key,
				SizeBytes:    entry.Size,
				LastModified: modified,
			})
		}
		if !page.IsTruncated || page.NextContinuationToken == "" {
			return items, nil
		}
		token = page.NextContinuationToken
	}
}

// DeletePrefix removes all objects under an owned prefix.
func (s *Store) DeletePrefix(ctx context.Context, kind, prefix string) (int, error) {
	items, err := s.listObjects(ctx, kind, prefix)
	if err != nil {
		s.recordError("delete_prefix", err)
		return 0, err
	}
	deleted := 0
	for _, item := range items {
		if err := s.delete(ctx, kind, item.Key); err != nil {
			s.recordError("delete_prefix", err)
			return deleted, err
		}
		deleted++
	}
	return deleted, nil
}

// DeleteUserObjects removes all CV/export objects owned by a deleted account.
func (s *Store) DeleteUserObjects(ctx context.Context, userID string) error {
	if s.cfg.Mode == ModeDisabled {
		return nil
	}
	parsedUser, err := uuid.Parse(strings.TrimSpace(userID))
	if err != nil {
		return &ValidationError{Code: "invalid_user_id"}
	}
	user := parsedUser.String()
	var errs []error
	if _, err := s.DeletePrefix(ctx, KindCVs, KindCVs+"/"+user+"/"); err != nil {
		errs = append(errs, err)
	}
	if s.cfg.BucketExports != "" || s.cfg.Mode == ModeTest {
		if _, err := s.DeletePrefix(ctx, KindExports, KindExports+"/"+user+"/"); err != nil && !errors.Is(err, ErrUnconfigured) {
			errs = append(errs, err)
		}
	}
	return errors.Join(errs...)
}

// PresignURLSigner exposes deterministic signing for tests without exposing secrets.
func PresignURLSigner(
	method, rawURL, accessKey, secretKey, region string,
	expires int,
	headers map[string]string,
	now time.Time,
) (string, error) {
	if accessKey == "" || secretKey == "" || rawURL == "" {
		return "", ErrUnconfigured
	}
	if expires <= 0 || expires > int(MaxSignedURLTTL.Seconds()) {
		expires = int(DefaultSignedURLTTL.Seconds())
	}
	_, signed := signV4(sigV4Input{
		method:    method,
		rawURL:    rawURL,
		accessKey: accessKey,
		secretKey: secretKey,
		region:    region,
		service:   "s3",
		now:       now,
		headers:   headers,
		presign:   true,
		expires:   expires,
	})
	if signed == "" {
		return "", fmt.Errorf("could not presign url")
	}
	return signed, nil
}

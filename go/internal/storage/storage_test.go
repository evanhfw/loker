package storage

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type fakeObserver struct {
	mu    sync.Mutex
	calls []string
}

func (f *fakeObserver) RecordStorageError(operation, code string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls = append(f.calls, operation+":"+code)
}

func testStore(mode string, obs Observer) *Store {
	cfg := Config{
		Mode:          mode,
		Endpoint:      "https://account.r2.cloudflarestorage.com",
		AccessKey:     "testaccess",
		SecretKey:     "testsecret",
		Region:        "auto",
		BucketCVs:     "loker-cvs",
		BucketExports: "loker-exports",
		BucketBackups: "loker-backups",
		SignedURLTTL:  5 * time.Minute,
	}
	opts := []Option{WithNow(func() time.Time {
		return time.Date(2026, 12, 19, 10, 11, 12, 0, time.UTC)
	})}
	if obs != nil {
		opts = append(opts, WithObserver(obs))
	}
	return New(cfg, opts...)
}

func TestConfigDefaultsToSafeTestModeAndClampsTTL(t *testing.T) {
	cfg := ConfigFromEnv(func(string) string { return "" })
	if cfg.Mode != ModeTest {
		t.Fatalf("default mode = %q, want test", cfg.Mode)
	}
	cfg = ConfigFromEnv(func(key string) string {
		switch key {
		case "R2_ACCOUNT_ID":
			return "acct123"
		case "R2_STORAGE_MODE":
			return "bogus"
		case "R2_SIGNED_URL_TTL_SECONDS":
			return "99999"
		case "R2_BUCKET_CVS":
			return "loker-cvs"
		}
		return ""
	})
	if cfg.Endpoint != "https://acct123.r2.cloudflarestorage.com" || cfg.Mode != ModeTest {
		t.Fatalf("unexpected config: %+v", cfg)
	}
	if cfg.SignedURLTTL != MaxSignedURLTTL {
		t.Fatalf("ttl = %v, want %v", cfg.SignedURLTTL, MaxSignedURLTTL)
	}
}

func TestUploadValidationAndObjectKeyScheme(t *testing.T) {
	userID := "11111111-1111-4111-8111-111111111111"
	objectID := "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
	key, err := BuildObjectKey(KindCVs, userID, objectID, "application/pdf")
	if err != nil {
		t.Fatalf("build key: %v", err)
	}
	if key != "cvs/"+userID+"/"+objectID+".pdf" {
		t.Fatalf("key = %q", key)
	}
	if err := ValidateOwnedKey(KindCVs, userID, key); err != nil {
		t.Fatalf("owned key rejected: %v", err)
	}
	if err := ValidateOwnedKey(KindCVs, "22222222-2222-4222-8222-222222222222", key); err == nil {
		t.Fatal("cross-user key accepted")
	}
	if err := ValidateOwnedKey(KindExports, userID, key); err == nil {
		t.Fatal("wrong kind key accepted")
	}
	if err := ValidateOwnedKey(KindCVs, userID, "cvs/"+userID+"/../escape.pdf"); err == nil {
		t.Fatal("traversal key accepted")
	}
	for _, tc := range []struct {
		kind, contentType string
		size              int64
		wantErr           bool
	}{
		{KindCVs, "application/pdf", 10, false},
		{KindCVs, "text/plain", 10, true},
		{KindCVs, "", 10, true},
		{KindCVs, "application/pdf", 0, true},
		{KindCVs, "application/pdf", MaxCVBytes + 1, true},
		{KindExports, "application/zip", 10, false},
		{KindBackups, "application/octet-stream", 10, false},
		{"unknown", "application/pdf", 10, true},
	} {
		_, err := ValidateUpload(tc.kind, tc.contentType, tc.size)
		if (err != nil) != tc.wantErr {
			t.Errorf("ValidateUpload(%q,%q,%d) err=%v wantErr=%v", tc.kind, tc.contentType, tc.size, err, tc.wantErr)
		}
	}
}

func TestPresignPutAndGetLiveAreShortLivedAndOwned(t *testing.T) {
	store := testStore(ModeLive, nil)
	userID := "11111111-1111-4111-8111-111111111111"
	key := "cvs/" + userID + "/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa.pdf"
	put, err := store.PresignPut(context.Background(), KindCVs, userID, key, "application/pdf", 1234, 0)
	if err != nil {
		t.Fatalf("presign put: %v", err)
	}
	if put.Method != http.MethodPut || put.ExpiresIn != 300 {
		t.Fatalf("unexpected put request: %+v", put)
	}
	if !strings.Contains(put.URL, "X-Amz-Algorithm=AWS4-HMAC-SHA256") ||
		!strings.Contains(put.URL, "X-Amz-Expires=300") ||
		!strings.Contains(put.URL, "X-Amz-Signature=") {
		t.Fatalf("missing presign params: %s", put.URL)
	}
	if strings.Contains(put.URL, "testsecret") || strings.Contains(put.URL, "testaccess/") {
		t.Fatalf("presigned URL leaked secret material: %s", put.URL)
	}
	if put.Headers["If-None-Match"] != "*" || put.Headers["Content-Type"] != "application/pdf" {
		t.Fatalf("unexpected headers: %+v", put.Headers)
	}
	if strings.Contains(put.URL, "if-none-match") && !strings.Contains(put.URL, "X-Amz-SignedHeaders=content-type%3Bhost%3Bif-none-match") {
		t.Fatalf("headers not signed in canonical order: %s", put.URL)
	}
	get, err := store.PresignGet(context.Background(), KindCVs, userID, key, 10*time.Minute)
	if err != nil {
		t.Fatalf("presign get: %v", err)
	}
	if get.Method != http.MethodGet || get.ExpiresIn != 600 || strings.Contains(get.URL, "testsecret") {
		t.Fatalf("unexpected get request: %+v", get)
	}
	if _, err := store.PresignGet(context.Background(), KindCVs, "other-user", key, 0); ErrorCode(err) != "object_key_not_owned" {
		t.Fatalf("cross-user presign err = %v", err)
	}
	// TTL is clamped to the 15 minute maximum.
	clamped, err := store.PresignGet(context.Background(), KindCVs, userID, key, time.Hour)
	if err != nil || clamped.ExpiresIn != 900 {
		t.Fatalf("clamped ttl = %d err=%v", clamped.ExpiresIn, err)
	}
}

func TestMemoryModeNeverCallsNetworkAndDeletesOwnedObjects(t *testing.T) {
	obs := &fakeObserver{}
	store := testStore(ModeTest, obs)
	ctx := context.Background()
	userID := "11111111-1111-4111-8111-111111111111"
	key, err := BuildObjectKey(KindCVs, userID, "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "application/pdf")
	if err != nil {
		t.Fatalf("build key: %v", err)
	}
	if err := store.Put(ctx, KindCVs, key, []byte("%PDF-1.4 sample"), "application/pdf"); err != nil {
		t.Fatalf("put: %v", err)
	}
	data, err := store.Get(ctx, KindCVs, key, 0)
	if err != nil || string(data) != "%PDF-1.4 sample" {
		t.Fatalf("get = %q err=%v", data, err)
	}
	items, err := store.ListObjects(ctx, KindCVs, "cvs/"+userID+"/")
	if err != nil || len(items) != 1 {
		t.Fatalf("list = %+v err=%v", items, err)
	}
	exportKey, _ := BuildObjectKey(KindExports, userID, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "application/zip")
	if err := store.Put(ctx, KindExports, exportKey, []byte("PK"), "application/zip"); err != nil {
		t.Fatalf("put export: %v", err)
	}
	if err := store.DeleteUserObjects(ctx, userID); err != nil {
		t.Fatalf("delete user objects: %v", err)
	}
	if _, err := store.Get(ctx, KindCVs, key, 0); err != ErrNotFound {
		t.Fatalf("expected not found, got %v", err)
	}
	if _, err := store.Get(ctx, KindExports, exportKey, 0); err != ErrNotFound {
		t.Fatalf("expected export deleted, got %v", err)
	}
	// Disabled mode fails closed and records a safe metric code.
	disabled := testStore(ModeDisabled, obs)
	if _, err := disabled.PresignGet(ctx, KindCVs, userID, key, 0); ErrorCode(err) != "storage_disabled" {
		t.Fatalf("disabled presign err = %v", err)
	}
	if len(obs.calls) == 0 || !strings.Contains(strings.Join(obs.calls, ","), "presign_get:storage_disabled") {
		t.Fatalf("observer calls = %v", obs.calls)
	}
}

func TestLiveHTTPMapsErrorsAndDeletes(t *testing.T) {
	var mu sync.Mutex
	methods := []string{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		methods = append(methods, r.Method+" "+r.URL.Path)
		mu.Unlock()
		if !strings.HasPrefix(r.Header.Get("Authorization"), "AWS4-HMAC-SHA256 ") {
			t.Errorf("missing signature: %v", r.Header)
		}
		switch {
		case r.Method == http.MethodDelete && strings.HasSuffix(r.URL.Path, "/missing.pdf"):
			w.WriteHeader(http.StatusNotFound)
		case r.Method == http.MethodDelete && strings.HasSuffix(r.URL.Path, "/forbidden.pdf"):
			w.WriteHeader(http.StatusForbidden)
		case r.Method == http.MethodDelete && strings.HasSuffix(r.URL.Path, "/down.pdf"):
			w.WriteHeader(http.StatusServiceUnavailable)
		case r.Method == http.MethodGet:
			w.Header().Set("Content-Type", "application/xml")
			_, _ = w.Write([]byte(`<ListBucketResult><IsTruncated>false</IsTruncated><Contents><Key>cvs/user/a.pdf</Key><Size>12</Size><LastModified>2026-12-19T10:00:00Z</LastModified></Contents></ListBucketResult>`))
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	}))
	defer server.Close()
	obs := &fakeObserver{}
	cfg := Config{
		Mode: ModeLive, Endpoint: server.URL, AccessKey: "access", SecretKey: "secret",
		Region: "auto", BucketCVs: "loker-cvs", BucketExports: "loker-exports",
	}
	store := New(cfg, WithHTTPClient(server.Client()), WithObserver(obs))
	ctx := context.Background()
	if err := store.Delete(ctx, KindCVs, "cvs/user/missing.pdf"); err != nil {
		t.Fatalf("404 delete should be idempotent: %v", err)
	}
	if err := store.Delete(ctx, KindCVs, "cvs/user/forbidden.pdf"); ErrorCode(err) != "storage_access_denied" {
		t.Fatalf("403 code = %v", err)
	}
	if err := store.Delete(ctx, KindCVs, "cvs/user/down.pdf"); ErrorCode(err) != "storage_unavailable" {
		t.Fatalf("503 code = %v", err)
	}
	items, err := store.ListObjects(ctx, KindCVs, "cvs/user/")
	if err != nil || len(items) != 1 || items[0].Key != "cvs/user/a.pdf" {
		t.Fatalf("list = %+v err=%v", items, err)
	}
	if got := strings.Join(obs.calls, ","); !strings.Contains(got, "delete:storage_access_denied") || !strings.Contains(got, "delete:storage_unavailable") {
		t.Fatalf("observer calls = %v", obs.calls)
	}
}

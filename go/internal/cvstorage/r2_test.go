package cvstorage

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestR2StorePutAndDelete(t *testing.T) {
	var puts int
	var deleted string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodPut:
			puts++
			if !strings.HasPrefix(r.Header.Get("Authorization"), "AWS4-HMAC-SHA256 Credential=access-key/") {
				t.Errorf("missing SigV4 authorization: %q", r.Header.Get("Authorization"))
			}
			if len(r.Header.Get("X-Amz-Content-Sha256")) != 64 {
				t.Errorf("unexpected payload hash: %q", r.Header.Get("X-Amz-Content-Sha256"))
			}
			body, _ := io.ReadAll(r.Body)
			if string(body) != "%PDF-1.7 test" {
				t.Errorf("unexpected body: %q", body)
			}
			if r.Header.Get("Content-Type") != "application/pdf" {
				t.Errorf("content type = %q", r.Header.Get("Content-Type"))
			}
			if r.URL.Path != "/loker-cvs/cvs/user-1/doc.pdf" {
				t.Errorf("path = %q", r.URL.Path)
			}
			w.WriteHeader(http.StatusOK)
		case http.MethodDelete:
			deleted = r.URL.Path
			w.WriteHeader(http.StatusNotFound)
		default:
			t.Errorf("unexpected method %s", r.Method)
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
	}))
	defer server.Close()

	store := NewR2Store(Config{
		Endpoint:  server.URL,
		Bucket:    "loker-cvs",
		AccessKey: "access-key",
		SecretKey: "secret-key",
	}, server.Client())
	store.now = func() time.Time { return time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC) }

	if !store.Configured() {
		t.Fatal("store should be configured")
	}
	if err := store.Put(context.Background(), "cvs/user-1/doc.pdf", []byte("%PDF-1.7 test"), "application/pdf"); err != nil {
		t.Fatalf("put: %v", err)
	}
	if puts != 1 {
		t.Fatalf("puts = %d, want 1", puts)
	}
	if err := store.Delete(context.Background(), "cvs/user-1/doc.pdf"); err != nil {
		t.Fatalf("delete missing object should succeed: %v", err)
	}
	if deleted != "/loker-cvs/cvs/user-1/doc.pdf" {
		t.Fatalf("delete path = %q", deleted)
	}
	if err := store.Put(context.Background(), "../escape.pdf", []byte("x"), "application/pdf"); err == nil {
		t.Fatal("expected invalid key error")
	}
}

func TestR2StoreFailuresAndUnconfigured(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer server.Close()
	store := NewR2Store(Config{
		Endpoint:  server.URL,
		Bucket:    "loker-cvs",
		AccessKey: "access-key",
		SecretKey: "secret-key",
	}, server.Client())
	if err := store.Put(context.Background(), "cvs/u/a.pdf", []byte("x"), "application/pdf"); err == nil {
		t.Fatal("expected error on 500")
	}
	unconfigured := NewR2Store(Config{}, nil)
	if unconfigured.Configured() {
		t.Fatal("empty config must not be configured")
	}
	if err := unconfigured.Put(context.Background(), "cvs/u/a.pdf", []byte("x"), "application/pdf"); err == nil {
		t.Fatal("expected error when unconfigured")
	}
}

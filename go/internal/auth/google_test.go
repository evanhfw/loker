package auth

import (
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/json"
	"math/big"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"
)

func signTestJWT(t *testing.T, key *rsa.PrivateKey, kid, alg string, claims any) string {
	t.Helper()
	headerBytes, err := json.Marshal(map[string]string{"alg": alg, "kid": kid, "typ": "JWT"})
	if err != nil {
		t.Fatalf("marshal header: %v", err)
	}
	payloadBytes, err := json.Marshal(claims)
	if err != nil {
		t.Fatalf("marshal claims: %v", err)
	}
	signingInput := b64.EncodeToString(headerBytes) + "." + b64.EncodeToString(payloadBytes)
	if alg == "none" {
		return signingInput + "."
	}
	digest := sha256.Sum256([]byte(signingInput))
	sig, err := rsa.SignPKCS1v15(rand.Reader, key, crypto.SHA256, digest[:])
	if err != nil {
		t.Fatalf("sign jwt: %v", err)
	}
	return signingInput + "." + b64.EncodeToString(sig)
}

func testJWK(kid string, pub *rsa.PublicKey) map[string]any {
	return map[string]any{
		"kty": "RSA",
		"kid": kid,
		"alg": "RS256",
		"use": "sig",
		"n":   b64.EncodeToString(pub.N.Bytes()),
		"e":   b64.EncodeToString(big.NewInt(int64(pub.E)).Bytes()),
	}
}

func TestGoogleProviderAuthURL(t *testing.T) {
	cfg := GoogleConfig{
		ClientID:     "cid",
		ClientSecret: "csecret",
		RedirectURI:  "https://api.example.com/v1/auth/google/callback",
		AuthURL:      "https://accounts.google.com/o/oauth2/v2/auth",
		TokenURL:     "https://oauth2.googleapis.com/token",
		JWKSURL:      "https://www.googleapis.com/oauth2/v3/certs",
		Issuer:       "https://accounts.google.com",
	}
	provider, err := NewGoogleProvider(cfg, nil)
	if err != nil {
		t.Fatalf("NewGoogleProvider: %v", err)
	}
	authURL := provider.AuthURL("state-1", "nonce-1", "challenge-1")
	u, err := url.Parse(authURL)
	if err != nil {
		t.Fatalf("parse auth URL: %v", err)
	}
	q := u.Query()
	if u.Host != "accounts.google.com" || q.Get("client_id") != "cid" ||
		q.Get("redirect_uri") != cfg.RedirectURI || q.Get("response_type") != "code" ||
		q.Get("state") != "state-1" || q.Get("nonce") != "nonce-1" ||
		q.Get("code_challenge") != "challenge-1" || q.Get("code_challenge_method") != "S256" {
		t.Fatalf("unexpected auth URL params: %s", authURL)
	}
	if !strings.Contains(q.Get("scope"), "openid") || !strings.Contains(q.Get("scope"), "email") {
		t.Fatalf("scope = %q", q.Get("scope"))
	}
	if q.Get("code_verifier") != "" {
		t.Fatal("PKCE verifier must never appear in the auth URL")
	}
	if _, err := NewGoogleProvider(GoogleConfig{}, nil); err == nil {
		t.Fatal("empty google config should fail")
	}
}

func TestGoogleProviderExchangeVerifiesIDToken(t *testing.T) {
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generate key: %v", err)
	}
	otherKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("generate other key: %v", err)
	}

	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)
	var mu sync.Mutex
	var currentToken string
	tokenStatus := http.StatusOK
	jwksRequests := 0
	setToken := func(tok string) {
		mu.Lock()
		currentToken = tok
		mu.Unlock()
	}
	setStatus := func(status int) {
		mu.Lock()
		tokenStatus = status
		mu.Unlock()
	}

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/token":
			if r.Method != http.MethodPost || r.ParseForm() != nil {
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			f := r.Form
			if f.Get("grant_type") != "authorization_code" || f.Get("code") != "good-code" ||
				f.Get("code_verifier") != "verifier-123" || f.Get("client_id") != "client-id" ||
				f.Get("client_secret") != "client-secret" ||
				f.Get("redirect_uri") != "https://api.example.com/v1/auth/google/callback" {
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(http.StatusBadRequest)
				_, _ = w.Write([]byte(`{"error":"invalid_request"}`))
				return
			}
			mu.Lock()
			status := tokenStatus
			tok := currentToken
			mu.Unlock()
			if status != http.StatusOK {
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(status)
				_, _ = w.Write([]byte(`{"error":"temporarily_unavailable"}`))
				return
			}
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]string{"id_token": tok})
		case "/jwks":
			mu.Lock()
			jwksRequests++
			mu.Unlock()
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"keys": []any{
					testJWK("key1", &key.PublicKey),
					testJWK("key2", &otherKey.PublicKey),
				},
			})
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	provider, err := NewGoogleProvider(GoogleConfig{
		ClientID:     "client-id",
		ClientSecret: "client-secret",
		RedirectURI:  "https://api.example.com/v1/auth/google/callback",
		AuthURL:      "https://auth.example.com/auth",
		TokenURL:     srv.URL + "/token",
		JWKSURL:      srv.URL + "/jwks",
		Issuer:       "https://issuer.example",
	}, srv.Client())
	if err != nil {
		t.Fatalf("NewGoogleProvider: %v", err)
	}
	provider.now = func() time.Time { return now }

	claims := func() map[string]any {
		return map[string]any{
			"iss":            "https://issuer.example",
			"aud":            "client-id",
			"sub":            "sub-123",
			"email":          "  User@Gmail.COM ",
			"email_verified": true,
			"name":           "Test User",
			"picture":        "https://img.example/u.png",
			"nonce":          "nonce-123",
			"exp":            now.Add(time.Hour).Unix(),
			"iat":            now.Unix(),
		}
	}

	setToken(signTestJWT(t, key, "key1", "RS256", claims()))
	identity, err := provider.Exchange(context.Background(), "good-code", "verifier-123", "nonce-123")
	if err != nil {
		t.Fatalf("valid exchange: %v", err)
	}
	if identity.Sub != "sub-123" || identity.Email != "user@gmail.com" || !identity.EmailVerified ||
		identity.Name != "Test User" || identity.Picture != "https://img.example/u.png" {
		t.Fatalf("unexpected identity: %+v", identity)
	}
	mu.Lock()
	firstJWKS := jwksRequests
	mu.Unlock()
	if firstJWKS == 0 {
		t.Fatal("expected JWKS fetch")
	}

	// Audience arrays are accepted and cached JWKS is reused.
	audClaims := claims()
	audClaims["aud"] = []string{"other-client", "client-id"}
	setToken(signTestJWT(t, key, "key1", "RS256", audClaims))
	if _, err := provider.Exchange(context.Background(), "good-code", "verifier-123", "nonce-123"); err != nil {
		t.Fatalf("audience array exchange: %v", err)
	}
	mu.Lock()
	secondJWKS := jwksRequests
	mu.Unlock()
	if secondJWKS != firstJWKS {
		t.Fatalf("JWKS should be cached: first=%d second=%d", firstJWKS, secondJWKS)
	}

	badTokenCases := []struct {
		name   string
		token  string
		errSub string
	}{
		{
			name: "nonce mismatch",
			token: func() string {
				c := claims()
				c["nonce"] = "other-nonce"
				return signTestJWT(t, key, "key1", "RS256", c)
			}(),
			errSub: "nonce",
		},
		{
			name: "wrong audience",
			token: func() string {
				c := claims()
				c["aud"] = "another-client"
				return signTestJWT(t, key, "key1", "RS256", c)
			}(),
			errSub: "audience",
		},
		{
			name: "wrong issuer",
			token: func() string {
				c := claims()
				c["iss"] = "https://evil.example"
				return signTestJWT(t, key, "key1", "RS256", c)
			}(),
			errSub: "issuer",
		},
		{
			name: "expired",
			token: func() string {
				c := claims()
				c["exp"] = now.Add(-time.Minute).Unix()
				return signTestJWT(t, key, "key1", "RS256", c)
			}(),
			errSub: "expired",
		},
		{
			name: "email unverified",
			token: func() string {
				c := claims()
				c["email_verified"] = false
				return signTestJWT(t, key, "key1", "RS256", c)
			}(),
			errSub: "verified",
		},
		{
			name: "bad signature",
			token: func() string {
				return signTestJWT(t, otherKey, "key1", "RS256", claims())
			}(),
			errSub: "signature",
		},
		{
			name:   "unsupported alg",
			token:  signTestJWT(t, key, "key1", "none", claims()),
			errSub: "algorithm",
		},
		{
			name:   "unknown key",
			token:  signTestJWT(t, key, "missing-kid", "RS256", claims()),
			errSub: "key",
		},
		{
			name:   "malformed",
			token:  "not-a-jwt",
			errSub: "malformed",
		},
	}
	for _, tc := range badTokenCases {
		t.Run(tc.name, func(t *testing.T) {
			setToken(tc.token)
			_, err := provider.Exchange(context.Background(), "good-code", "verifier-123", "nonce-123")
			if err == nil {
				t.Fatalf("expected error for %s", tc.name)
			}
			if !strings.Contains(strings.ToLower(err.Error()), tc.errSub) {
				t.Fatalf("error %q does not mention %q", err.Error(), tc.errSub)
			}
		})
	}

	setToken(signTestJWT(t, key, "key1", "RS256", claims()))
	setStatus(http.StatusInternalServerError)
	if _, err := provider.Exchange(context.Background(), "good-code", "verifier-123", "nonce-123"); err == nil {
		t.Fatal("expected token endpoint error")
	}
	setStatus(http.StatusOK)

	if _, err := provider.Exchange(context.Background(), "good-code", "verifier-123", ""); err == nil {
		t.Fatal("empty expected nonce must fail")
	}
	if _, err := provider.Exchange(context.Background(), "", "verifier-123", "nonce-123"); err == nil {
		t.Fatal("empty code must fail")
	}
	if _, err := provider.Exchange(context.Background(), "wrong-code", "verifier-123", "nonce-123"); err == nil {
		t.Fatal("rejected code must fail")
	}
}

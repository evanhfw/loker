package auth

import (
	"reflect"
	"testing"
)

func TestLoadConfigFromEnv(t *testing.T) {
	t.Setenv("APP_ENV", "production")
	t.Setenv("AUTH_BASE_URL", "https://app.loker.example.com/")
	t.Setenv("PUBLIC_API_ORIGIN", "https://api.loker.example.com/")
	t.Setenv("PUBLIC_APP_ORIGIN", "https://app.loker.example.com")
	t.Setenv("PUBLIC_WEB_ORIGIN", "https://loker.example.com")
	t.Setenv("AUTH_ALLOWED_REDIRECT_URIS", "https://app.loker.example.com/auth/done, https://app.loker.example.com/login")
	t.Setenv("AUTH_ALLOWED_ORIGINS", "https://extra.example.com")
	t.Setenv("SESSION_SECRET", "session-secret")
	t.Setenv("MAGIC_LINK_SECRET", "magic-secret")
	t.Setenv("SESSION_COOKIE_DOMAIN", ".loker.example.com")
	t.Setenv("SESSION_COOKIE_SECURE", "")
	t.Setenv("EMAIL_FROM", "noreply@loker.example.com")
	t.Setenv("EMAIL_PROVIDER", "")
	t.Setenv("GOOGLE_CLIENT_ID", "google-id")
	t.Setenv("GOOGLE_CLIENT_SECRET", "google-secret")
	t.Setenv("GOOGLE_REDIRECT_URI", "")
	t.Setenv("GOOGLE_ISSUER", "")
	t.Setenv("GOOGLE_AUTH_URL", "")
	t.Setenv("GOOGLE_TOKEN_URL", "")
	t.Setenv("GOOGLE_JWKS_URL", "")
	t.Setenv("AUTH_TRUST_PROXY", "true")

	cfg := LoadConfig()
	if cfg.AppEnv != "production" || !cfg.SessionCookieSecure {
		t.Fatalf("unexpected app env/secure: %+v", cfg)
	}
	if cfg.SessionCookieName != "loker_session" || cfg.CSRFCookieName != "loker_csrf" {
		t.Fatalf("unexpected cookie names: %+v", cfg)
	}
	if cfg.SessionTTL <= 0 || cfg.MagicLinkTTL <= 0 {
		t.Fatalf("missing TTL defaults: %+v", cfg)
	}
	if cfg.MagicLinkTTL.Minutes() != 15 {
		t.Fatalf("magic link TTL = %v, want 15m", cfg.MagicLinkTTL)
	}
	if cfg.Google.RedirectURI != "https://api.loker.example.com/v1/auth/google/callback" {
		t.Fatalf("google redirect = %q", cfg.Google.RedirectURI)
	}
	if cfg.Google.Issuer != "https://accounts.google.com" {
		t.Fatalf("google issuer default = %q", cfg.Google.Issuer)
	}
	if !cfg.TrustProxy || !cfg.SessionSecretConfigured() || !cfg.GoogleConfigured() {
		t.Fatalf("flags not loaded: %+v", cfg)
	}
	if cfg.BaseURL != "https://app.loker.example.com" || cfg.EmailFrom != "noreply@loker.example.com" {
		t.Fatalf("base/email config wrong: %+v", cfg)
	}
	wantRedirects := []string{
		"https://app.loker.example.com/auth/done",
		"https://app.loker.example.com/login",
		"https://app.loker.example.com",
	}
	if !reflect.DeepEqual(cfg.AllowedRedirectURIs, wantRedirects) {
		t.Fatalf("redirect allowlist = %v, want %v", cfg.AllowedRedirectURIs, wantRedirects)
	}
	wantOrigins := []string{"https://extra.example.com", "https://app.loker.example.com", "https://loker.example.com"}
	if !reflect.DeepEqual(cfg.AllowedOrigins, wantOrigins) {
		t.Fatalf("origin allowlist = %v, want %v", cfg.AllowedOrigins, wantOrigins)
	}
}

func TestLoadConfigDefaultsAndCookieSecureOverride(t *testing.T) {
	t.Setenv("APP_ENV", "development")
	t.Setenv("AUTH_BASE_URL", "")
	t.Setenv("PUBLIC_API_ORIGIN", "")
	t.Setenv("PUBLIC_APP_ORIGIN", "")
	t.Setenv("PUBLIC_WEB_ORIGIN", "")
	t.Setenv("AUTH_ALLOWED_REDIRECT_URIS", "")
	t.Setenv("AUTH_ALLOWED_ORIGINS", "")
	t.Setenv("SESSION_SECRET", "")
	t.Setenv("MAGIC_LINK_SECRET", "")
	t.Setenv("SESSION_COOKIE_SECURE", "")
	t.Setenv("GOOGLE_CLIENT_ID", "")
	t.Setenv("GOOGLE_CLIENT_SECRET", "")
	t.Setenv("GOOGLE_REDIRECT_URI", "")
	t.Setenv("GOOGLE_AUTH_URL", "")
	t.Setenv("GOOGLE_TOKEN_URL", "")
	t.Setenv("GOOGLE_JWKS_URL", "")
	t.Setenv("GOOGLE_ISSUER", "")
	t.Setenv("EMAIL_FROM", "")
	t.Setenv("EMAIL_PROVIDER", "")
	t.Setenv("AUTH_TRUST_PROXY", "")

	cfg := LoadConfig()
	if cfg.SessionCookieSecure {
		t.Fatal("development cookie should not be Secure by default")
	}
	if cfg.SessionSecretConfigured() || cfg.GoogleConfigured() {
		t.Fatal("empty env should report auth/google unconfigured")
	}
	if cfg.Google.RedirectURI != "" || len(cfg.AllowedRedirectURIs) != 0 {
		t.Fatalf("unexpected empty-env defaults: %+v", cfg)
	}

	t.Setenv("APP_ENV", "production")
	t.Setenv("SESSION_COOKIE_SECURE", "false")
	if LoadConfig().SessionCookieSecure {
		t.Fatal("explicit SESSION_COOKIE_SECURE=false should override production default")
	}
}

func TestNormalizeEmail(t *testing.T) {
	valid := map[string]string{
		"  User@Example.COM ":       "user@example.com",
		"a.b+tag@sub.example.co.id": "a.b+tag@sub.example.co.id",
	}
	for raw, want := range valid {
		got, ok := NormalizeEmail(raw)
		if !ok || got != want {
			t.Fatalf("NormalizeEmail(%q) = %q,%v want %q", raw, got, ok, want)
		}
	}
	for _, raw := range []string{
		"", "not-an-email", "a@b", "a@@example.com", "a b@example.com",
		"@example.com", "a@.example.com", "a@example.", "a@example..com",
		"a@-example.com", "<a@example.com>", "a@exa_mple.com",
	} {
		if got, ok := NormalizeEmail(raw); ok {
			t.Fatalf("NormalizeEmail(%q) accepted as %q", raw, got)
		}
	}
}

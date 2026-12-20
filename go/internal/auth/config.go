package auth

import (
	"net/url"
	"os"
	"strings"
	"time"
)

// GoogleConfig holds Google OAuth/OIDC provider settings.
type GoogleConfig struct {
	ClientID     string
	ClientSecret string
	RedirectURI  string
	AuthURL      string
	TokenURL     string
	JWKSURL      string
	Issuer       string
}

// Config holds auth/session runtime settings derived from the environment.
type Config struct {
	AppEnv string

	BaseURL             string
	AllowedRedirectURIs []string
	AllowedOrigins      []string
	EmailFrom           string
	TrustProxy          bool

	SessionSecret   string
	MagicLinkSecret string

	SessionCookieName    string
	CSRFCookieName       string
	OAuthStateCookieName string
	SessionCookieDomain  string
	SessionCookieSecure  bool

	SessionTTL        time.Duration
	MagicLinkTTL      time.Duration
	OAuthStateTTL     time.Duration
	RateLimitWindow   time.Duration
	MagicLinkEmailCap int
	MagicLinkIPCap    int
	VerifyIPCap       int

	Google GoogleConfig
}

// LoadConfig reads auth settings from the process environment.
func LoadConfig() Config {
	env := normalizeEnv(os.Getenv("APP_ENV"))
	baseURL := trimSlash(os.Getenv("AUTH_BASE_URL"))

	redirects := splitCSV(os.Getenv("AUTH_ALLOWED_REDIRECT_URIS"))
	if baseURL != "" {
		redirects = append(redirects, baseURL)
	}

	origins := splitCSV(os.Getenv("AUTH_ALLOWED_ORIGINS"))
	origins = append(origins,
		os.Getenv("PUBLIC_APP_ORIGIN"),
		os.Getenv("PUBLIC_WEB_ORIGIN"),
		baseURL,
	)
	origins = normalizeOrigins(origins)

	googleRedirect := trimSpace(os.Getenv("GOOGLE_REDIRECT_URI"))
	if googleRedirect == "" {
		if apiOrigin := trimSlash(os.Getenv("PUBLIC_API_ORIGIN")); apiOrigin != "" {
			googleRedirect = apiOrigin + "/v1/auth/google/callback"
		}
	}

	secure := env == "production" || env == "staging"
	if raw, ok := os.LookupEnv("SESSION_COOKIE_SECURE"); ok && trimSpace(raw) != "" {
		secure = envTruthy(raw)
	}

	cfg := Config{
		AppEnv:              env,
		BaseURL:             baseURL,
		AllowedRedirectURIs: normalizeRedirects(redirects),
		AllowedOrigins:      origins,
		EmailFrom:           trimSpace(os.Getenv("EMAIL_FROM")),
		TrustProxy:          envTruthy(os.Getenv("AUTH_TRUST_PROXY")),
		SessionSecret:       os.Getenv("SESSION_SECRET"),
		MagicLinkSecret:     os.Getenv("MAGIC_LINK_SECRET"),
		SessionCookieDomain: trimSpace(os.Getenv("SESSION_COOKIE_DOMAIN")),
		SessionCookieSecure: secure,
		Google: GoogleConfig{
			ClientID:     trimSpace(os.Getenv("GOOGLE_CLIENT_ID")),
			ClientSecret: os.Getenv("GOOGLE_CLIENT_SECRET"),
			RedirectURI:  googleRedirect,
			AuthURL:      trimSpace(os.Getenv("GOOGLE_AUTH_URL")),
			TokenURL:     trimSpace(os.Getenv("GOOGLE_TOKEN_URL")),
			JWKSURL:      trimSpace(os.Getenv("GOOGLE_JWKS_URL")),
			Issuer:       trimSpace(os.Getenv("GOOGLE_ISSUER")),
		},
	}
	return cfg.withDefaults()
}

func (c Config) withDefaults() Config {
	if c.SessionCookieName == "" {
		c.SessionCookieName = "loker_session"
	}
	if c.CSRFCookieName == "" {
		c.CSRFCookieName = "loker_csrf"
	}
	if c.OAuthStateCookieName == "" {
		c.OAuthStateCookieName = "loker_oauth_state"
	}
	if c.SessionTTL <= 0 {
		c.SessionTTL = 30 * 24 * time.Hour
	}
	if c.MagicLinkTTL <= 0 {
		c.MagicLinkTTL = 15 * time.Minute
	}
	if c.OAuthStateTTL <= 0 {
		c.OAuthStateTTL = 10 * time.Minute
	}
	if c.RateLimitWindow <= 0 {
		c.RateLimitWindow = 15 * time.Minute
	}
	if c.MagicLinkEmailCap <= 0 {
		c.MagicLinkEmailCap = 5
	}
	if c.MagicLinkIPCap <= 0 {
		c.MagicLinkIPCap = 20
	}
	if c.VerifyIPCap <= 0 {
		c.VerifyIPCap = 30
	}
	if c.Google.AuthURL == "" {
		c.Google.AuthURL = "https://accounts.google.com/o/oauth2/v2/auth"
	}
	if c.Google.TokenURL == "" {
		c.Google.TokenURL = "https://oauth2.googleapis.com/token"
	}
	if c.Google.JWKSURL == "" {
		c.Google.JWKSURL = "https://www.googleapis.com/oauth2/v3/certs"
	}
	if c.Google.Issuer == "" {
		c.Google.Issuer = "https://accounts.google.com"
	}
	c.AllowedRedirectURIs = normalizeRedirects(c.AllowedRedirectURIs)
	c.AllowedOrigins = normalizeOrigins(c.AllowedOrigins)
	return c
}

// SessionSecretConfigured reports whether auth secrets are set.
func (c Config) SessionSecretConfigured() bool {
	return c.authConfigured()
}

// GoogleConfigured reports whether Google OAuth settings are present.
func (c Config) GoogleConfigured() bool {
	return c.googleConfigured()
}

func (c Config) authConfigured() bool {
	return c.SessionSecret != "" && c.MagicLinkSecret != ""
}

func (c Config) googleConfigured() bool {
	return c.Google.ClientID != "" && c.Google.ClientSecret != "" && c.Google.RedirectURI != ""
}

func (c Config) redirectAllowed(raw string) bool {
	norm := normalizeRedirect(raw)
	if norm == "" {
		return false
	}
	for _, allowed := range c.AllowedRedirectURIs {
		if norm == allowed {
			return true
		}
	}
	return false
}

func (c Config) originAllowed(raw string) bool {
	norm := normalizeOrigin(raw)
	if norm == "" {
		return false
	}
	for _, allowed := range c.AllowedOrigins {
		if norm == allowed {
			return true
		}
	}
	return false
}

// NormalizeEmail trims, lowercases, and validates an account email.
func NormalizeEmail(raw string) (string, bool) {
	email := strings.ToLower(strings.TrimSpace(raw))
	if email == "" || len(email) > 254 {
		return "", false
	}
	if strings.ContainsAny(email, " \t\r\n<>\"'\\,;:()") {
		return "", false
	}
	at := strings.IndexByte(email, '@')
	if at <= 0 || at != strings.LastIndexByte(email, '@') {
		return "", false
	}
	local, domain := email[:at], email[at+1:]
	if len(local) > 64 || len(domain) > 253 || !strings.Contains(domain, ".") {
		return "", false
	}
	if strings.HasPrefix(domain, ".") || strings.HasSuffix(domain, ".") || strings.Contains(domain, "..") {
		return "", false
	}
	if strings.HasPrefix(local, ".") || strings.HasSuffix(local, ".") || strings.Contains(local, "..") {
		return "", false
	}
	for _, part := range strings.Split(domain, ".") {
		if part == "" || strings.HasPrefix(part, "-") || strings.HasSuffix(part, "-") {
			return "", false
		}
		for _, r := range part {
			if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '-' {
				return "", false
			}
		}
	}
	return email, true
}

func normalizeRedirect(raw string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme == "" || u.Host == "" || u.User != nil || u.Fragment != "" {
		return ""
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return ""
	}
	return u.String()
}

func normalizeRedirects(values []string) []string {
	seen := make(map[string]struct{}, len(values))
	out := make([]string, 0, len(values))
	for _, raw := range values {
		if norm := normalizeRedirect(raw); norm != "" {
			if _, ok := seen[norm]; ok {
				continue
			}
			seen[norm] = struct{}{}
			out = append(out, norm)
		}
	}
	return out
}

func normalizeOrigin(raw string) string {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return ""
	}
	u, err := url.Parse(raw)
	if err != nil || u.Scheme == "" || u.Host == "" || u.User != nil {
		return ""
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return ""
	}
	if u.Path != "" && u.Path != "/" {
		return ""
	}
	return strings.ToLower(u.Scheme + "://" + u.Host)
}

func normalizeOrigins(values []string) []string {
	seen := make(map[string]struct{}, len(values))
	out := make([]string, 0, len(values))
	for _, raw := range values {
		if norm := normalizeOrigin(raw); norm != "" {
			if _, ok := seen[norm]; ok {
				continue
			}
			seen[norm] = struct{}{}
			out = append(out, norm)
		}
	}
	return out
}

func splitCSV(raw string) []string {
	if strings.TrimSpace(raw) == "" {
		return nil
	}
	parts := strings.Split(raw, ",")
	out := make([]string, 0, len(parts))
	for _, part := range parts {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}

func normalizeEnv(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "prod", "production":
		return "production"
	case "stage", "staging":
		return "staging"
	case "test", "testing":
		return "test"
	default:
		return "development"
	}
}

func envTruthy(raw string) bool {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "1", "true", "yes", "on":
		return true
	default:
		return false
	}
}

func trimSpace(raw string) string { return strings.TrimSpace(raw) }

func trimSlash(raw string) string { return strings.TrimRight(strings.TrimSpace(raw), "/") }

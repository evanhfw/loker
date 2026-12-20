package auth

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/evanhfw/loker/go/internal/email"
)

type fakeMagicLink struct {
	userID    string
	expiresAt time.Time
	consumed  bool
	userAgent string
	ip        string
}

type fakeSession struct {
	userID    string
	expiresAt time.Time
	revoked   bool
	userAgent string
	ip        string
	purpose   string
}

type fakeStore struct {
	mu     sync.Mutex
	seq    int
	users  map[string]User
	emails map[string]string
	subs   map[string]string
	links  map[string]*fakeMagicLink
	sess   map[string]*fakeSession

	deletionRequests int
}

func newFakeStore() *fakeStore {
	return &fakeStore{
		users:  make(map[string]User),
		emails: make(map[string]string),
		subs:   make(map[string]string),
		links:  make(map[string]*fakeMagicLink),
		sess:   make(map[string]*fakeSession),
	}
}

func (s *fakeStore) newUserLocked(emailAddr string, verified bool) User {
	s.seq++
	id := fmt.Sprintf("user-%d", s.seq)
	u := User{
		ID:            id,
		Email:         emailAddr,
		Locale:        "id-ID",
		EmailVerified: verified,
		Status:        "active",
		CreatedAt:     time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC),
	}
	s.users[id] = u
	s.emails[emailAddr] = id
	return u
}

func (s *fakeStore) FindOrCreateUserByEmail(_ context.Context, emailAddr string) (User, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if id, ok := s.emails[emailAddr]; ok {
		return s.users[id], nil
	}
	return s.newUserLocked(emailAddr, false), nil
}

func (s *fakeStore) UpsertGoogleUser(_ context.Context, identity GoogleIdentity) (User, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if id, ok := s.subs[identity.Sub]; ok {
		u := s.users[id]
		if u.Status != "active" {
			return User{}, ErrInactive
		}
		return u, nil
	}
	if id, ok := s.emails[identity.Email]; ok {
		u := s.users[id]
		if u.GoogleSub != "" && u.GoogleSub != identity.Sub {
			return User{}, ErrConflict
		}
		if u.Status != "active" {
			return User{}, ErrInactive
		}
		u.GoogleSub = identity.Sub
		u.EmailVerified = true
		if u.DisplayName == "" {
			u.DisplayName = identity.Name
		}
		if u.AvatarURL == "" {
			u.AvatarURL = identity.Picture
		}
		s.users[id] = u
		s.subs[identity.Sub] = id
		return u, nil
	}
	u := s.newUserLocked(identity.Email, true)
	u.GoogleSub = identity.Sub
	u.DisplayName = identity.Name
	u.AvatarURL = identity.Picture
	s.users[u.ID] = u
	s.subs[identity.Sub] = u.ID
	return u, nil
}

func (s *fakeStore) CreateMagicLink(_ context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, exists := s.links[tokenHash]; exists {
		return errors.New("duplicate token hash")
	}
	s.links[tokenHash] = &fakeMagicLink{
		userID:    userID,
		expiresAt: expiresAt,
		userAgent: userAgent,
		ip:        ip,
	}
	return nil
}

func (s *fakeStore) ConsumeMagicLink(_ context.Context, tokenHash string, now time.Time) (User, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	link, ok := s.links[tokenHash]
	if !ok || link.consumed || !link.expiresAt.After(now) {
		return User{}, ErrNotFound
	}
	link.consumed = true
	u, ok := s.users[link.userID]
	if !ok || u.Status != "active" {
		return User{}, ErrInactive
	}
	u.EmailVerified = true
	s.users[u.ID] = u
	return u, nil
}

func (s *fakeStore) CreateSession(_ context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string, _ time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, exists := s.sess[tokenHash]; exists {
		return errors.New("duplicate session hash")
	}
	s.sess[tokenHash] = &fakeSession{
		userID:    userID,
		expiresAt: expiresAt,
		userAgent: userAgent,
		ip:        ip,
		purpose:   "session",
	}
	return nil
}

func (s *fakeStore) SessionByTokenHash(_ context.Context, tokenHash string, now time.Time) (User, Session, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	sess, ok := s.sess[tokenHash]
	if !ok || sess.revoked || !sess.expiresAt.After(now) || sess.purpose != "session" {
		return User{}, Session{}, ErrNotFound
	}
	u, ok := s.users[sess.userID]
	if !ok || u.Status != "active" {
		return User{}, Session{}, ErrInactive
	}
	return u, Session{ID: tokenHash, UserID: u.ID, ExpiresAt: sess.expiresAt}, nil
}

func (s *fakeStore) RotateSession(_ context.Context, oldTokenHash, newTokenHash string, now time.Time) (User, Session, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	old, ok := s.sess[oldTokenHash]
	if !ok || old.revoked || !old.expiresAt.After(now) || old.purpose != "session" {
		return User{}, Session{}, ErrNotFound
	}
	u, ok := s.users[old.userID]
	if !ok || u.Status != "active" {
		return User{}, Session{}, ErrInactive
	}
	old.revoked = true
	s.sess[newTokenHash] = &fakeSession{
		userID:    old.userID,
		expiresAt: old.expiresAt,
		userAgent: old.userAgent,
		ip:        old.ip,
		purpose:   "session",
	}
	return u, Session{ID: newTokenHash, UserID: u.ID, ExpiresAt: old.expiresAt}, nil
}

func (s *fakeStore) RevokeSession(_ context.Context, tokenHash string, _ time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if sess, ok := s.sess[tokenHash]; ok {
		sess.revoked = true
	}
	return nil
}

func (s *fakeStore) RevokeAllSessions(_ context.Context, userID string, _ time.Time) (int64, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var n int64
	for _, sess := range s.sess {
		if sess.userID == userID && sess.purpose == "session" && !sess.revoked {
			sess.revoked = true
			n++
		}
	}
	return n, nil
}

func (s *fakeStore) RequestAccountDeletion(_ context.Context, userID string, _ time.Time) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	u, ok := s.users[userID]
	if !ok {
		return ErrNotFound
	}
	u.Status = "pending_deletion"
	s.users[userID] = u
	for _, sess := range s.sess {
		if sess.userID == userID {
			sess.revoked = true
		}
	}
	for _, link := range s.links {
		if link.userID == userID {
			link.consumed = true
		}
	}
	s.deletionRequests++
	return nil
}

type fakeSender struct {
	mu       sync.Mutex
	messages []email.Message
	err      error
}

func (s *fakeSender) Send(_ context.Context, msg email.Message) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.messages = append(s.messages, msg)
	return s.err
}

func (s *fakeSender) all() []email.Message {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make([]email.Message, len(s.messages))
	copy(out, s.messages)
	return out
}

type fakeProvider struct {
	mu               sync.Mutex
	identity         GoogleIdentity
	err              error
	state            string
	nonce            string
	challenge        string
	expectedCode     string
	expectedVerifier string
	exchanges        int
}

func (p *fakeProvider) AuthURL(state, nonce, challenge string) string {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.state, p.nonce, p.challenge = state, nonce, challenge
	return "https://accounts.google.com/o/oauth2/v2/auth?state=" + url.QueryEscape(state) +
		"&nonce=" + url.QueryEscape(nonce) + "&code_challenge=" + url.QueryEscape(challenge) +
		"&code_challenge_method=S256"
}

func (p *fakeProvider) Exchange(_ context.Context, code, codeVerifier, nonce string) (GoogleIdentity, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.exchanges++
	if p.err != nil {
		return GoogleIdentity{}, p.err
	}
	if p.expectedCode != "" && code != p.expectedCode {
		return GoogleIdentity{}, errors.New("unexpected code")
	}
	if p.expectedVerifier != "" && codeVerifier != p.expectedVerifier {
		return GoogleIdentity{}, errors.New("unexpected verifier")
	}
	if p.nonce != "" && nonce != p.nonce {
		return GoogleIdentity{}, errors.New("unexpected nonce")
	}
	return p.identity, nil
}

type testClock struct {
	now time.Time
}

func (c *testClock) Now() time.Time { return c.now }

func testConfig() Config {
	return Config{
		AppEnv:              "production",
		BaseURL:             "https://app.loker.example.com",
		AllowedRedirectURIs: []string{"https://app.loker.example.com", "https://app.loker.example.com/auth/done"},
		AllowedOrigins:      []string{"https://app.loker.example.com"},
		EmailFrom:           "noreply@loker.example.com",
		SessionSecret:       "test-session-secret-0123456789abcdef",
		MagicLinkSecret:     "test-magic-secret-0123456789abcdef",
		SessionCookieDomain: ".loker.example.com",
		SessionCookieSecure: true,
		SessionTTL:          time.Hour,
		MagicLinkTTL:        15 * time.Minute,
		OAuthStateTTL:       10 * time.Minute,
		RateLimitWindow:     15 * time.Minute,
		MagicLinkEmailCap:   5,
		MagicLinkIPCap:      20,
		VerifyIPCap:         20,
		Google: GoogleConfig{
			ClientID:     "google-client-id",
			ClientSecret: "google-client-secret",
			RedirectURI:  "https://api.loker.example.com/v1/auth/google/callback",
			AuthURL:      "https://accounts.google.com/o/oauth2/v2/auth",
			TokenURL:     "https://oauth2.googleapis.com/token",
			JWKSURL:      "https://www.googleapis.com/oauth2/v3/certs",
			Issuer:       "https://accounts.google.com",
		},
	}
}

func newTestHandler(t *testing.T, cfg Config, store Store, provider OAuthProvider, sender email.Sender, logger *slog.Logger, now func() time.Time) http.Handler {
	t.Helper()
	mux := http.NewServeMux()
	RegisterRoutes(mux, Deps{
		Config:   cfg,
		Store:    store,
		Provider: provider,
		Email:    sender,
		Logger:   logger,
		Now:      now,
	})
	return mux
}

func sendPost(t *testing.T, h http.Handler, path string, body any, csrfToken string, csrfCookie *http.Cookie, cookies ...*http.Cookie) *httptest.ResponseRecorder {
	t.Helper()
	var buf bytes.Buffer
	if body != nil {
		if err := json.NewEncoder(&buf).Encode(body); err != nil {
			t.Fatalf("encode body: %v", err)
		}
	}
	req := httptest.NewRequest(http.MethodPost, "https://api.loker.example.com"+path, &buf)
	req.Header.Set("Content-Type", "application/json")
	if csrfToken != "" || csrfCookie != nil {
		req.Header.Set("Origin", "https://app.loker.example.com")
	}
	if csrfToken != "" {
		req.Header.Set("X-CSRF-Token", csrfToken)
	}
	if csrfCookie != nil {
		req.AddCookie(csrfCookie)
	}
	for _, c := range cookies {
		req.AddCookie(c)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func sendGet(t *testing.T, h http.Handler, rawURL string, cookies ...*http.Cookie) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, rawURL, nil)
	for _, c := range cookies {
		req.AddCookie(c)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func getCSRF(t *testing.T, h http.Handler) (string, *http.Cookie) {
	t.Helper()
	rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/csrf")
	if rec.Code != http.StatusOK {
		t.Fatalf("GET /v1/auth/csrf status = %d body=%s", rec.Code, rec.Body.String())
	}
	var body struct {
		CSRF string `json:"csrf_token"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatalf("decode csrf body: %v", err)
	}
	cookie := lastCookie(rec, "loker_csrf")
	if body.CSRF == "" || cookie == nil || cookie.Value != body.CSRF {
		t.Fatalf("csrf token/cookie mismatch: token=%q cookie=%v", body.CSRF, cookie)
	}
	return body.CSRF, cookie
}

func lastCookie(rec *httptest.ResponseRecorder, name string) *http.Cookie {
	var found *http.Cookie
	for _, c := range rec.Result().Cookies() {
		if c.Name == name {
			found = c
		}
	}
	return found
}

func decodeBody(t *testing.T, rec *httptest.ResponseRecorder, dest any) {
	t.Helper()
	if err := json.Unmarshal(rec.Body.Bytes(), dest); err != nil {
		t.Fatalf("decode body %q: %v", rec.Body.String(), err)
	}
}

func requestMagicLink(t *testing.T, h http.Handler, sender *fakeSender, csrfToken string, csrfCookie *http.Cookie, emailAddr string) string {
	t.Helper()
	before := len(sender.all())
	rec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": emailAddr}, csrfToken, csrfCookie)
	if rec.Code != http.StatusAccepted {
		t.Fatalf("magic link request status = %d body=%s", rec.Code, rec.Body.String())
	}
	msgs := sender.all()
	if len(msgs) != before+1 {
		t.Fatalf("expected new email, got %d", len(msgs)-before)
	}
	text := msgs[len(msgs)-1].Text
	start := strings.Index(text, "Sign in to Loker: ")
	if start < 0 {
		t.Fatalf("email text missing link: %q", text)
	}
	link := strings.Fields(text[start+len("Sign in to Loker: "):])[0]
	u, err := url.Parse(link)
	if err != nil {
		t.Fatalf("parse magic link %q: %v", link, err)
	}
	token := u.Query().Get("token")
	if token == "" {
		t.Fatalf("magic link missing token: %q", link)
	}
	return token
}

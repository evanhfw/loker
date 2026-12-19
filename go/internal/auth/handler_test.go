package auth

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

func tokenFromMessage(t *testing.T, text string) string {
	t.Helper()
	const prefix = "Sign in to Loker: "
	start := strings.Index(text, prefix)
	if start < 0 {
		t.Fatalf("email text missing link: %q", text)
	}
	link := strings.Fields(text[start+len(prefix):])[0]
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

func activeCookie(rec *httptest.ResponseRecorder, name string) *http.Cookie {
	c := lastCookie(rec, name)
	if c == nil || c.MaxAge < 0 || c.Value == "" {
		return nil
	}
	return c
}

func TestMagicLinkFlowIsGenericSingleUseAndCookieHardened(t *testing.T) {
	cfg := testConfig()
	store := newFakeStore()
	sender := &fakeSender{}
	clock := &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)}
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	h := newTestHandler(t, cfg, store, nil, sender, logger, clock.Now)

	csrf, csrfCookie := getCSRF(t, h)
	newRec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "  New.User@Example.COM "}, csrf, csrfCookie)
	if newRec.Code != http.StatusAccepted {
		t.Fatalf("new user request status = %d body=%s", newRec.Code, newRec.Body.String())
	}
	if _, err := store.FindOrCreateUserByEmail(context.Background(), "existing@example.com"); err != nil {
		t.Fatalf("seed existing user: %v", err)
	}
	existingRec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "existing@example.com"}, csrf, csrfCookie)
	if existingRec.Code != http.StatusAccepted {
		t.Fatalf("existing user request status = %d body=%s", existingRec.Code, existingRec.Body.String())
	}
	if newRec.Body.String() != existingRec.Body.String() {
		t.Fatalf("responses differ (enumeration leak): new=%q existing=%q", newRec.Body.String(), existingRec.Body.String())
	}
	if _, ok := store.emails["new.user@example.com"]; !ok {
		t.Fatalf("email was not normalized/lowercased: map=%v", store.emails)
	}
	msgs := sender.all()
	if len(msgs) != 2 {
		t.Fatalf("sent %d emails, want 2", len(msgs))
	}
	if msgs[0].To != "new.user@example.com" || msgs[0].From != cfg.EmailFrom {
		t.Fatalf("unexpected message envelope: %+v", msgs[0])
	}
	token := tokenFromMessage(t, msgs[0].Text)
	hash := magicTokenHash(cfg.MagicLinkSecret, token)
	store.mu.Lock()
	_, storedRaw := store.links[token]
	_, storedHash := store.links[hash]
	linkCount := len(store.links)
	store.mu.Unlock()
	if storedRaw || !storedHash || linkCount != 2 {
		t.Fatalf("magic link must be stored hashed only: raw=%v hash=%v count=%d", storedRaw, storedHash, linkCount)
	}

	verifyRec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": token}, csrf, csrfCookie)
	if verifyRec.Code != http.StatusOK {
		t.Fatalf("verify status = %d body=%s", verifyRec.Code, verifyRec.Body.String())
	}
	var verified struct {
		User User `json:"user"`
	}
	decodeBody(t, verifyRec, &verified)
	if verified.User.Email != "new.user@example.com" || !verified.User.EmailVerified {
		t.Fatalf("unexpected verified user: %+v", verified.User)
	}

	sessionCookie := lastCookie(verifyRec, "loker_session")
	if sessionCookie == nil {
		t.Fatal("missing session cookie")
	}
	if !sessionCookie.HttpOnly || !sessionCookie.Secure || sessionCookie.SameSite != http.SameSiteLaxMode {
		t.Fatalf("session cookie not hardened: %+v", sessionCookie)
	}
	if strings.TrimPrefix(sessionCookie.Domain, ".") != "loker.example.com" || sessionCookie.Path != "/" {
		t.Fatalf("session cookie scope wrong: %+v", sessionCookie)
	}
	if sessionCookie.Value == "" || sessionCookie.MaxAge <= 0 {
		t.Fatalf("session cookie value/maxage wrong: %+v", sessionCookie)
	}
	rotatedCSRF := lastCookie(verifyRec, "loker_csrf")
	if rotatedCSRF == nil || rotatedCSRF.Value == csrfCookie.Value {
		t.Fatalf("csrf token was not rotated on login: %+v", rotatedCSRF)
	}

	sessionHash := sessionTokenHash(cfg.SessionSecret, sessionCookie.Value)
	store.mu.Lock()
	_, sessionByHash := store.sess[sessionHash]
	_, sessionByRaw := store.sess[sessionCookie.Value]
	store.mu.Unlock()
	if !sessionByHash || sessionByRaw {
		t.Fatalf("session must be stored by keyed hash: hash=%v raw=%v", sessionByHash, sessionByRaw)
	}

	replay := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": token}, rotatedCSRF.Value, rotatedCSRF)
	if replay.Code != http.StatusBadRequest {
		t.Fatalf("replay status = %d body=%s", replay.Code, replay.Body.String())
	}
	if activeCookie(replay, "loker_session") != nil {
		t.Fatal("replayed token must not issue a session cookie")
	}

	sessionRec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessionCookie)
	if sessionRec.Code != http.StatusOK {
		t.Fatalf("session status = %d body=%s", sessionRec.Code, sessionRec.Body.String())
	}
	var sessionBody struct {
		Authenticated bool `json:"authenticated"`
		User          User `json:"user"`
	}
	decodeBody(t, sessionRec, &sessionBody)
	if !sessionBody.Authenticated || sessionBody.User.Email != "new.user@example.com" {
		t.Fatalf("unexpected session body: %+v", sessionBody)
	}

	bogus := &http.Cookie{Name: "loker_session", Value: "bogus"}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", bogus); rec.Code != http.StatusUnauthorized {
		t.Fatalf("bogus session status = %d", rec.Code)
	}

	logText := logs.String()
	for _, forbidden := range []string{
		"new.user@example.com", "New.User@Example.COM", "existing@example.com",
		token, sessionCookie.Value, hash, sessionHash,
	} {
		if strings.Contains(logText, forbidden) {
			t.Fatalf("logs leaked %q: %s", forbidden, logText)
		}
	}
}

func TestMagicLinkRateLimitsAndValidation(t *testing.T) {
	cfg := testConfig()
	cfg.MagicLinkEmailCap = 2
	cfg.MagicLinkIPCap = 3
	cfg.VerifyIPCap = 2
	store := newFakeStore()
	sender := &fakeSender{}
	clock := &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)}
	h := newTestHandler(t, cfg, store, nil, sender, slog.New(slog.NewJSONHandler(&bytes.Buffer{}, nil)), clock.Now)
	csrf, csrfCookie := getCSRF(t, h)

	for i := range 2 {
		rec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "a@example.com"}, csrf, csrfCookie)
		if rec.Code != http.StatusAccepted {
			t.Fatalf("request %d status = %d body=%s", i+1, rec.Code, rec.Body.String())
		}
	}
	limited := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "a@example.com"}, csrf, csrfCookie)
	if limited.Code != http.StatusTooManyRequests || limited.Header().Get("Retry-After") == "" {
		t.Fatalf("email rate limit status = %d headers=%v body=%s", limited.Code, limited.Header(), limited.Body.String())
	}
	if len(sender.all()) != 2 {
		t.Fatalf("rate-limited request must not send email")
	}

	// IP cap is 3; the two accepted requests above plus this one hit the cap.
	if rec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "b@example.com"}, csrf, csrfCookie); rec.Code != http.StatusAccepted {
		t.Fatalf("b request status = %d body=%s", rec.Code, rec.Body.String())
	}
	if rec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "c@example.com"}, csrf, csrfCookie); rec.Code != http.StatusTooManyRequests {
		t.Fatalf("IP rate limit status = %d body=%s", rec.Code, rec.Body.String())
	}

	invalid := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "not-an-email"}, csrf, csrfCookie)
	if invalid.Code != http.StatusBadRequest {
		t.Fatalf("invalid email status = %d body=%s", invalid.Code, invalid.Body.String())
	}
	if len(sender.all()) != 3 {
		t.Fatalf("invalid email must not send email")
	}

	for i := range 2 {
		rec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": "bad-token"}, csrf, csrfCookie)
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("bad verify %d status = %d body=%s", i+1, rec.Code, rec.Body.String())
		}
	}
	if rec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": "bad-token"}, csrf, csrfCookie); rec.Code != http.StatusTooManyRequests {
		t.Fatalf("verify rate limit status = %d body=%s", rec.Code, rec.Body.String())
	}
}

func TestMagicLinkExpiryAndInactiveAccounts(t *testing.T) {
	cfg := testConfig()
	cfg.VerifyIPCap = 100
	store := newFakeStore()
	sender := &fakeSender{}
	clock := &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)}
	h := newTestHandler(t, cfg, store, nil, sender, slog.New(slog.NewJSONHandler(&bytes.Buffer{}, nil)), clock.Now)
	csrf, csrfCookie := getCSRF(t, h)

	token := requestMagicLink(t, h, sender, csrf, csrfCookie, "expire@example.com")
	clock.now = clock.now.Add(16 * time.Minute)
	if rec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": token}, csrf, csrfCookie); rec.Code != http.StatusBadRequest {
		t.Fatalf("expired verify status = %d body=%s", rec.Code, rec.Body.String())
	}

	pending, err := store.FindOrCreateUserByEmail(context.Background(), "pending@example.com")
	if err != nil {
		t.Fatalf("seed pending user: %v", err)
	}
	store.mu.Lock()
	u := store.users[pending.ID]
	u.Status = "pending_deletion"
	store.users[pending.ID] = u
	store.mu.Unlock()
	before := len(sender.all())
	rec := sendPost(t, h, "/v1/auth/magic-link", map[string]string{"email": "pending@example.com"}, csrf, csrfCookie)
	if rec.Code != http.StatusAccepted {
		t.Fatalf("pending account request status = %d body=%s", rec.Code, rec.Body.String())
	}
	if len(sender.all()) != before {
		t.Fatal("pending-deletion account must not receive magic links")
	}

	disabled, err := store.FindOrCreateUserByEmail(context.Background(), "disabled@example.com")
	if err != nil {
		t.Fatalf("seed disabled user: %v", err)
	}
	store.mu.Lock()
	u = store.users[disabled.ID]
	u.Status = "disabled"
	store.users[disabled.ID] = u
	store.mu.Unlock()
	raw := "disabled-token"
	if err := store.CreateMagicLink(context.Background(), disabled.ID,
		magicTokenHash(cfg.MagicLinkSecret, raw), clock.now.Add(15*time.Minute), "", ""); err != nil {
		t.Fatalf("seed disabled link: %v", err)
	}
	if rec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": raw}, csrf, csrfCookie); rec.Code != http.StatusBadRequest {
		t.Fatalf("disabled verify status = %d body=%s", rec.Code, rec.Body.String())
	}
}

func TestGoogleOAuthStartCallbackCancelAndErrors(t *testing.T) {
	cfg := testConfig()
	store := newFakeStore()
	provider := &fakeProvider{identity: GoogleIdentity{
		Sub:           "google-sub-1",
		Email:         "  Mixed.User@Gmail.COM ",
		EmailVerified: true,
		Name:          "Mixed User",
		Picture:       "https://pic.example/a.png",
	}}
	clock := &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)}
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	h := newTestHandler(t, cfg, store, provider, &fakeSender{}, logger, clock.Now)

	startURL := "https://api.loker.example.com/v1/auth/google/start?redirect_uri=" +
		url.QueryEscape("https://app.loker.example.com/auth/done")
	startRec := sendGet(t, h, startURL)
	if startRec.Code != http.StatusFound {
		t.Fatalf("start status = %d body=%s", startRec.Code, startRec.Body.String())
	}
	loc, err := url.Parse(startRec.Header().Get("Location"))
	if err != nil {
		t.Fatalf("parse auth URL: %v", err)
	}
	if loc.Host != "accounts.google.com" || loc.Path != "/o/oauth2/v2/auth" {
		t.Fatalf("unexpected google auth URL: %s", loc)
	}
	q := loc.Query()
	if q.Get("code_challenge_method") != "S256" ||
		q.Get("state") == "" || q.Get("nonce") == "" || q.Get("code_challenge") == "" {
		t.Fatalf("missing oauth params: %v", q)
	}

	stateCookie := lastCookie(startRec, "loker_oauth_state")
	if stateCookie == nil || !stateCookie.HttpOnly || !stateCookie.Secure ||
		stateCookie.SameSite != http.SameSiteLaxMode || stateCookie.Path != "/v1/auth/google/callback" {
		t.Fatalf("oauth state cookie not hardened: %+v", stateCookie)
	}
	st, err := verifyOAuthState(cfg.SessionSecret, stateCookie.Value, clock.now)
	if err != nil {
		t.Fatalf("verify state cookie: %v", err)
	}
	if st.State != q.Get("state") || st.Nonce != q.Get("nonce") || st.RedirectURI != "https://app.loker.example.com/auth/done" {
		t.Fatalf("state cookie mismatch: %+v vs query=%v", st, q)
	}
	if codeChallengeS256(st.Verifier) != q.Get("code_challenge") {
		t.Fatal("PKCE S256 challenge does not match verifier")
	}
	provider.mu.Lock()
	if provider.state != q.Get("state") || provider.nonce != q.Get("nonce") || provider.challenge != q.Get("code_challenge") {
		t.Fatalf("provider received wrong oauth params: %+v", provider)
	}
	provider.expectedCode = "auth-code"
	provider.expectedVerifier = st.Verifier
	provider.mu.Unlock()

	cbURL := "https://api.loker.example.com/v1/auth/google/callback?code=auth-code&state=" + url.QueryEscape(st.State)
	cbRec := sendGet(t, h, cbURL, stateCookie)
	if cbRec.Code != http.StatusFound {
		t.Fatalf("callback status = %d body=%s", cbRec.Code, cbRec.Body.String())
	}
	if got := cbRec.Header().Get("Location"); got != "https://app.loker.example.com/auth/done?auth=ok" {
		t.Fatalf("callback redirect = %q", got)
	}
	sessionCookie := activeCookie(cbRec, "loker_session")
	if sessionCookie == nil || !sessionCookie.HttpOnly || !sessionCookie.Secure || sessionCookie.SameSite != http.SameSiteLaxMode {
		t.Fatalf("callback session cookie not hardened: %+v", sessionCookie)
	}
	if activeCookie(cbRec, "loker_csrf") == nil {
		t.Fatal("callback did not issue csrf cookie")
	}
	if activeCookie(cbRec, "loker_oauth_state") != nil {
		t.Fatal("oauth state cookie should be cleared after callback")
	}
	if id, ok := store.subs["google-sub-1"]; !ok {
		t.Fatal("google_sub not linked")
	} else if u := store.users[id]; u.Email != "mixed.user@gmail.com" || !u.EmailVerified {
		t.Fatalf("unexpected google user: %+v", u)
	}
	sessionRec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessionCookie)
	if sessionRec.Code != http.StatusOK || !strings.Contains(sessionRec.Body.String(), "mixed.user@gmail.com") {
		t.Fatalf("google session status=%d body=%s", sessionRec.Code, sessionRec.Body.String())
	}

	// User cancels at Google.
	startRec = sendGet(t, h, startURL)
	stateCookie = lastCookie(startRec, "loker_oauth_state")
	st, err = verifyOAuthState(cfg.SessionSecret, stateCookie.Value, clock.now)
	if err != nil {
		t.Fatalf("verify cancel state: %v", err)
	}
	cancelRec := sendGet(t, h,
		"https://api.loker.example.com/v1/auth/google/callback?error=access_denied&state="+url.QueryEscape(st.State), stateCookie)
	if cancelRec.Code != http.StatusFound || !strings.Contains(cancelRec.Header().Get("Location"), "auth_error=cancelled") {
		t.Fatalf("cancel status=%d location=%q", cancelRec.Code, cancelRec.Header().Get("Location"))
	}
	if activeCookie(cancelRec, "loker_session") != nil {
		t.Fatal("cancelled oauth must not issue a session")
	}

	// State mismatch and missing cookie.
	startRec = sendGet(t, h, startURL)
	stateCookie = lastCookie(startRec, "loker_oauth_state")
	if rec := sendGet(t, h,
		"https://api.loker.example.com/v1/auth/google/callback?code=auth-code&state=wrong", stateCookie); rec.Code != http.StatusBadRequest {
		t.Fatalf("state mismatch status = %d body=%s", rec.Code, rec.Body.String())
	}
	if rec := sendGet(t, h,
		"https://api.loker.example.com/v1/auth/google/callback?code=auth-code&state=anything"); rec.Code != http.StatusBadRequest {
		t.Fatalf("missing state cookie status = %d body=%s", rec.Code, rec.Body.String())
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/google/start?redirect_uri="+url.QueryEscape("https://evil.example/steal")); rec.Code != http.StatusBadRequest {
		t.Fatalf("disallowed redirect status = %d body=%s", rec.Code, rec.Body.String())
	}

	// Provider exchange failure and unverified email.
	provider.mu.Lock()
	provider.err = errors.New("provider down")
	provider.mu.Unlock()
	startRec = sendGet(t, h, startURL)
	stateCookie = lastCookie(startRec, "loker_oauth_state")
	st, _ = verifyOAuthState(cfg.SessionSecret, stateCookie.Value, clock.now)
	failRec := sendGet(t, h,
		"https://api.loker.example.com/v1/auth/google/callback?code=auth-code&state="+url.QueryEscape(st.State), stateCookie)
	if failRec.Code != http.StatusFound || !strings.Contains(failRec.Header().Get("Location"), "auth_error=oauth_failed") {
		t.Fatalf("provider failure status=%d location=%q", failRec.Code, failRec.Header().Get("Location"))
	}
	provider.mu.Lock()
	provider.err = nil
	provider.identity.EmailVerified = false
	provider.mu.Unlock()
	startRec = sendGet(t, h, startURL)
	stateCookie = lastCookie(startRec, "loker_oauth_state")
	st, _ = verifyOAuthState(cfg.SessionSecret, stateCookie.Value, clock.now)
	provider.mu.Lock()
	provider.expectedVerifier = st.Verifier
	provider.mu.Unlock()
	unverifiedRec := sendGet(t, h,
		"https://api.loker.example.com/v1/auth/google/callback?code=auth-code&state="+url.QueryEscape(st.State), stateCookie)
	if unverifiedRec.Code != http.StatusFound || !strings.Contains(unverifiedRec.Header().Get("Location"), "auth_error=oauth_failed") {
		t.Fatalf("unverified failure status=%d location=%q", unverifiedRec.Code, unverifiedRec.Header().Get("Location"))
	}

	// Provider not configured.
	hNoGoogle := newTestHandler(t, cfg, store, nil, &fakeSender{}, logger, clock.Now)
	if rec := sendGet(t, hNoGoogle, startURL); rec.Code != http.StatusServiceUnavailable {
		t.Fatalf("unconfigured google status = %d body=%s", rec.Code, rec.Body.String())
	}

	logText := logs.String()
	for _, forbidden := range []string{"Mixed.User@Gmail.COM", "mixed.user@gmail.com", "auth-code", st.State, st.Verifier} {
		if strings.Contains(logText, forbidden) {
			t.Fatalf("logs leaked %q: %s", forbidden, logText)
		}
	}
}

func TestCSRFAndSessionRotationLogoutAllAccountDeletion(t *testing.T) {
	cfg := testConfig()
	cfg.VerifyIPCap = 100
	store := newFakeStore()
	sender := &fakeSender{}
	clock := &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)}
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	h := newTestHandler(t, cfg, store, nil, sender, logger, clock.Now)

	login := func(emailAddr, csrfToken string, csrfCookie *http.Cookie) (*http.Cookie, string, *http.Cookie) {
		token := requestMagicLink(t, h, sender, csrfToken, csrfCookie, emailAddr)
		rec := sendPost(t, h, "/v1/auth/magic-link/verify", map[string]string{"token": token}, csrfToken, csrfCookie)
		if rec.Code != http.StatusOK {
			t.Fatalf("login %s status = %d body=%s", emailAddr, rec.Code, rec.Body.String())
		}
		sc := activeCookie(rec, "loker_session")
		cc := lastCookie(rec, "loker_csrf")
		if sc == nil || cc == nil {
			t.Fatalf("login %s missing cookies", emailAddr)
		}
		return sc, cc.Value, cc
	}

	csrfToken, csrfCookie := getCSRF(t, h)
	sessA, csrfAToken, csrfACookie := login("user@example.com", csrfToken, csrfCookie)
	sessB, csrfBToken, csrfBCookie := login("user@example.com", csrfAToken, csrfACookie)

	// CSRF checks.
	if rec := sendPost(t, h, "/v1/auth/logout", nil, "", nil, sessA); rec.Code != http.StatusForbidden {
		t.Fatalf("logout without csrf status = %d", rec.Code)
	}
	if rec := sendPost(t, h, "/v1/auth/logout", nil, "wrong-token", csrfACookie, sessA); rec.Code != http.StatusForbidden {
		t.Fatalf("logout with wrong csrf status = %d", rec.Code)
	}
	req := httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/auth/logout", strings.NewReader("{}"))
	req.Header.Set("Origin", "https://evil.example")
	req.Header.Set("X-CSRF-Token", csrfACookie.Value)
	req.AddCookie(csrfACookie)
	req.AddCookie(sessA)
	evilRec := httptest.NewRecorder()
	h.ServeHTTP(evilRec, req)
	if evilRec.Code != http.StatusForbidden {
		t.Fatalf("logout with evil origin status = %d", evilRec.Code)
	}

	logoutRec := sendPost(t, h, "/v1/auth/logout", nil, csrfAToken, csrfACookie, sessA)
	if logoutRec.Code != http.StatusOK {
		t.Fatalf("logout status = %d body=%s", logoutRec.Code, logoutRec.Body.String())
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessA); rec.Code != http.StatusUnauthorized {
		t.Fatalf("logged-out session status = %d", rec.Code)
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessB); rec.Code != http.StatusOK {
		t.Fatalf("other session status = %d body=%s", rec.Code, rec.Body.String())
	}

	rotateRec := sendPost(t, h, "/v1/auth/session/rotate", nil, csrfBToken, csrfBCookie, sessB)
	if rotateRec.Code != http.StatusOK {
		t.Fatalf("rotate status = %d body=%s", rotateRec.Code, rotateRec.Body.String())
	}
	sessC := activeCookie(rotateRec, "loker_session")
	csrfC := lastCookie(rotateRec, "loker_csrf")
	if sessC == nil || csrfC == nil || sessC.Value == sessB.Value {
		t.Fatalf("session did not rotate: new=%v old=%v", sessC, sessB)
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessB); rec.Code != http.StatusUnauthorized {
		t.Fatalf("old rotated session status = %d", rec.Code)
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessC); rec.Code != http.StatusOK {
		t.Fatalf("new rotated session status = %d", rec.Code)
	}

	sessD, _, _ := login("user@example.com", csrfC.Value, csrfC)
	logoutAll := sendPost(t, h, "/v1/auth/logout-all", nil, csrfC.Value, csrfC, sessC)
	if logoutAll.Code != http.StatusOK {
		t.Fatalf("logout-all status = %d body=%s", logoutAll.Code, logoutAll.Body.String())
	}
	for _, sc := range []*http.Cookie{sessC, sessD} {
		if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sc); rec.Code != http.StatusUnauthorized {
			t.Fatalf("session after logout-all status = %d", rec.Code)
		}
	}

	csrfE, csrfECookie := getCSRF(t, h)
	sessE, _, csrfEVerify := login("delete@example.com", csrfE, csrfECookie)
	deleteRec := sendPost(t, h, "/v1/auth/account/delete", nil, csrfEVerify.Value, csrfEVerify, sessE)
	if deleteRec.Code != http.StatusAccepted || !strings.Contains(deleteRec.Body.String(), "pending_deletion") {
		t.Fatalf("account delete status = %d body=%s", deleteRec.Code, deleteRec.Body.String())
	}
	store.mu.Lock()
	deletionRequests := store.deletionRequests
	var status string
	for _, u := range store.users {
		if u.Email == "delete@example.com" {
			status = u.Status
		}
	}
	store.mu.Unlock()
	if status != "pending_deletion" || deletionRequests != 1 {
		t.Fatalf("deletion hook not applied: status=%q requests=%d", status, deletionRequests)
	}
	if rec := sendGet(t, h, "https://api.loker.example.com/v1/auth/session", sessE); rec.Code != http.StatusUnauthorized {
		t.Fatalf("deleted session status = %d", rec.Code)
	}
	if activeCookie(deleteRec, "loker_session") != nil {
		t.Fatal("account delete must clear session cookie")
	}

	logText := logs.String()
	for _, forbidden := range []string{"user@example.com", "delete@example.com", sessE.Value, csrfEVerify.Value} {
		if strings.Contains(logText, forbidden) {
			t.Fatalf("logs leaked %q: %s", forbidden, logText)
		}
	}
}

func TestAuthCORSAllowlist(t *testing.T) {
	cfg := testConfig()
	h := newTestHandler(t, cfg, newFakeStore(), nil, &fakeSender{},
		slog.New(slog.NewJSONHandler(&bytes.Buffer{}, nil)), (&testClock{now: time.Now()}).Now)

	pre := httptest.NewRequest(http.MethodOptions, "https://api.loker.example.com/v1/auth/magic-link", nil)
	pre.Header.Set("Origin", "https://app.loker.example.com")
	pre.Header.Set("Access-Control-Request-Method", "POST")
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, pre)
	if rec.Code != http.StatusNoContent ||
		rec.Header().Get("Access-Control-Allow-Origin") != "https://app.loker.example.com" ||
		!strings.Contains(rec.Header().Get("Access-Control-Allow-Headers"), "X-CSRF-Token") {
		t.Fatalf("allowed preflight status=%d headers=%v", rec.Code, rec.Header())
	}

	preBad := httptest.NewRequest(http.MethodOptions, "https://api.loker.example.com/v1/auth/magic-link", nil)
	preBad.Header.Set("Origin", "https://evil.example")
	recBad := httptest.NewRecorder()
	h.ServeHTTP(recBad, preBad)
	if recBad.Code != http.StatusForbidden {
		t.Fatalf("disallowed preflight status = %d", recBad.Code)
	}

	getReq := httptest.NewRequest(http.MethodGet, "https://api.loker.example.com/v1/auth/csrf", nil)
	getReq.Header.Set("Origin", "https://app.loker.example.com")
	getRec := httptest.NewRecorder()
	h.ServeHTTP(getRec, getReq)
	if getRec.Code != http.StatusOK ||
		getRec.Header().Get("Access-Control-Allow-Origin") != "https://app.loker.example.com" ||
		getRec.Header().Get("Access-Control-Allow-Credentials") != "true" {
		t.Fatalf("GET cors status=%d headers=%v", getRec.Code, getRec.Header())
	}

	// State-changing request with a disallowed Origin is rejected even with valid CSRF.
	csrf, csrfCookie := getCSRF(t, h)
	var body bytes.Buffer
	_ = json.NewEncoder(&body).Encode(map[string]string{"email": "a@example.com"})
	bad := httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/auth/magic-link", &body)
	bad.Header.Set("Content-Type", "application/json")
	bad.Header.Set("Origin", "https://evil.example")
	bad.Header.Set("X-CSRF-Token", csrf)
	bad.AddCookie(csrfCookie)
	badRec := httptest.NewRecorder()
	h.ServeHTTP(badRec, bad)
	if badRec.Code != http.StatusForbidden {
		t.Fatalf("bad-origin POST status = %d body=%s", badRec.Code, badRec.Body.String())
	}
}

package auth

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/evanhfw/loker/go/internal/email"
)

// AccountObjectDeleter removes user-owned private objects on account deletion.
type AccountObjectDeleter interface {
	DeleteUserObjects(ctx context.Context, userID string) error
}

// Deps are the runtime dependencies of the auth routes.
type Deps struct {
	Config   Config
	Store    Store
	Provider OAuthProvider
	Email    email.Sender
	Storage  AccountObjectDeleter
	Logger   *slog.Logger
	Now      func() time.Time
}

// Handler serves the /v1/auth endpoints.
type Handler struct {
	cfg      Config
	store    Store
	provider OAuthProvider
	email    email.Sender
	storage  AccountObjectDeleter
	logger   *slog.Logger
	now      func() time.Time
	limiter  *rateLimiter
}

// NewHandler constructs an auth handler.
func NewHandler(deps Deps) *Handler {
	cfg := deps.Config.withDefaults()
	logger := deps.Logger
	if logger == nil {
		logger = slog.Default()
	}
	now := deps.Now
	if now == nil {
		now = time.Now
	}
	sender := deps.Email
	if sender == nil {
		sender = email.TestSender{}
	}
	return &Handler{
		cfg:      cfg,
		store:    deps.Store,
		provider: deps.Provider,
		email:    sender,
		storage:  deps.Storage,
		logger:   logger,
		now:      now,
		limiter:  newRateLimiter(cfg.RateLimitWindow),
	}
}

// RegisterRoutes adds the auth API routes to mux and returns the handler so
// other API routes can reuse session/CSRF authentication.
func RegisterRoutes(mux *http.ServeMux, deps Deps) *Handler {
	h := NewHandler(deps)
	mux.Handle("GET /v1/auth/csrf", h.wrap(h.handleCSRF))
	mux.Handle("GET /v1/auth/session", h.wrap(h.handleSession))
	mux.Handle("POST /v1/auth/magic-link", h.wrap(h.handleMagicLinkRequest))
	mux.Handle("POST /v1/auth/magic-link/verify", h.wrap(h.handleMagicLinkVerify))
	mux.Handle("GET /v1/auth/google/start", h.wrap(h.handleGoogleStart))
	mux.Handle("GET /v1/auth/google/callback", h.wrap(h.handleGoogleCallback))
	mux.Handle("POST /v1/auth/logout", h.wrap(h.handleLogout))
	mux.Handle("POST /v1/auth/logout-all", h.wrap(h.handleLogoutAll))
	mux.Handle("POST /v1/auth/session/rotate", h.wrap(h.handleSessionRotate))
	mux.Handle("POST /v1/auth/account/delete", h.wrap(h.handleAccountDelete))
	mux.Handle("OPTIONS /v1/auth/", h.wrap(h.handlePreflight))
	return h
}

// Ready reports whether auth storage and secrets are configured.
func (h *Handler) Ready() bool {
	return h.store != nil && h.cfg.authConfigured()
}

// Authenticate resolves the session cookie and writes a 401 response when the
// caller is not authenticated.
func (h *Handler) Authenticate(w http.ResponseWriter, r *http.Request) (User, bool) {
	user, _, _, _, ok := h.requireUser(w, r)
	return user, ok
}

// CheckCSRF validates the signed CSRF cookie, matching header, and origin.
func (h *Handler) CheckCSRF(w http.ResponseWriter, r *http.Request) bool {
	return h.requireCSRF(w, r)
}

// OriginAllowed reports whether origin is in the configured allowlist.
func (h *Handler) OriginAllowed(origin string) bool {
	return h.cfg.originAllowed(origin)
}

func (h *Handler) wrap(next http.HandlerFunc) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if origin := r.Header.Get("Origin"); origin != "" && h.cfg.originAllowed(origin) {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Add("Vary", "Origin")
			w.Header().Set("Access-Control-Allow-Credentials", "true")
		}
		next(w, r)
	})
}

func (h *Handler) handlePreflight(w http.ResponseWriter, r *http.Request) {
	origin := r.Header.Get("Origin")
	if origin == "" || !h.cfg.originAllowed(origin) {
		writeAuthJSON(w, http.StatusForbidden, map[string]string{"error": "origin not allowed"})
		return
	}
	w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
	w.Header().Set("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token")
	w.Header().Set("Access-Control-Max-Age", "600")
	w.WriteHeader(http.StatusNoContent)
}

func (h *Handler) ready(w http.ResponseWriter) bool {
	if h.store == nil || !h.cfg.authConfigured() {
		writeAuthJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "auth unavailable"})
		return false
	}
	return true
}

func (h *Handler) readyGoogle(w http.ResponseWriter) bool {
	if !h.ready(w) {
		return false
	}
	if h.provider == nil || !h.cfg.googleConfigured() {
		writeAuthJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "google oauth unavailable"})
		return false
	}
	return true
}

func (h *Handler) requireCSRF(w http.ResponseWriter, r *http.Request) bool {
	if origin := r.Header.Get("Origin"); origin != "" && !h.cfg.originAllowed(origin) {
		writeAuthJSON(w, http.StatusForbidden, map[string]string{"error": "csrf check failed"})
		return false
	}
	cookie, err := r.Cookie(h.cfg.CSRFCookieName)
	if err != nil || !verifyCSRF(h.cfg.SessionSecret, cookie.Value) {
		writeAuthJSON(w, http.StatusForbidden, map[string]string{"error": "csrf check failed"})
		return false
	}
	header := r.Header.Get("X-CSRF-Token")
	if header == "" || subtle.ConstantTimeCompare([]byte(header), []byte(cookie.Value)) != 1 {
		writeAuthJSON(w, http.StatusForbidden, map[string]string{"error": "csrf check failed"})
		return false
	}
	return true
}

func (h *Handler) ensureCSRF(w http.ResponseWriter, r *http.Request) (string, error) {
	if cookie, err := r.Cookie(h.cfg.CSRFCookieName); err == nil && verifyCSRF(h.cfg.SessionSecret, cookie.Value) {
		return cookie.Value, nil
	}
	token, err := h.newCSRFToken()
	if err != nil {
		return "", err
	}
	h.setCSRFCookie(w, token)
	return token, nil
}

func (h *Handler) newCSRFToken() (string, error) {
	raw, err := randomToken(32)
	if err != nil {
		return "", err
	}
	return signCSRF(h.cfg.SessionSecret, raw), nil
}

func (h *Handler) setCSRFCookie(w http.ResponseWriter, value string) {
	maxAge := int(h.cfg.SessionTTL / time.Second)
	if maxAge < 1 {
		maxAge = 1
	}
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.CSRFCookieName,
		Value:    value,
		Path:     "/",
		Domain:   h.cfg.SessionCookieDomain,
		Expires:  h.now().Add(h.cfg.SessionTTL),
		MaxAge:   maxAge,
		HttpOnly: false,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
}

func (h *Handler) setSessionCookie(w http.ResponseWriter, token string, expires time.Time) {
	maxAge := int(expires.Sub(h.now()) / time.Second)
	if maxAge < 1 {
		maxAge = 1
	}
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.SessionCookieName,
		Value:    token,
		Path:     "/",
		Domain:   h.cfg.SessionCookieDomain,
		Expires:  expires,
		MaxAge:   maxAge,
		HttpOnly: true,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
}

func (h *Handler) setOAuthStateCookie(w http.ResponseWriter, value string, expires time.Time) {
	maxAge := int(expires.Sub(h.now()) / time.Second)
	if maxAge < 1 {
		maxAge = 1
	}
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.OAuthStateCookieName,
		Value:    value,
		Path:     "/v1/auth/google/callback",
		Expires:  expires,
		MaxAge:   maxAge,
		HttpOnly: true,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
}

func (h *Handler) clearOAuthStateCookie(w http.ResponseWriter) {
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.OAuthStateCookieName,
		Value:    "",
		Path:     "/v1/auth/google/callback",
		Expires:  time.Unix(1, 0).UTC(),
		MaxAge:   -1,
		HttpOnly: true,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
}

func (h *Handler) clearCookies(w http.ResponseWriter) {
	expired := time.Unix(1, 0).UTC()
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.SessionCookieName,
		Value:    "",
		Path:     "/",
		Domain:   h.cfg.SessionCookieDomain,
		Expires:  expired,
		MaxAge:   -1,
		HttpOnly: true,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
	http.SetCookie(w, &http.Cookie{
		Name:     h.cfg.CSRFCookieName,
		Value:    "",
		Path:     "/",
		Domain:   h.cfg.SessionCookieDomain,
		Expires:  expired,
		MaxAge:   -1,
		HttpOnly: false,
		Secure:   h.cfg.SessionCookieSecure,
		SameSite: http.SameSiteLaxMode,
	})
}

func (h *Handler) requireUser(w http.ResponseWriter, r *http.Request) (User, Session, string, string, bool) {
	cookie, err := r.Cookie(h.cfg.SessionCookieName)
	if err != nil || cookie.Value == "" {
		writeAuthJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthenticated"})
		return User{}, Session{}, "", "", false
	}
	raw := cookie.Value
	hash := sessionTokenHash(h.cfg.SessionSecret, raw)
	user, sess, err := h.store.SessionByTokenHash(r.Context(), hash, h.now())
	if err != nil {
		if errors.Is(err, ErrNotFound) || errors.Is(err, ErrInactive) {
			writeAuthJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthenticated"})
			return User{}, Session{}, "", "", false
		}
		h.logError(r, "session lookup failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not load session"})
		return User{}, Session{}, "", "", false
	}
	return user, sess, raw, hash, true
}

func (h *Handler) handleCSRF(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	token, err := h.ensureCSRF(w, r)
	if err != nil {
		h.logError(r, "issue csrf token failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not issue csrf token"})
		return
	}
	writeAuthJSON(w, http.StatusOK, map[string]string{"csrf_token": token})
}

func (h *Handler) handleSession(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if _, err := h.ensureCSRF(w, r); err != nil {
		h.logError(r, "issue csrf token failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not issue csrf token"})
		return
	}
	user, _, _, _, ok := h.requireUser(w, r)
	if !ok {
		return
	}
	writeAuthJSON(w, http.StatusOK, map[string]any{
		"authenticated": true,
		"user":          user,
	})
}

type magicLinkRequest struct {
	Email       string `json:"email"`
	RedirectURI string `json:"redirect_uri"`
}

func (h *Handler) handleMagicLinkRequest(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	var body magicLinkRequest
	if err := readJSONBody(w, r, &body); err != nil {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid request"})
		return
	}
	emailAddr, ok := NormalizeEmail(body.Email)
	if !ok {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid email"})
		return
	}
	redirectURI := strings.TrimSpace(body.RedirectURI)
	if redirectURI == "" {
		redirectURI = h.cfg.BaseURL
	}
	if !h.cfg.redirectAllowed(redirectURI) {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid redirect_uri"})
		return
	}

	now := h.now()
	ip := h.clientIP(r)
	if ip == "" {
		ip = "unknown"
	}
	if !h.limiter.AllowAll(now,
		rateRule{key: "magic-email:" + emailAddr, limit: h.cfg.MagicLinkEmailCap},
		rateRule{key: "magic-ip:" + ip, limit: h.cfg.MagicLinkIPCap},
	) {
		w.Header().Set("Retry-After", fmt.Sprintf("%d", int(h.cfg.RateLimitWindow.Seconds())))
		writeAuthJSON(w, http.StatusTooManyRequests, map[string]string{"error": "too many requests"})
		return
	}

	user, err := h.store.FindOrCreateUserByEmail(r.Context(), emailAddr)
	if err != nil {
		h.logError(r, "find or create user failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not process request"})
		return
	}

	// Inactive/pending-deletion accounts get the same generic response without mail.
	if user.Status == "active" {
		token, err := randomToken(32)
		if err != nil {
			h.logError(r, "generate magic token failed", err)
			writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not process request"})
			return
		}
		tokenHash := magicTokenHash(h.cfg.MagicLinkSecret, token)
		expires := now.Add(h.cfg.MagicLinkTTL)
		if err := h.store.CreateMagicLink(r.Context(), user.ID, tokenHash, expires, r.UserAgent(), ip); err != nil {
			h.logError(r, "store magic link failed", err)
			writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not process request"})
			return
		}
		link := appendQuery(redirectURI, url.Values{"token": {token}})
		rendered, renderErr := email.RenderMagicLink(email.MagicLinkData{
			Link:      link,
			ExpiresIn: h.cfg.MagicLinkTTL,
		})
		if renderErr != nil {
			h.logError(r, "render magic link email failed", renderErr)
			writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not process request"})
			return
		}
		msg := email.Message{
			From:           h.cfg.EmailFrom,
			To:             emailAddr,
			Subject:        rendered.Subject,
			Text:           rendered.Text,
			HTML:           rendered.HTML,
			Template:       email.TemplateMagicLink,
			UserID:         user.ID,
			IdempotencyKey: "magic_link:" + tokenHash,
		}
		if err := h.email.Send(r.Context(), msg); err != nil {
			h.logError(r, "send magic link email failed", err)
		}
	}

	writeAuthJSON(w, http.StatusAccepted, map[string]string{
		"message": "if that email can sign in, a magic link has been sent",
	})
}

type magicLinkVerify struct {
	Token string `json:"token"`
}

func (h *Handler) handleMagicLinkVerify(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	var body magicLinkVerify
	if err := readJSONBody(w, r, &body); err != nil || strings.TrimSpace(body.Token) == "" {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid or expired link"})
		return
	}
	now := h.now()
	ip := h.clientIP(r)
	if ip == "" {
		ip = "unknown"
	}
	if !h.limiter.AllowAll(now, rateRule{key: "verify-ip:" + ip, limit: h.cfg.VerifyIPCap}) {
		w.Header().Set("Retry-After", fmt.Sprintf("%d", int(h.cfg.RateLimitWindow.Seconds())))
		writeAuthJSON(w, http.StatusTooManyRequests, map[string]string{"error": "too many requests"})
		return
	}

	user, err := h.store.ConsumeMagicLink(r.Context(), magicTokenHash(h.cfg.MagicLinkSecret, body.Token), now)
	if err != nil {
		if errors.Is(err, ErrNotFound) || errors.Is(err, ErrInactive) {
			writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid or expired link"})
			return
		}
		h.logError(r, "consume magic link failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not verify link"})
		return
	}

	sessionToken, csrfToken, expires, err := h.createSession(r, user, ip, now)
	if err != nil {
		h.logError(r, "create session failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not create session"})
		return
	}
	h.setSessionCookie(w, sessionToken, expires)
	h.setCSRFCookie(w, csrfToken)
	writeAuthJSON(w, http.StatusOK, map[string]any{"user": user})
}

func (h *Handler) createSession(r *http.Request, user User, ip string, now time.Time) (string, string, time.Time, error) {
	sessionToken, err := randomToken(32)
	if err != nil {
		return "", "", time.Time{}, err
	}
	csrfToken, err := h.newCSRFToken()
	if err != nil {
		return "", "", time.Time{}, err
	}
	expires := now.Add(h.cfg.SessionTTL)
	hash := sessionTokenHash(h.cfg.SessionSecret, sessionToken)
	if err := h.store.CreateSession(r.Context(), user.ID, hash, expires, r.UserAgent(), ip, now); err != nil {
		return "", "", time.Time{}, err
	}
	return sessionToken, csrfToken, expires, nil
}

func (h *Handler) handleGoogleStart(w http.ResponseWriter, r *http.Request) {
	if !h.readyGoogle(w) {
		return
	}
	redirectURI := strings.TrimSpace(r.URL.Query().Get("redirect_uri"))
	if redirectURI == "" {
		redirectURI = h.cfg.BaseURL
	}
	if !h.cfg.redirectAllowed(redirectURI) {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid redirect_uri"})
		return
	}
	state, err := randomToken(32)
	if err != nil {
		h.logError(r, "generate oauth state failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not start oauth"})
		return
	}
	nonce, err := randomToken(32)
	if err != nil {
		h.logError(r, "generate oauth nonce failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not start oauth"})
		return
	}
	verifier, err := randomToken(32)
	if err != nil {
		h.logError(r, "generate pkce verifier failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not start oauth"})
		return
	}
	expires := h.now().Add(h.cfg.OAuthStateTTL)
	cookieValue, err := signOAuthState(h.cfg.SessionSecret, oauthState{
		State:       state,
		Nonce:       nonce,
		Verifier:    verifier,
		RedirectURI: redirectURI,
		ExpiresAt:   expires.Unix(),
	})
	if err != nil {
		h.logError(r, "sign oauth state failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not start oauth"})
		return
	}
	h.setOAuthStateCookie(w, cookieValue, expires)
	w.Header().Set("Cache-Control", "no-store")
	authURL := h.provider.AuthURL(state, nonce, codeChallengeS256(verifier))
	http.Redirect(w, r, authURL, http.StatusFound)
}

func (h *Handler) handleGoogleCallback(w http.ResponseWriter, r *http.Request) {
	if !h.readyGoogle(w) {
		return
	}
	now := h.now()
	cookie, err := r.Cookie(h.cfg.OAuthStateCookieName)
	if err != nil {
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid oauth state"})
		return
	}
	st, err := verifyOAuthState(h.cfg.SessionSecret, cookie.Value, now)
	if err != nil {
		h.clearOAuthStateCookie(w)
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid oauth state"})
		return
	}
	queryState := r.URL.Query().Get("state")
	if !constantEqual(queryState, st.State) {
		h.clearOAuthStateCookie(w)
		writeAuthJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid oauth state"})
		return
	}
	if oauthErr := r.URL.Query().Get("error"); oauthErr != "" {
		h.clearOAuthStateCookie(w)
		code := "oauth_failed"
		if oauthErr == "access_denied" {
			code = "cancelled"
		}
		h.redirectAuth(w, r, st.RedirectURI, code)
		return
	}
	code := r.URL.Query().Get("code")
	if code == "" {
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}

	identity, err := h.provider.Exchange(r.Context(), code, st.Verifier, st.Nonce)
	if err != nil {
		h.logError(r, "google oauth exchange failed", err)
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}
	if !identity.EmailVerified {
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}
	emailAddr, ok := NormalizeEmail(identity.Email)
	if !ok {
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}
	identity.Email = emailAddr

	user, err := h.store.UpsertGoogleUser(r.Context(), identity)
	if err != nil {
		h.logError(r, "google user upsert failed", err)
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}
	sessionToken, csrfToken, expires, err := h.createSession(r, user, h.clientIP(r), now)
	if err != nil {
		h.logError(r, "create session failed", err)
		h.clearOAuthStateCookie(w)
		h.redirectAuth(w, r, st.RedirectURI, "oauth_failed")
		return
	}
	h.clearOAuthStateCookie(w)
	h.setSessionCookie(w, sessionToken, expires)
	h.setCSRFCookie(w, csrfToken)
	h.redirectAuth(w, r, st.RedirectURI, "")
}

func (h *Handler) redirectAuth(w http.ResponseWriter, r *http.Request, redirectURI, errorCode string) {
	w.Header().Set("Cache-Control", "no-store")
	target := redirectURI
	if errorCode != "" {
		target = appendQuery(redirectURI, url.Values{"auth_error": {errorCode}})
	} else {
		target = appendQuery(redirectURI, url.Values{"auth": {"ok"}})
	}
	http.Redirect(w, r, target, http.StatusFound)
}

func (h *Handler) handleLogout(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	_, _, _, hash, ok := h.requireUser(w, r)
	if !ok {
		return
	}
	if err := h.store.RevokeSession(r.Context(), hash, h.now()); err != nil {
		h.logError(r, "revoke session failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not logout"})
		return
	}
	h.clearCookies(w)
	writeAuthJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (h *Handler) handleLogoutAll(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	user, _, _, _, ok := h.requireUser(w, r)
	if !ok {
		return
	}
	if _, err := h.store.RevokeAllSessions(r.Context(), user.ID, h.now()); err != nil {
		h.logError(r, "revoke all sessions failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not logout"})
		return
	}
	h.clearCookies(w)
	writeAuthJSON(w, http.StatusOK, map[string]bool{"ok": true})
}

func (h *Handler) handleSessionRotate(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	_, _, _, oldHash, ok := h.requireUser(w, r)
	if !ok {
		return
	}
	newToken, err := randomToken(32)
	if err != nil {
		h.logError(r, "generate session token failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not rotate session"})
		return
	}
	csrfToken, err := h.newCSRFToken()
	if err != nil {
		h.logError(r, "issue csrf token failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not rotate session"})
		return
	}
	newHash := sessionTokenHash(h.cfg.SessionSecret, newToken)
	user, sess, err := h.store.RotateSession(r.Context(), oldHash, newHash, h.now())
	if err != nil {
		if errors.Is(err, ErrNotFound) || errors.Is(err, ErrInactive) {
			writeAuthJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthenticated"})
			return
		}
		h.logError(r, "rotate session failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not rotate session"})
		return
	}
	h.setSessionCookie(w, newToken, sess.ExpiresAt)
	h.setCSRFCookie(w, csrfToken)
	writeAuthJSON(w, http.StatusOK, map[string]any{"authenticated": true, "user": user})
}

func (h *Handler) handleAccountDelete(w http.ResponseWriter, r *http.Request) {
	if !h.ready(w) {
		return
	}
	if !h.requireCSRF(w, r) {
		return
	}
	user, _, _, _, ok := h.requireUser(w, r)
	if !ok {
		return
	}
	if err := h.store.RequestAccountDeletion(r.Context(), user.ID, h.now()); err != nil {
		if errors.Is(err, ErrNotFound) {
			writeAuthJSON(w, http.StatusUnauthorized, map[string]string{"error": "unauthenticated"})
			return
		}
		h.logError(r, "account deletion request failed", err)
		writeAuthJSON(w, http.StatusInternalServerError, map[string]string{"error": "could not request deletion"})
		return
	}
	if h.storage != nil {
		if err := h.storage.DeleteUserObjects(r.Context(), user.ID); err != nil {
			h.logger.ErrorContext(r.Context(), "account object deletion failed",
				"error_type", fmt.Sprintf("%T", err))
		}
	}
	h.clearCookies(w)
	link := strings.TrimRight(h.cfg.BaseURL, "/")
	if link != "" {
		link += "/settings#email"
	}
	notice, noticeErr := email.RenderAccountSecurityNotice(email.AccountNoticeData{
		Title: "Account deletion requested",
		Body:  "Your Loker account is scheduled for deletion and all active sessions have been signed out. If you did not request this, contact support immediately.",
		Link:  link,
		CTA:   "Open Loker settings",
	})
	if noticeErr != nil {
		h.logError(r, "render account deletion email failed", noticeErr)
	} else if sendErr := h.email.Send(r.Context(), email.Message{
		From:           h.cfg.EmailFrom,
		To:             user.Email,
		Subject:        notice.Subject,
		Text:           notice.Text,
		HTML:           notice.HTML,
		Template:       email.TemplateAccountSecurity,
		UserID:         user.ID,
		IdempotencyKey: "account_security:deletion:" + user.ID,
	}); sendErr != nil {
		h.logError(r, "send account deletion email failed", sendErr)
	}
	h.logger.InfoContext(r.Context(), "account deletion requested")
	writeAuthJSON(w, http.StatusAccepted, map[string]string{"status": "pending_deletion"})
}

func (h *Handler) clientIP(r *http.Request) string {
	if h.cfg.TrustProxy {
		if xff := r.Header.Get("X-Forwarded-For"); xff != "" {
			first := strings.TrimSpace(strings.Split(xff, ",")[0])
			if ip := net.ParseIP(first); ip != nil {
				return ip.String()
			}
		}
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		host = r.RemoteAddr
	}
	if ip := net.ParseIP(strings.TrimSpace(host)); ip != nil {
		return ip.String()
	}
	return ""
}

func (h *Handler) logError(r *http.Request, msg string, err error) {
	h.logger.ErrorContext(r.Context(), msg, "error_type", fmt.Sprintf("%T", err))
}

func readJSONBody(w http.ResponseWriter, r *http.Request, dest any) error {
	r.Body = http.MaxBytesReader(w, r.Body, 16<<10)
	dec := json.NewDecoder(r.Body)
	return dec.Decode(dest)
}

func writeAuthJSON(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

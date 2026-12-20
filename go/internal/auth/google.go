package auth

import (
	"context"
	"crypto"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"
)

// GoogleIdentity is the verified subset of Google ID token claims.
type GoogleIdentity struct {
	Sub           string
	Email         string
	EmailVerified bool
	Name          string
	Picture       string
}

// OAuthProvider abstracts Google OAuth/OIDC so handlers can use fakes in tests.
type OAuthProvider interface {
	AuthURL(state, nonce, codeChallenge string) string
	Exchange(ctx context.Context, code, codeVerifier, nonce string) (GoogleIdentity, error)
}

// GoogleProvider implements Authorization Code + PKCE and ID token validation.
type GoogleProvider struct {
	cfg    GoogleConfig
	client *http.Client
	now    func() time.Time

	jwksMu     sync.Mutex
	jwksKeys   map[string]*rsa.PublicKey
	jwksAt     time.Time
	jwksExpiry time.Time
}

// NewGoogleProvider builds the real Google OAuth/OIDC provider.
func NewGoogleProvider(cfg GoogleConfig, client *http.Client) (*GoogleProvider, error) {
	cfg = Config{Google: cfg}.withDefaults().Google
	if cfg.ClientID == "" || cfg.ClientSecret == "" || cfg.RedirectURI == "" {
		return nil, errors.New("google oauth requires client id, client secret, and redirect uri")
	}
	if client == nil {
		client = &http.Client{Timeout: 10 * time.Second}
	}
	return &GoogleProvider{cfg: cfg, client: client, now: time.Now}, nil
}

// AuthURL returns the Google authorization endpoint with PKCE and OIDC params.
func (p *GoogleProvider) AuthURL(state, nonce, codeChallenge string) string {
	q := url.Values{}
	q.Set("client_id", p.cfg.ClientID)
	q.Set("redirect_uri", p.cfg.RedirectURI)
	q.Set("response_type", "code")
	q.Set("scope", "openid email profile")
	q.Set("state", state)
	q.Set("nonce", nonce)
	q.Set("code_challenge", codeChallenge)
	q.Set("code_challenge_method", "S256")
	q.Set("prompt", "select_account")
	return p.cfg.AuthURL + "?" + q.Encode()
}

type tokenResponse struct {
	IDToken string `json:"id_token"`
	Error   string `json:"error"`
}

// Exchange swaps the authorization code and verifies the returned ID token.
func (p *GoogleProvider) Exchange(ctx context.Context, code, codeVerifier, nonce string) (GoogleIdentity, error) {
	if code == "" || codeVerifier == "" || nonce == "" {
		return GoogleIdentity{}, errors.New("missing oauth exchange parameters")
	}
	form := url.Values{}
	form.Set("grant_type", "authorization_code")
	form.Set("code", code)
	form.Set("client_id", p.cfg.ClientID)
	form.Set("client_secret", p.cfg.ClientSecret)
	form.Set("redirect_uri", p.cfg.RedirectURI)
	form.Set("code_verifier", codeVerifier)

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.cfg.TokenURL, strings.NewReader(form.Encode()))
	if err != nil {
		return GoogleIdentity{}, errors.New("build token request")
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Accept", "application/json")

	resp, err := p.client.Do(req)
	if err != nil {
		return GoogleIdentity{}, fmt.Errorf("google token request failed: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return GoogleIdentity{}, fmt.Errorf("google token endpoint status %d", resp.StatusCode)
	}
	var tr tokenResponse
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&tr); err != nil {
		return GoogleIdentity{}, errors.New("decode token response")
	}
	if tr.Error != "" {
		return GoogleIdentity{}, errors.New("google token exchange rejected")
	}
	if tr.IDToken == "" {
		return GoogleIdentity{}, errors.New("missing id_token")
	}
	return p.verifyIDToken(ctx, tr.IDToken, nonce)
}

type idTokenHeader struct {
	Alg string `json:"alg"`
	Kid string `json:"kid"`
}

type idTokenClaims struct {
	Iss           string          `json:"iss"`
	Aud           json.RawMessage `json:"aud"`
	Sub           string          `json:"sub"`
	Email         string          `json:"email"`
	EmailVerified bool            `json:"email_verified"`
	Name          string          `json:"name"`
	Picture       string          `json:"picture"`
	Nonce         string          `json:"nonce"`
	Exp           int64           `json:"exp"`
	Iat           int64           `json:"iat"`
}

func (p *GoogleProvider) verifyIDToken(ctx context.Context, token, expectedNonce string) (GoogleIdentity, error) {
	parts := strings.Split(token, ".")
	if len(parts) != 3 {
		return GoogleIdentity{}, errors.New("malformed id token")
	}
	headerBytes, err := b64.DecodeString(parts[0])
	if err != nil {
		return GoogleIdentity{}, errors.New("malformed id token header")
	}
	var hdr idTokenHeader
	if err := json.Unmarshal(headerBytes, &hdr); err != nil {
		return GoogleIdentity{}, errors.New("malformed id token header")
	}
	if hdr.Alg != "RS256" || hdr.Kid == "" {
		return GoogleIdentity{}, errors.New("unsupported id token algorithm")
	}
	sig, err := b64.DecodeString(parts[2])
	if err != nil {
		return GoogleIdentity{}, errors.New("malformed id token signature")
	}
	pub, err := p.publicKey(ctx, hdr.Kid)
	if err != nil {
		return GoogleIdentity{}, err
	}
	signingInput := parts[0] + "." + parts[1]
	digest := sha256.Sum256([]byte(signingInput))
	if err := rsa.VerifyPKCS1v15(pub, crypto.SHA256, digest[:], sig); err != nil {
		return GoogleIdentity{}, errors.New("invalid id token signature")
	}

	payload, err := b64.DecodeString(parts[1])
	if err != nil {
		return GoogleIdentity{}, errors.New("malformed id token payload")
	}
	var claims idTokenClaims
	if err := json.Unmarshal(payload, &claims); err != nil {
		return GoogleIdentity{}, errors.New("malformed id token payload")
	}

	now := p.now()
	if claims.Exp == 0 || !time.Unix(claims.Exp, 0).After(now) {
		return GoogleIdentity{}, errors.New("id token expired")
	}
	if claims.Iat > 0 && time.Unix(claims.Iat, 0).After(now.Add(5*time.Minute)) {
		return GoogleIdentity{}, errors.New("id token issued in the future")
	}
	if !validIssuer(p.cfg.Issuer, claims.Iss) {
		return GoogleIdentity{}, errors.New("unexpected id token issuer")
	}
	if !audienceContains(claims.Aud, p.cfg.ClientID) {
		return GoogleIdentity{}, errors.New("unexpected id token audience")
	}
	if claims.Nonce == "" || subtle.ConstantTimeCompare([]byte(claims.Nonce), []byte(expectedNonce)) != 1 {
		return GoogleIdentity{}, errors.New("id token nonce mismatch")
	}
	if claims.Sub == "" {
		return GoogleIdentity{}, errors.New("missing id token subject")
	}
	if !claims.EmailVerified {
		return GoogleIdentity{}, errors.New("google email not verified")
	}
	email, ok := NormalizeEmail(claims.Email)
	if !ok {
		return GoogleIdentity{}, errors.New("invalid google email")
	}
	return GoogleIdentity{
		Sub:           claims.Sub,
		Email:         email,
		EmailVerified: true,
		Name:          claims.Name,
		Picture:       claims.Picture,
	}, nil
}

func validIssuer(configured, got string) bool {
	if got == configured {
		return true
	}
	googleIssuers := map[string]bool{
		"accounts.google.com":         true,
		"https://accounts.google.com": true,
	}
	return googleIssuers[configured] && googleIssuers[got]
}

func audienceContains(raw json.RawMessage, want string) bool {
	var single string
	if err := json.Unmarshal(raw, &single); err == nil {
		return single == want
	}
	var list []string
	if err := json.Unmarshal(raw, &list); err == nil {
		for _, aud := range list {
			if aud == want {
				return true
			}
		}
	}
	return false
}

type jwk struct {
	Kty string `json:"kty"`
	Kid string `json:"kid"`
	Alg string `json:"alg"`
	Use string `json:"use"`
	N   string `json:"n"`
	E   string `json:"e"`
}

type jwksDocument struct {
	Keys []jwk `json:"keys"`
}

func (p *GoogleProvider) publicKey(ctx context.Context, kid string) (*rsa.PublicKey, error) {
	now := p.now()
	p.jwksMu.Lock()
	if p.jwksKeys != nil && now.Before(p.jwksExpiry) {
		if key, ok := p.jwksKeys[kid]; ok {
			p.jwksMu.Unlock()
			return key, nil
		}
		if now.Sub(p.jwksAt) < time.Minute {
			p.jwksMu.Unlock()
			return nil, errors.New("unknown id token signing key")
		}
	}
	p.jwksMu.Unlock()

	keys, cacheFor, err := p.fetchJWKS(ctx)
	if err != nil {
		return nil, err
	}
	p.jwksMu.Lock()
	p.jwksKeys = keys
	p.jwksAt = now
	p.jwksExpiry = now.Add(cacheFor)
	p.jwksMu.Unlock()

	key, ok := keys[kid]
	if !ok {
		return nil, errors.New("unknown id token signing key")
	}
	return key, nil
}

func (p *GoogleProvider) fetchJWKS(ctx context.Context) (map[string]*rsa.PublicKey, time.Duration, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, p.cfg.JWKSURL, nil)
	if err != nil {
		return nil, 0, errors.New("build jwks request")
	}
	resp, err := p.client.Do(req)
	if err != nil {
		return nil, 0, fmt.Errorf("fetch google jwks: %w", err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, 0, fmt.Errorf("google jwks status %d", resp.StatusCode)
	}
	var doc jwksDocument
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&doc); err != nil {
		return nil, 0, errors.New("decode google jwks")
	}
	keys := make(map[string]*rsa.PublicKey, len(doc.Keys))
	for _, k := range doc.Keys {
		if k.Kty != "RSA" || k.Kid == "" || (k.Alg != "" && k.Alg != "RS256") || (k.Use != "" && k.Use != "sig") {
			continue
		}
		nBytes, err := decodeJWKPart(k.N)
		if err != nil {
			continue
		}
		eBytes, err := decodeJWKPart(k.E)
		if err != nil {
			continue
		}
		e := new(big.Int).SetBytes(eBytes)
		if e.Sign() <= 0 || !e.IsInt64() || e.Int64() > 1<<31-1 {
			continue
		}
		keys[k.Kid] = &rsa.PublicKey{
			N: new(big.Int).SetBytes(nBytes),
			E: int(e.Int64()),
		}
	}
	if len(keys) == 0 {
		return nil, 0, errors.New("google jwks contained no usable keys")
	}
	return keys, time.Hour, nil
}

func decodeJWKPart(raw string) ([]byte, error) {
	if b, err := base64.RawURLEncoding.DecodeString(raw); err == nil {
		return b, nil
	}
	return base64.URLEncoding.DecodeString(raw)
}

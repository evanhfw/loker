package auth

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/url"
	"strings"
	"time"
)

var b64 = base64.RawURLEncoding

func randomToken(n int) (string, error) {
	buf := make([]byte, n)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return b64.EncodeToString(buf), nil
}

func hmacHex(secret, purpose, value string) string {
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(purpose))
	mac.Write([]byte{0})
	mac.Write([]byte(value))
	return hex.EncodeToString(mac.Sum(nil))
}

func sessionTokenHash(secret, token string) string {
	return hmacHex(secret, "session-token", token)
}

func magicTokenHash(secret, token string) string {
	return hmacHex(secret, "magic-link-token", token)
}

func signCSRF(secret, token string) string {
	return token + "." + hmacHex(secret, "csrf", token)
}

func verifyCSRF(secret, value string) bool {
	token, sig, ok := strings.Cut(value, ".")
	if !ok || token == "" || sig == "" {
		return false
	}
	expected := hmacHex(secret, "csrf", token)
	return subtle.ConstantTimeCompare([]byte(sig), []byte(expected)) == 1
}

type oauthState struct {
	State       string `json:"state"`
	Nonce       string `json:"nonce"`
	Verifier    string `json:"verifier"`
	RedirectURI string `json:"redirect_uri"`
	ExpiresAt   int64  `json:"expires_at"`
}

func signOAuthState(secret string, st oauthState) (string, error) {
	raw, err := json.Marshal(st)
	if err != nil {
		return "", err
	}
	payload := b64.EncodeToString(raw)
	return payload + "." + hmacHex(secret, "oauth-state", payload), nil
}

func verifyOAuthState(secret, value string, now time.Time) (oauthState, error) {
	payload, sig, ok := strings.Cut(value, ".")
	if !ok || payload == "" || sig == "" {
		return oauthState{}, errors.New("malformed oauth state")
	}
	expected := hmacHex(secret, "oauth-state", payload)
	if subtle.ConstantTimeCompare([]byte(sig), []byte(expected)) != 1 {
		return oauthState{}, errors.New("invalid oauth state signature")
	}
	raw, err := b64.DecodeString(payload)
	if err != nil {
		return oauthState{}, errors.New("invalid oauth state payload")
	}
	var st oauthState
	if err := json.Unmarshal(raw, &st); err != nil {
		return oauthState{}, errors.New("invalid oauth state payload")
	}
	if st.State == "" || st.Nonce == "" || st.Verifier == "" || st.RedirectURI == "" {
		return oauthState{}, errors.New("incomplete oauth state")
	}
	if now.Unix() >= st.ExpiresAt {
		return oauthState{}, errors.New("expired oauth state")
	}
	return st, nil
}

func constantEqual(a, b string) bool {
	if len(a) != len(b) {
		return false
	}
	return subtle.ConstantTimeCompare([]byte(a), []byte(b)) == 1
}

func appendQuery(base string, values url.Values) string {
	u, err := url.Parse(base)
	if err != nil {
		return base
	}
	q := u.Query()
	for k, vs := range values {
		for _, v := range vs {
			q.Set(k, v)
		}
	}
	u.RawQuery = q.Encode()
	return u.String()
}

func codeChallengeS256(verifier string) string {
	sum := sha256.Sum256([]byte(verifier))
	return b64.EncodeToString(sum[:])
}

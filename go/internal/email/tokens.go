package email

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"strings"
	"time"
)

// UnsubscribeScopeDailyPicks authorizes digest preference changes only.
const UnsubscribeScopeDailyPicks = "daily_picks"

// ErrInvalidUnsubscribeToken means the token is malformed, tampered, or expired.
var ErrInvalidUnsubscribeToken = errors.New("invalid unsubscribe token")

// UnsubscribeClaims is the signed payload carried in an unsubscribe URL.
type UnsubscribeClaims struct {
	V     int    `json:"v"`
	UID   string `json:"uid"`
	Scope string `json:"scope"`
	Exp   int64  `json:"exp"`
}

// SignUnsubscribeToken creates a compact HMAC-signed no-login token. The JSON
// field order matches the Python digest worker implementation.
func SignUnsubscribeToken(secret, userID, scope string, expiresAt time.Time) (string, error) {
	if strings.TrimSpace(secret) == "" {
		return "", errors.New("unsubscribe secret is not configured")
	}
	if strings.TrimSpace(userID) == "" || strings.TrimSpace(scope) == "" {
		return "", errors.New("unsubscribe token requires user and scope")
	}
	claims := UnsubscribeClaims{
		V:     1,
		UID:   userID,
		Scope: scope,
		Exp:   expiresAt.UTC().Unix(),
	}
	payload, err := json.Marshal(claims)
	if err != nil {
		return "", err
	}
	encoded := base64.RawURLEncoding.EncodeToString(payload)
	return encoded + "." + signUnsubscribe(secret, encoded), nil
}

// VerifyUnsubscribeToken checks the signature, scope, and expiry.
func VerifyUnsubscribeToken(secret, token string, now time.Time) (UnsubscribeClaims, error) {
	if strings.TrimSpace(secret) == "" {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	parts := strings.Split(strings.TrimSpace(token), ".")
	if len(parts) != 2 || parts[0] == "" || parts[1] == "" {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	expected := signUnsubscribe(secret, parts[0])
	if !hmac.Equal([]byte(parts[1]), []byte(expected)) {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	var claims UnsubscribeClaims
	if err := json.Unmarshal(raw, &claims); err != nil {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	if claims.V != 1 || strings.TrimSpace(claims.UID) == "" ||
		claims.Scope != UnsubscribeScopeDailyPicks || claims.Exp <= now.UTC().Unix() {
		return UnsubscribeClaims{}, ErrInvalidUnsubscribeToken
	}
	return claims, nil
}

func signUnsubscribe(secret, encodedPayload string) string {
	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write([]byte(encodedPayload))
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

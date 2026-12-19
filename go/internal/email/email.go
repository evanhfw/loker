// Package email defines the transactional email boundary for the Go API.
package email

import (
	"context"
	"fmt"
	"os"
	"strings"
)

// Template names stored in app.email_outbox.template.
const (
	TemplateMagicLink        = "magic_link"
	TemplateDailyPicksDigest = "daily_picks_digest"
	TemplateAccountSecurity  = "account_security"
)

// Message is a rendered transactional email ready for the outbox.
type Message struct {
	From           string
	To             string
	Subject        string
	Text           string
	HTML           string
	Template       string
	IdempotencyKey string
	UserID         string
	ReplyTo        string
	Headers        map[string]string
}

// Sender delivers transactional email. In the API this enqueues into
// app.email_outbox; tests may use an in-memory fake.
type Sender interface {
	Send(ctx context.Context, msg Message) error
}

// TestSender accepts messages without making any external request.
type TestSender struct{}

// Send discards the message.
func (TestSender) Send(context.Context, Message) error { return nil }

// LoadFromEnv selects the configured provider for standalone test tooling.
// The API enqueues into app.email_outbox and the Python worker handles real
// delivery; unknown providers fail closed to the no-send test sender.
func LoadFromEnv() (Sender, string, error) {
	provider := strings.ToLower(strings.TrimSpace(os.Getenv("EMAIL_PROVIDER")))
	switch provider {
	case "", "test", "noop":
		return TestSender{}, "test", nil
	default:
		return TestSender{}, provider, fmt.Errorf("email provider %q is not configured in this build", provider)
	}
}

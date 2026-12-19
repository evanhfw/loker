// Package email defines the transactional email boundary for the Go API.
package email

import (
	"context"
	"fmt"
	"os"
	"strings"
)

// Message is a plain-text transactional email.
type Message struct {
	From    string
	To      string
	Subject string
	Text    string
}

// Sender delivers transactional email. Real providers are wired in issue #24.
type Sender interface {
	Send(ctx context.Context, msg Message) error
}

// TestSender accepts messages without making any external request.
type TestSender struct{}

// Send discards the message.
func (TestSender) Send(context.Context, Message) error { return nil }

// LoadFromEnv selects the configured provider. Only test/noop is implemented
// in this issue; any other value is rejected so staging never sends real mail
// until the email-provider issue explicitly wires one.
func LoadFromEnv() (Sender, string, error) {
	provider := strings.ToLower(strings.TrimSpace(os.Getenv("EMAIL_PROVIDER")))
	switch provider {
	case "", "test", "noop":
		return TestSender{}, "test", nil
	default:
		return TestSender{}, provider, fmt.Errorf("email provider %q is not configured in this build", provider)
	}
}

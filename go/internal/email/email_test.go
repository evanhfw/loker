package email

import "testing"

func TestLoadFromEnvDefaultsToTestModeAndRejectsUnknown(t *testing.T) {
	t.Setenv("EMAIL_PROVIDER", "")
	sender, name, err := LoadFromEnv()
	if err != nil || name != "test" || sender == nil {
		t.Fatalf("default LoadFromEnv = %v, %q, %v", sender, name, err)
	}
	if err := sender.Send(t.Context(), Message{To: "user@example.com", Subject: "s", Text: "t"}); err != nil {
		t.Fatalf("test sender Send: %v", err)
	}

	t.Setenv("EMAIL_PROVIDER", "resend")
	sender, name, err = LoadFromEnv()
	if err == nil || name != "resend" || sender == nil {
		t.Fatalf("unknown provider LoadFromEnv = %v, %q, %v", sender, name, err)
	}
	if _, ok := sender.(TestSender); !ok {
		t.Fatalf("unknown provider must fail closed to TestSender, got %T", sender)
	}
}

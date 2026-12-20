package email

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestRenderMagicLinkEscapesHTMLAndKeepsPlainTextLink(t *testing.T) {
	link := `https://app.loker.example.com/?token=abc&next=<script>alert(1)</script>`
	rendered, err := RenderMagicLink(MagicLinkData{Link: link, ExpiresIn: 15 * time.Minute})
	if err != nil {
		t.Fatalf("RenderMagicLink: %v", err)
	}
	if rendered.Subject == "" || !strings.Contains(rendered.Text, "Sign in to Loker: "+link) {
		t.Fatalf("unexpected text: %q", rendered.Text)
	}
	if !strings.Contains(rendered.Text, "15 minutes") || !strings.Contains(rendered.Text, "once") {
		t.Fatalf("missing expiry warning: %q", rendered.Text)
	}
	if strings.Contains(rendered.HTML, "<script>") ||
		strings.Contains(rendered.HTML, `token=abc&next=`) ||
		!strings.Contains(rendered.HTML, `token=abc&amp;next=`) {
		t.Fatalf("HTML attribute was not escaped: %s", rendered.HTML)
	}
}

func TestRenderAccountSecurityNoticeEscapesAndValidates(t *testing.T) {
	rendered, err := RenderAccountSecurityNotice(AccountNoticeData{
		Title: "Security <alert>",
		Body:  "Body & <script>alert(1)</script>",
		Link:  "https://app.loker.example.com/settings?x=<b>",
		CTA:   "<img src=x>",
	})
	if err != nil {
		t.Fatalf("RenderAccountSecurityNotice: %v", err)
	}
	if rendered.Subject != "Security <alert>" {
		t.Fatalf("subject = %q", rendered.Subject)
	}
	for _, raw := range []string{"<script>", "<img", "x=<b>"} {
		if strings.Contains(rendered.HTML, raw) {
			t.Fatalf("HTML contains unescaped %q: %s", raw, rendered.HTML)
		}
	}
	if _, err := RenderAccountSecurityNotice(AccountNoticeData{}); err == nil {
		t.Fatal("empty notice should fail")
	}
}

func TestUnsubscribeTokenRoundTripTamperAndExpiry(t *testing.T) {
	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)
	secret := "test-unsubscribe-secret-0123456789"
	token, err := SignUnsubscribeToken(secret, "11111111-1111-4111-8111-111111111111", UnsubscribeScopeDailyPicks, now.Add(time.Hour))
	if err != nil {
		t.Fatalf("SignUnsubscribeToken: %v", err)
	}
	claims, err := VerifyUnsubscribeToken(secret, token, now)
	if err != nil || claims.UID != "11111111-1111-4111-8111-111111111111" ||
		claims.Scope != UnsubscribeScopeDailyPicks || claims.Exp != now.Add(time.Hour).Unix() {
		t.Fatalf("VerifyUnsubscribeToken = %+v, %v", claims, err)
	}
	parts := strings.Split(token, ".")
	if len(parts) != 2 {
		t.Fatalf("token format = %q", token)
	}
	tampered := parts[0] + "." + strings.Repeat("A", len(parts[1]))
	for name, candidate := range map[string]string{
		"tampered":  tampered,
		"malformed": "not-a-token",
		"empty":     "",
	} {
		if _, err := VerifyUnsubscribeToken(secret, candidate, now); !errors.Is(err, ErrInvalidUnsubscribeToken) {
			t.Fatalf("%s token error = %v, want ErrInvalidUnsubscribeToken", name, err)
		}
	}
	if _, err := VerifyUnsubscribeToken("other-secret", token, now); !errors.Is(err, ErrInvalidUnsubscribeToken) {
		t.Fatalf("wrong secret error = %v", err)
	}
	if _, err := VerifyUnsubscribeToken(secret, token, now.Add(2*time.Hour)); !errors.Is(err, ErrInvalidUnsubscribeToken) {
		t.Fatalf("expired token error = %v", err)
	}
	otherScope, err := SignUnsubscribeToken(secret, "user", "admin", now.Add(time.Hour))
	if err != nil {
		t.Fatalf("sign other scope: %v", err)
	}
	if _, err := VerifyUnsubscribeToken(secret, otherScope, now); !errors.Is(err, ErrInvalidUnsubscribeToken) {
		t.Fatalf("wrong scope error = %v", err)
	}
	if _, err := SignUnsubscribeToken("", "user", UnsubscribeScopeDailyPicks, now); err == nil {
		t.Fatal("empty secret must fail")
	}
}

func TestUnsubscribeTokenMatchesPythonWorkerVector(t *testing.T) {
	// Cross-language contract vector: the Python digest builder must produce
	// byte-identical payload encoding and signature for this input.
	secret := "test-unsubscribe-secret-0123456789"
	exp := time.Unix(1797675600, 0).UTC()
	token, err := SignUnsubscribeToken(secret, "11111111-1111-4111-8111-111111111111", UnsubscribeScopeDailyPicks, exp)
	if err != nil {
		t.Fatalf("sign: %v", err)
	}
	payload := `{"v":1,"uid":"11111111-1111-4111-8111-111111111111","scope":"daily_picks","exp":1797675600}`
	encoded := base64.RawURLEncoding.EncodeToString([]byte(payload))
	mac := hmac.New(sha256.New, []byte(secret))
	_, _ = mac.Write([]byte(encoded))
	want := encoded + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	if token != want {
		t.Fatalf("token = %q, want %q", token, want)
	}
}

type fakeUnsubscribeStore struct {
	calls  int
	userID string
	err    error
}

func (f *fakeUnsubscribeStore) UnsubscribeDigest(_ context.Context, userID string, _ time.Time) error {
	f.calls++
	f.userID = userID
	return f.err
}

func TestUnsubscribeHandlerGETConfirmPOSTApplyAndSafeLogs(t *testing.T) {
	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)
	secret := "test-unsubscribe-secret-0123456789"
	userID := "11111111-1111-4111-8111-111111111111"
	token, err := SignUnsubscribeToken(secret, userID, UnsubscribeScopeDailyPicks, now.Add(time.Hour))
	if err != nil {
		t.Fatalf("sign token: %v", err)
	}
	store := &fakeUnsubscribeStore{}
	var logs bytes.Buffer
	handler := &UnsubscribeHandler{
		SigningSecret: secret,
		Store:         store,
		Logger:        slog.New(slog.NewJSONHandler(&logs, nil)),
		Now:           func() time.Time { return now },
	}
	mux := http.NewServeMux()
	handler.RegisterRoutes(mux)

	get := httptest.NewRecorder()
	mux.ServeHTTP(get, httptest.NewRequest(http.MethodGet, "https://api.loker.example.com/v1/email/unsubscribe?token="+token, nil))
	if get.Code != http.StatusOK || !strings.Contains(get.Body.String(), "<form") || store.calls != 0 {
		t.Fatalf("GET status=%d calls=%d body=%s", get.Code, store.calls, get.Body.String())
	}

	post := httptest.NewRecorder()
	mux.ServeHTTP(post, httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/email/unsubscribe?token="+token, strings.NewReader("List-Unsubscribe=One-Click")))
	if post.Code != http.StatusOK || store.calls != 1 || store.userID != userID {
		t.Fatalf("POST status=%d calls=%d user=%q body=%s", post.Code, store.calls, store.userID, post.Body.String())
	}
	if !strings.Contains(post.Body.String(), "no longer receive Daily Picks") {
		t.Fatalf("unexpected unsubscribe confirmation: %s", post.Body.String())
	}

	bad := httptest.NewRecorder()
	mux.ServeHTTP(bad, httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/email/unsubscribe?token=bad", nil))
	if bad.Code != http.StatusBadRequest || store.calls != 1 {
		t.Fatalf("invalid token status=%d calls=%d", bad.Code, store.calls)
	}
	logText := logs.String()
	for _, forbidden := range []string{token, userID} {
		if strings.Contains(logText, forbidden) {
			t.Fatalf("logs leaked %q: %s", forbidden, logText)
		}
	}
	if !strings.Contains(logText, "digest unsubscribe applied") {
		t.Fatalf("missing audit log: %s", logText)
	}
}

func TestUnsubscribeHandlerUnavailableWithoutConfig(t *testing.T) {
	for _, handler := range []*UnsubscribeHandler{
		{Store: &fakeUnsubscribeStore{}},
		{SigningSecret: "secret"},
	} {
		mux := http.NewServeMux()
		handler.RegisterRoutes(mux)
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "https://api.loker.example.com/v1/email/unsubscribe?token=x", nil))
		if rec.Code != http.StatusServiceUnavailable {
			t.Fatalf("status = %d, want 503", rec.Code)
		}
	}
}

type fakeSuppressionStore struct {
	records []struct {
		address           string
		reason            string
		source            string
		providerMessageID string
	}
	err error
}

func (f *fakeSuppressionStore) RecordSuppression(_ context.Context, address, reason, source, providerMessageID string) error {
	if f.err != nil {
		return f.err
	}
	f.records = append(f.records, struct {
		address           string
		reason            string
		source            string
		providerMessageID string
	}{address, reason, source, providerMessageID})
	return nil
}

func signSvix(secret string, id, timestamp string, body []byte) string {
	key, _ := base64.StdEncoding.DecodeString(strings.TrimPrefix(secret, "whsec_"))
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(id + "." + timestamp + "."))
	_, _ = mac.Write(body)
	return "v1," + base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

func TestResendWebhookVerifiesSignatureAndRecordsSuppression(t *testing.T) {
	now := time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)
	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i + 1)
	}
	secret := "whsec_" + base64.StdEncoding.EncodeToString(key)
	store := &fakeSuppressionStore{}
	var logs bytes.Buffer
	handler := &ResendWebhookHandler{
		WebhookSecret: secret,
		Store:         store,
		Logger:        slog.New(slog.NewJSONHandler(&logs, nil)),
		Now:           func() time.Time { return now },
	}
	mux := http.NewServeMux()
	handler.RegisterRoutes(mux)

	post := func(eventType string, body string, sign func(string) string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/email/providers/resend/webhook", strings.NewReader(body))
		req.Header.Set("svix-id", "msg_123")
		req.Header.Set("svix-timestamp", "1797674400")
		req.Header.Set("svix-signature", sign(body))
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		return rec
	}
	validSign := func(body string) string {
		return signSvix(secret, "msg_123", "1797674400", []byte(body))
	}
	if got := now.Unix(); got != 1797674400 {
		t.Fatalf("test clock mismatch: %d", got)
	}

	bounceBody := `{"type":"email.bounced","data":{"email_id":"em_1","to":["Victim@Example.com"]}}`
	rec := post("email.bounced", bounceBody, func(string) string { return validSign(bounceBody) })
	if rec.Code != http.StatusOK || len(store.records) != 1 ||
		store.records[0].address != "victim@example.com" ||
		store.records[0].reason != "bounce" ||
		store.records[0].providerMessageID != "em_1" {
		t.Fatalf("bounce rec=%d store=%+v", rec.Code, store.records)
	}

	complaintBody := `{"type":"email.complained","data":{"email_id":"em_2","recipient":"other@example.com"}}`
	rec = post("email.complained", complaintBody, func(string) string { return validSign(complaintBody) })
	if rec.Code != http.StatusOK || len(store.records) != 2 ||
		store.records[1].reason != "complaint" || store.records[1].address != "other@example.com" {
		t.Fatalf("complaint rec=%d store=%+v", rec.Code, store.records)
	}

	ignored := `{"type":"email.delivered","data":{"email_id":"em_3","to":["victim@example.com"]}}`
	rec = post("email.delivered", ignored, func(string) string { return validSign(ignored) })
	if rec.Code != http.StatusOK || len(store.records) != 2 {
		t.Fatalf("delivered event should be ignored: rec=%d store=%+v", rec.Code, store.records)
	}

	rec = post("email.bounced", bounceBody, func(body string) string {
		return signSvix(secret, "msg_123", "1797674400", []byte(body+"x"))
	})
	if rec.Code != http.StatusUnauthorized || len(store.records) != 2 {
		t.Fatalf("bad signature rec=%d store=%+v", rec.Code, store.records)
	}

	req := httptest.NewRequest(http.MethodPost, "https://api.loker.example.com/v1/email/providers/resend/webhook", strings.NewReader(bounceBody))
	req.Header.Set("svix-id", "msg_123")
	req.Header.Set("svix-timestamp", "100")
	req.Header.Set("svix-signature", validSign(bounceBody))
	stale := httptest.NewRecorder()
	mux.ServeHTTP(stale, req)
	if stale.Code != http.StatusUnauthorized {
		t.Fatalf("stale timestamp status = %d", stale.Code)
	}

	logText := logs.String()
	for _, forbidden := range []string{"victim@example.com", "other@example.com", secret, "em_1"} {
		if strings.Contains(logText, forbidden) {
			t.Fatalf("logs leaked %q: %s", forbidden, logText)
		}
	}
}

func TestOutboxSenderRejectsHeaderInjectionWithoutDB(t *testing.T) {
	sender := &OutboxSender{}
	if err := sender.Send(context.Background(), Message{To: "a@example.com", Subject: "s"}); err == nil {
		t.Fatal("nil db should fail")
	}
	sender = NewOutboxSender(nil, "noreply@example.com")
	err := sender.Send(context.Background(), Message{From: "a@example.com", To: "b@example.com", Subject: "ok\r\nBcc: x"})
	if err == nil || !strings.Contains(err.Error(), "invalid") {
		t.Fatalf("expected header validation error, got %v", err)
	}
}

func TestLoadFromEnvDefaultsToTestModeAndRejectsUnknown(t *testing.T) {
	t.Setenv("EMAIL_PROVIDER", "")
	sender, name, err := LoadFromEnv()
	if err != nil || name != "test" || sender == nil {
		t.Fatalf("default LoadFromEnv = %v, %q, %v", sender, name, err)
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

func TestOutboxMessageJSONShapeMatchesWorkerContract(t *testing.T) {
	raw, err := json.Marshal(outboxPayload{
		From: "noreply@example.com",
		To:   "user@example.com",
		Text: "plain",
		HTML: "<p>html</p>",
		Headers: map[string]string{
			"List-Unsubscribe": "<https://api.example.com/unsubscribe>",
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(raw, &decoded); err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"from", "to", "text", "html", "headers"} {
		if _, ok := decoded[key]; !ok {
			t.Fatalf("missing payload key %q in %s", key, raw)
		}
	}
}

func TestRenderApplicationReminderEscapesHTMLAndValidates(t *testing.T) {
	when := time.Date(2026, 12, 25, 9, 0, 0, 0, time.UTC)
	rendered, err := RenderApplicationReminder(ApplicationReminderData{
		JobTitle:       "Analyst <script>alert(1)</script>",
		Company:        "Example & Co",
		FollowUpAt:     when,
		TrackerURL:     "https://app.loker.example.test/tracker#application-1?x=<b>",
		PreferencesURL: "https://app.loker.example.test/profile#email",
	})
	if err != nil {
		t.Fatalf("RenderApplicationReminder: %v", err)
	}
	if rendered.Subject == "" || !strings.Contains(rendered.Text, "Example & Co") ||
		!strings.Contains(rendered.Text, "25 Dec 2026") {
		t.Fatalf("unexpected reminder text: %q subject=%q", rendered.Text, rendered.Subject)
	}
	for _, raw := range []string{"<script>", "<b>"} {
		if strings.Contains(rendered.HTML, raw) {
			t.Fatalf("reminder HTML contains unescaped %q: %s", raw, rendered.HTML)
		}
	}
	if _, err := RenderApplicationReminder(ApplicationReminderData{FollowUpAt: when}); err == nil {
		t.Fatal("reminder without tracker link should fail")
	}
	if _, err := RenderApplicationReminder(ApplicationReminderData{TrackerURL: "https://x.test"}); err == nil {
		t.Fatal("reminder without follow-up time should fail")
	}
}

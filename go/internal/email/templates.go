package email

import (
	"bytes"
	"fmt"
	"html/template"
	"strings"
	"time"
)

// Rendered is the plain-text and HTML form of one transactional template.
type Rendered struct {
	Subject string
	Text    string
	HTML    string
}

// MagicLinkData holds the validated sign-in link and expiry shown in email.
type MagicLinkData struct {
	Link      string
	ExpiresIn time.Duration
}

// AccountNoticeData describes an account/security notice.
type AccountNoticeData struct {
	Title string
	Body  string
	Link  string
	CTA   string
}

var magicLinkHTML = template.Must(template.New("magic_link").Parse(`<!doctype html>
<html lang="en"><body>
<p>Sign in to Loker using the button below. This link can only be used once.</p>
<p><a href="{{.Link}}">Sign in to Loker</a></p>
<p>This link expires in {{.Minutes}} minutes. If you did not request it, you can ignore this email.</p>
</body></html>`))

var accountNoticeHTML = template.Must(template.New("account_security").Parse(`<!doctype html>
<html lang="en"><body>
<h1>{{.Title}}</h1>
<p>{{.Body}}</p>
{{if .Link}}<p><a href="{{.Link}}">{{if .CTA}}{{.CTA}}{{else}}Open Loker{{end}}</a></p>{{end}}
</body></html>`))

func minutesFloor(d time.Duration) int {
	m := int(d / time.Minute)
	if m < 1 {
		return 1
	}
	return m
}

// RenderMagicLink renders the magic-link template with escaped HTML.
func RenderMagicLink(data MagicLinkData) (Rendered, error) {
	link := strings.TrimSpace(data.Link)
	if link == "" {
		return Rendered{}, fmt.Errorf("magic link is empty")
	}
	minutes := minutesFloor(data.ExpiresIn)
	var html bytes.Buffer
	if err := magicLinkHTML.Execute(&html, struct {
		Link    string
		Minutes int
	}{Link: link, Minutes: minutes}); err != nil {
		return Rendered{}, fmt.Errorf("render magic link html: %w", err)
	}
	return Rendered{
		Subject: "Your Loker sign-in link",
		Text: fmt.Sprintf("Sign in to Loker: %s\n\nThis link expires in %d minutes and can only be used once.\n",
			link, minutes),
		HTML: html.String(),
	}, nil
}

// RenderAccountSecurityNotice renders an account/security notice safely.
func RenderAccountSecurityNotice(data AccountNoticeData) (Rendered, error) {
	title := strings.TrimSpace(data.Title)
	body := strings.TrimSpace(data.Body)
	if title == "" || body == "" {
		return Rendered{}, fmt.Errorf("account notice requires title and body")
	}
	var html bytes.Buffer
	if err := accountNoticeHTML.Execute(&html, struct {
		Title string
		Body  string
		Link  string
		CTA   string
	}{
		Title: title,
		Body:  body,
		Link:  strings.TrimSpace(data.Link),
		CTA:   strings.TrimSpace(data.CTA),
	}); err != nil {
		return Rendered{}, fmt.Errorf("render account notice html: %w", err)
	}
	text := title + "\n\n" + body + "\n"
	if link := strings.TrimSpace(data.Link); link != "" {
		text += "\n" + link + "\n"
	}
	return Rendered{Subject: title, Text: text, HTML: html.String()}, nil
}

// ApplicationReminderData describes a scheduled follow-up reminder.
type ApplicationReminderData struct {
	JobTitle       string
	Company        string
	FollowUpAt     time.Time
	TrackerURL     string
	PreferencesURL string
}

var applicationReminderHTML = template.Must(template.New("application_reminder").Parse(`<!doctype html>
<html lang="en"><body>
<h1>Application follow-up reminder</h1>
<p>{{.Summary}}</p>
<p>When: {{.When}}</p>
{{if .TrackerURL}}<p><a href="{{.TrackerURL}}">Open your tracker</a></p>{{end}}
{{if .PreferencesURL}}<p>You are receiving this because email reminders are on. <a href="{{.PreferencesURL}}">Manage email reminders</a>.</p>{{end}}
</body></html>`))

// RenderApplicationReminder renders a follow-up reminder with escaped HTML.
func RenderApplicationReminder(data ApplicationReminderData) (Rendered, error) {
	trackerURL := strings.TrimSpace(data.TrackerURL)
	if trackerURL == "" {
		return Rendered{}, fmt.Errorf("reminder requires a tracker link")
	}
	title := strings.TrimSpace(data.JobTitle)
	company := strings.TrimSpace(data.Company)
	summary := "Follow up on your job application."
	subject := "Application follow-up reminder"
	if title != "" && company != "" {
		summary = fmt.Sprintf("Follow up on your application for %s at %s.", title, company)
		subject = fmt.Sprintf("Follow up on %s at %s", title, company)
	} else if title != "" {
		summary = fmt.Sprintf("Follow up on your application for %s.", title)
		subject = fmt.Sprintf("Follow up on %s", title)
	}
	when := data.FollowUpAt
	if when.IsZero() {
		return Rendered{}, fmt.Errorf("reminder requires a follow-up time")
	}
	whenText := when.UTC().Format("Mon, 2 Jan 2006 15:04 MST")
	var html bytes.Buffer
	if err := applicationReminderHTML.Execute(&html, struct {
		Summary        string
		When           string
		TrackerURL     string
		PreferencesURL string
	}{
		Summary:        summary,
		When:           whenText,
		TrackerURL:     trackerURL,
		PreferencesURL: strings.TrimSpace(data.PreferencesURL),
	}); err != nil {
		return Rendered{}, fmt.Errorf("render application reminder html: %w", err)
	}
	text := summary + "\n\nWhen: " + whenText + "\n\nOpen your tracker: " + trackerURL + "\n"
	if prefs := strings.TrimSpace(data.PreferencesURL); prefs != "" {
		text += "\nManage email reminders: " + prefs + "\n"
	}
	return Rendered{Subject: subject, Text: text, HTML: html.String()}, nil
}

// Package core implements the authenticated user data API: profile,
// preferences, resume facts, CV metadata, saved jobs, applications, export and
// close reports. It is the only writer of resume facts.
package core

import (
	"bytes"
	"encoding/json"
	"errors"
	"time"

	"github.com/evanhfw/loker/go/internal/auth"
)

// ErrNotFound means the resource does not exist for the authenticated user.
var ErrNotFound = errors.New("not found")

// ErrVersionConflict means the caller's expected version is stale.
var ErrVersionConflict = errors.New("version conflict")

// ErrAlreadyExists means a unique user resource already exists.
var ErrAlreadyExists = errors.New("already exists")

// ErrReferenceNotFound means a referenced owned resource was not found.
var ErrReferenceNotFound = errors.New("reference not found")

// ErrJobNotFound means the public job slug is unknown.
var ErrJobNotFound = errors.New("job not found")

// ErrProposalReviewed means a fact proposal is no longer pending.
var ErrProposalReviewed = errors.New("proposal already reviewed")

// ErrInvalidState means the resource is not in a state that allows the action.
var ErrInvalidState = errors.New("invalid state")

// Optional distinguishes an omitted JSON field from an explicit null.
type Optional[T any] struct {
	Set   bool
	Value *T
}

// UnmarshalJSON records presence even when the field is null.
func (o *Optional[T]) UnmarshalJSON(data []byte) error {
	o.Set = true
	if bytes.Equal(bytes.TrimSpace(data), []byte("null")) {
		o.Value = nil
		return nil
	}
	var v T
	if err := json.Unmarshal(data, &v); err != nil {
		return err
	}
	o.Value = &v
	return nil
}

// Profile is the user's editable profile.
type Profile struct {
	UserID                string     `json:"user_id"`
	FullName              *string    `json:"full_name"`
	Headline              *string    `json:"headline"`
	Phone                 *string    `json:"phone"`
	Location              *string    `json:"location"`
	PortfolioURL          *string    `json:"portfolio_url"`
	LinkedInURL           *string    `json:"linkedin_url"`
	Summary               *string    `json:"summary"`
	Skills                []string   `json:"skills"`
	YearsExperience       *int       `json:"years_experience"`
	OnboardingCompletedAt *time.Time `json:"onboarding_completed_at"`
	Version               int        `json:"version"`
	CreatedAt             time.Time  `json:"created_at"`
	UpdatedAt             time.Time  `json:"updated_at"`
}

// MeResponse is the GET/PATCH /v1/me payload.
type MeResponse struct {
	User    auth.User `json:"user"`
	Profile Profile   `json:"profile"`
}

// Preferences is the user's job matching preferences.
type Preferences struct {
	UserID             string    `json:"user_id"`
	PreferredFunctions []string  `json:"preferred_functions"`
	RoleFamilies       []string  `json:"role_families"`
	PreferredLocation  *string   `json:"preferred_location"`
	WorkSetups         []string  `json:"work_setups"`
	PreferredLevel     *string   `json:"preferred_level"`
	Skills             []string  `json:"skills"`
	MinSalary          *int64    `json:"min_salary"`
	SalaryCurrency     string    `json:"salary_currency"`
	DailyPicksCadence  string    `json:"daily_picks_cadence"`
	EmailReminders     bool      `json:"email_reminders"`
	Version            int       `json:"version"`
	CreatedAt          time.Time `json:"created_at"`
	UpdatedAt          time.Time `json:"updated_at"`
}

// Fact is one resume fact/bank item.
type Fact struct {
	ID           string          `json:"id"`
	Kind         string          `json:"kind"`
	Organization *string         `json:"organization"`
	Title        *string         `json:"title"`
	Location     *string         `json:"location"`
	StartDate    *string         `json:"start_date"`
	EndDate      *string         `json:"end_date"`
	IsCurrent    bool            `json:"is_current"`
	Bullets      []string        `json:"bullets"`
	Skills       []string        `json:"skills"`
	SourceCVID   *string         `json:"source_cv_id"`
	Source       string          `json:"source"`
	Verified     bool            `json:"verified"`
	VerifiedAt   *time.Time      `json:"verified_at"`
	Metadata     json.RawMessage `json:"metadata"`
	Version      int             `json:"version"`
	CreatedAt    time.Time       `json:"created_at"`
	UpdatedAt    time.Time       `json:"updated_at"`
}

// FactProposal is a CV-extracted fact candidate awaiting explicit review.
type FactProposal struct {
	ID             string     `json:"id"`
	SourceCVID     *string    `json:"source_cv_id"`
	ParserVersion  string     `json:"parser_version"`
	Kind           string     `json:"kind"`
	Organization   *string    `json:"organization"`
	Title          *string    `json:"title"`
	Location       *string    `json:"location"`
	StartDate      *string    `json:"start_date"`
	EndDate        *string    `json:"end_date"`
	IsCurrent      bool       `json:"is_current"`
	Bullets        []string   `json:"bullets"`
	Skills         []string   `json:"skills"`
	SourceSnippet  string     `json:"source_snippet"`
	Confidence     float64    `json:"confidence"`
	Status         string     `json:"status"`
	FactBankItemID *string    `json:"fact_bank_item_id"`
	ReviewedAt     *time.Time `json:"reviewed_at"`
	CreatedAt      time.Time  `json:"created_at"`
	UpdatedAt      time.Time  `json:"updated_at"`
}

// FactProposalReviewResult returns the reviewed proposal and created fact.
type FactProposalReviewResult struct {
	Proposal FactProposal `json:"proposal"`
	Fact     *Fact        `json:"fact"`
}

// BankProfileProposal is an AI-suggested edit or new fact awaiting review.
// Before is null for new facts; Proposed is always a fact-fields object.
type BankProfileProposal struct {
	ID                string          `json:"id"`
	ThreadID          *string         `json:"thread_id"`
	Scope             string          `json:"scope"`
	Operation         string          `json:"operation"`
	TargetFactID      *string         `json:"target_fact_id"`
	TargetFactVersion *int            `json:"target_fact_version"`
	Kind              string          `json:"kind"`
	Before            json.RawMessage `json:"before"`
	Proposed          json.RawMessage `json:"proposed"`
	Evidence          json.RawMessage `json:"evidence"`
	Rationale         string          `json:"rationale"`
	Status            string          `json:"status"`
	FactBankItemID    *string         `json:"fact_bank_item_id"`
	ReviewedAt        *time.Time      `json:"reviewed_at"`
	CreatedAt         time.Time       `json:"created_at"`
	UpdatedAt         time.Time       `json:"updated_at"`
}

// BankProfileProposalReviewResult returns the reviewed proposal and fact.
type BankProfileProposalReviewResult struct {
	Proposal BankProfileProposal `json:"proposal"`
	Fact     *Fact               `json:"fact"`
}

// CV is CV file metadata; raw bytes live only in R2, never in Postgres.
type CV struct {
	ID                string     `json:"id"`
	FileName          string     `json:"file_name"`
	RoleTag           *string    `json:"role_tag"`
	MimeType          *string    `json:"mime_type"`
	SizeBytes         *int64     `json:"size_bytes"`
	SHA256            *string    `json:"sha256"`
	R2ObjectKey       *string    `json:"r2_object_key"`
	Status            string     `json:"status"`
	ParseError        *string    `json:"parse_error"`
	IncludeInAIMemory bool       `json:"include_in_ai_memory"`
	UploadedAt        time.Time  `json:"uploaded_at"`
	ParsedAt          *time.Time `json:"parsed_at"`
	DeletedAt         *time.Time `json:"deleted_at"`
	Version           int        `json:"version"`
	CreatedAt         time.Time  `json:"created_at"`
	UpdatedAt         time.Time  `json:"updated_at"`
}

// SavedJob is a job bookmarked by the user.
type SavedJob struct {
	JobKey      int64           `json:"job_key"`
	JobSnapshot json.RawMessage `json:"job_snapshot"`
	Note        *string         `json:"note"`
	Version     int             `json:"version"`
	SavedAt     time.Time       `json:"saved_at"`
	UpdatedAt   time.Time       `json:"updated_at"`
}

// Application is a tracked job application.
type Application struct {
	ID               string          `json:"id"`
	JobKey           int64           `json:"job_key"`
	JobSnapshot      json.RawMessage `json:"job_snapshot"`
	Stage            string          `json:"stage"`
	TailoredResumeID *string         `json:"tailored_resume_id"`
	CoverLetterID    *string         `json:"cover_letter_id"`
	Note             *string         `json:"note"`
	AppliedAt        *time.Time      `json:"applied_at"`
	NextFollowUpAt   *time.Time      `json:"next_follow_up_at"`
	Version          int             `json:"version"`
	CreatedAt        time.Time       `json:"created_at"`
	UpdatedAt        time.Time       `json:"updated_at"`
}

// ApplicationEvent is one immutable tracker history entry.
type ApplicationEvent struct {
	ID            string          `json:"id"`
	ApplicationID string          `json:"application_id"`
	Kind          string          `json:"kind"`
	FromStage     *string         `json:"from_stage"`
	ToStage       *string         `json:"to_stage"`
	Note          *string         `json:"note"`
	Metadata      json.RawMessage `json:"metadata"`
	CreatedAt     time.Time       `json:"created_at"`
}

// TailoredResume is exported with the user's data and returned by Resume Studio.
type TailoredResume struct {
	ID             string          `json:"id"`
	JobKey         *int64          `json:"job_key"`
	JobSnapshot    json.RawMessage `json:"job_snapshot"`
	CustomJD       *string         `json:"custom_jd"`
	TargetTitle    *string         `json:"target_title"`
	Content        json.RawMessage `json:"content"`
	FactCheck      json.RawMessage `json:"fact_check"`
	Plan           json.RawMessage `json:"plan"`
	Status         string          `json:"status"`
	ApprovedAt     *time.Time      `json:"approved_at"`
	PlanApprovedAt *time.Time      `json:"plan_approved_at"`
	ShareActive    bool            `json:"share_active"`
	SharedAt       *time.Time      `json:"shared_at"`
	ExportedAt     *time.Time      `json:"exported_at"`
	Version        int             `json:"version"`
	CreatedAt      time.Time       `json:"created_at"`
	UpdatedAt      time.Time       `json:"updated_at"`
}

// CoverLetter is a generated/edited application letter linked to a user/job.
type CoverLetter struct {
	ID               string          `json:"id"`
	JobKey           *int64          `json:"job_key"`
	JobSnapshot      json.RawMessage `json:"job_snapshot"`
	CustomJD         *string         `json:"custom_jd"`
	TailoredResumeID *string         `json:"tailored_resume_id"`
	Title            *string         `json:"title"`
	Content          string          `json:"content"`
	Tone             string          `json:"tone"`
	UserNotes        *string         `json:"user_notes"`
	Claims           json.RawMessage `json:"claims"`
	FactCheck        json.RawMessage `json:"fact_check"`
	Model            *string         `json:"model"`
	Instructions     *string         `json:"instructions"`
	Status           string          `json:"status"`
	ApprovedAt       *time.Time      `json:"approved_at"`
	GeneratedAt      *time.Time      `json:"generated_at"`
	Version          int             `json:"version"`
	CreatedAt        time.Time       `json:"created_at"`
	UpdatedAt        time.Time       `json:"updated_at"`
}

// CoverLetterVersion is one immutable snapshot used for restore/history.
type CoverLetterVersion struct {
	ID            string          `json:"id"`
	CoverLetterID string          `json:"cover_letter_id"`
	Version       int             `json:"version"`
	Title         *string         `json:"title"`
	Content       string          `json:"content"`
	Tone          string          `json:"tone"`
	Claims        json.RawMessage `json:"claims"`
	FactCheck     json.RawMessage `json:"fact_check"`
	Instructions  *string         `json:"instructions"`
	Model         *string         `json:"model"`
	CreatedAt     time.Time       `json:"created_at"`
}

// CloseReport is a user report that a public job listing is closed.
type CloseReport struct {
	ID         string     `json:"id"`
	JobKey     int64      `json:"job_key"`
	Reason     *string    `json:"reason"`
	Status     string     `json:"status"`
	ReviewedAt *time.Time `json:"reviewed_at"`
	CreatedAt  time.Time  `json:"created_at"`
	UpdatedAt  time.Time  `json:"updated_at"`
}

// ExportResponse contains all user-owned records for data export.
type ExportResponse struct {
	User                auth.User            `json:"user"`
	Profile             Profile              `json:"profile"`
	Preferences         Preferences          `json:"preferences"`
	Facts               []Fact               `json:"facts"`
	CVs                 []CV                 `json:"cvs"`
	SavedJobs           []SavedJob           `json:"saved_jobs"`
	Applications        []Application        `json:"applications"`
	ApplicationEvents   []ApplicationEvent   `json:"application_events"`
	TailoredResumes     []TailoredResume     `json:"tailored_resumes"`
	CoverLetters        []CoverLetter        `json:"cover_letters"`
	CoverLetterVersions []CoverLetterVersion `json:"cover_letter_versions"`
	CloseReports        []CloseReport        `json:"close_reports"`
	ExportedAt          time.Time            `json:"exported_at"`
}

// ListResponse is the consistent paginated list envelope.
type ListResponse[T any] struct {
	Items   []T  `json:"items"`
	Limit   int  `json:"limit"`
	Offset  int  `json:"offset"`
	Total   int  `json:"total"`
	HasMore bool `json:"has_more"`
}

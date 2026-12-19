package core

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/evanhfw/loker/go/internal/auth"
)

const (
	userColumns = `id::text, email, email_verified_at, display_name, avatar_url,
		locale, status, COALESCE(google_sub, ''), created_at`

	profileColumns = `user_id::text, full_name, headline, phone, location,
		portfolio_url, linkedin_url, summary, to_jsonb(skills)::text,
		years_experience, onboarding_completed_at, version, created_at, updated_at`

	preferencesColumns = `user_id::text, to_jsonb(preferred_functions)::text,
		to_jsonb(role_families)::text, preferred_location,
		to_jsonb(work_setups)::text, preferred_level, to_jsonb(skills)::text,
		min_salary, salary_currency, daily_picks_cadence, email_reminders,
		version, created_at, updated_at`

	factColumns = `id::text, kind, organization, title, location,
		to_char(start_date, 'YYYY-MM-DD'), to_char(end_date, 'YYYY-MM-DD'),
		is_current, bullets::text, to_jsonb(skills)::text, source_cv_id::text,
		source, verified, verified_at, metadata::text, version,
		created_at, updated_at`

	proposalColumns = `id::text, source_cv_id::text, parser_version, kind,
		organization, title, location, to_char(start_date, 'YYYY-MM-DD'),
		to_char(end_date, 'YYYY-MM-DD'), is_current, bullets::text,
		to_jsonb(skills)::text, source_snippet, confidence::float8, status,
		fact_bank_item_id::text, reviewed_at, created_at, updated_at`

	bankProfileProposalColumns = `id::text, thread_id::text, scope_key, operation,
		target_fact_id::text, target_fact_version, kind, before::text,
		proposed::text, evidence::text, rationale, status,
		fact_bank_item_id::text, reviewed_at, created_at, updated_at`

	cvColumns = `id::text, file_name, role_tag, mime_type, size_bytes, sha256,
		r2_object_key, status, parse_error, include_in_ai_memory, uploaded_at,
		parsed_at, deleted_at, version, created_at, updated_at`

	savedJobColumns = `job_key, job_snapshot::text, note, version, saved_at, updated_at`

	applicationColumns = `id::text, job_key, job_snapshot::text, stage,
		tailored_resume_id::text, cover_letter_id::text, note, applied_at,
		next_follow_up_at, version, created_at, updated_at`

	tailoredResumeColumns = `id::text, job_key, job_snapshot::text, custom_jd,
		target_title, content::text, fact_check::text, plan::text, status,
		approved_at, plan_approved_at,
		(share_token_hash IS NOT NULL AND share_revoked_at IS NULL) AS share_active,
		shared_at, exported_at, version, created_at, updated_at`

	coverLetterColumns = `id::text, job_key, job_snapshot::text, custom_jd,
		tailored_resume_id::text, title, content, tone, user_notes,
		claims::text, fact_check::text, model, instructions, status,
		approved_at, generated_at, version, created_at, updated_at`

	coverLetterVersionColumns = `id::text, cover_letter_id::text, version,
		title, content, tone, claims::text, fact_check::text,
		instructions, model, created_at`

	applicationEventColumns = `id::text, application_id::text, kind, from_stage,
		to_stage, note, metadata::text, created_at`

	closeReportColumns = `id::text, job_key, reason, status, reviewed_at,
		created_at, updated_at`
)

type rowScanner interface {
	Scan(dest ...any) error
}

type queryer interface {
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
	ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error)
}

// Store persists core user data in Postgres (schema app).
type Store struct {
	db        *sql.DB
	baseURL   string
	emailFrom string
	now       func() time.Time
}

// NewStore wraps db.
func NewStore(db *sql.DB) *Store {
	baseURL := strings.TrimRight(strings.TrimSpace(os.Getenv("AUTH_BASE_URL")), "/")
	if baseURL == "" {
		baseURL = strings.TrimRight(strings.TrimSpace(os.Getenv("PUBLIC_APP_ORIGIN")), "/")
	}
	from := strings.TrimSpace(os.Getenv("EMAIL_FROM"))
	if from == "" {
		from = "noreply@loker.example.com"
	}
	return &Store{db: db, baseURL: baseURL, emailFrom: from, now: time.Now}
}

// SetReminderConfig configures the base URL and sender used for reminder mail.
func (s *Store) SetReminderConfig(baseURL, from string) {
	if trimmed := strings.TrimRight(strings.TrimSpace(baseURL), "/"); trimmed != "" {
		s.baseURL = trimmed
	}
	if trimmed := strings.TrimSpace(from); trimmed != "" {
		s.emailFrom = trimmed
	}
}

func strPtr(v sql.NullString) *string {
	if !v.Valid {
		return nil
	}
	s := v.String
	return &s
}

func int64Ptr(v sql.NullInt64) *int64 {
	if !v.Valid {
		return nil
	}
	n := v.Int64
	return &n
}

func intPtr(v sql.NullInt64) *int {
	if !v.Valid {
		return nil
	}
	n := int(v.Int64)
	return &n
}

func timePtr(v sql.NullTime) *time.Time {
	if !v.Valid {
		return nil
	}
	t := v.Time.UTC()
	return &t
}

func nullableString(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

func nullableInt64(p *int64) any {
	if p == nil {
		return nil
	}
	return *p
}

func nullableTime(p *time.Time) any {
	if p == nil {
		return nil
	}
	return p.UTC()
}

func nullableVersion(v *int) any {
	if v == nil {
		return nil
	}
	return *v
}

func jsonList(values []string) string {
	if values == nil {
		values = []string{}
	}
	raw, _ := json.Marshal(values)
	return string(raw)
}

func decodeStringList(raw sql.NullString) []string {
	out := []string{}
	if raw.Valid && strings.TrimSpace(raw.String) != "" {
		_ = json.Unmarshal([]byte(raw.String), &out)
	}
	if out == nil {
		out = []string{}
	}
	return out
}

func decodeJSON(raw sql.NullString) json.RawMessage {
	if !raw.Valid || strings.TrimSpace(raw.String) == "" {
		return json.RawMessage(`{}`)
	}
	return json.RawMessage(raw.String)
}

func scanUser(sc rowScanner) (auth.User, error) {
	var (
		u          auth.User
		verifiedAt sql.NullTime
		display    sql.NullString
		avatar     sql.NullString
	)
	err := sc.Scan(
		&u.ID, &u.Email, &verifiedAt, &display, &avatar,
		&u.Locale, &u.Status, &u.GoogleSub, &u.CreatedAt,
	)
	if err != nil {
		return auth.User{}, err
	}
	u.EmailVerified = verifiedAt.Valid
	u.DisplayName = display.String
	u.AvatarURL = avatar.String
	return u, nil
}

func scanProfile(sc rowScanner) (Profile, error) {
	var (
		p                                                                    Profile
		fullName, headline, phone, location, portfolioURL, linkedIn, summary sql.NullString
		skillsJSON                                                           sql.NullString
		years                                                                sql.NullInt64
		onboard                                                              sql.NullTime
	)
	err := sc.Scan(
		&p.UserID, &fullName, &headline, &phone, &location,
		&portfolioURL, &linkedIn, &summary, &skillsJSON,
		&years, &onboard, &p.Version, &p.CreatedAt, &p.UpdatedAt,
	)
	if err != nil {
		return Profile{}, err
	}
	p.FullName = strPtr(fullName)
	p.Headline = strPtr(headline)
	p.Phone = strPtr(phone)
	p.Location = strPtr(location)
	p.PortfolioURL = strPtr(portfolioURL)
	p.LinkedInURL = strPtr(linkedIn)
	p.Summary = strPtr(summary)
	p.Skills = decodeStringList(skillsJSON)
	p.YearsExperience = intPtr(years)
	p.OnboardingCompletedAt = timePtr(onboard)
	return p, nil
}

func scanPreferences(sc rowScanner) (Preferences, error) {
	var (
		p                                   Preferences
		functions, families, setups, skills sql.NullString
		location, level                     sql.NullString
		minSalary                           sql.NullInt64
	)
	err := sc.Scan(
		&p.UserID, &functions, &families, &location, &setups,
		&level, &skills, &minSalary, &p.SalaryCurrency,
		&p.DailyPicksCadence, &p.EmailReminders, &p.Version, &p.CreatedAt,
		&p.UpdatedAt,
	)
	if err != nil {
		return Preferences{}, err
	}
	p.PreferredFunctions = decodeStringList(functions)
	p.RoleFamilies = decodeStringList(families)
	p.PreferredLocation = strPtr(location)
	p.WorkSetups = decodeStringList(setups)
	p.PreferredLevel = strPtr(level)
	p.Skills = decodeStringList(skills)
	p.MinSalary = int64Ptr(minSalary)
	return p, nil
}

func scanFact(sc rowScanner) (Fact, error) {
	var (
		f                                                                  Fact
		organization, title, location, startDate, endDate, bullets, skills sql.NullString
		sourceCV, metadata                                                 sql.NullString
		verifiedAt                                                         sql.NullTime
	)
	err := sc.Scan(
		&f.ID, &f.Kind, &organization, &title, &location,
		&startDate, &endDate, &f.IsCurrent, &bullets, &skills,
		&sourceCV, &f.Source, &f.Verified, &verifiedAt, &metadata,
		&f.Version, &f.CreatedAt, &f.UpdatedAt,
	)
	if err != nil {
		return Fact{}, err
	}
	f.Organization = strPtr(organization)
	f.Title = strPtr(title)
	f.Location = strPtr(location)
	f.StartDate = strPtr(startDate)
	f.EndDate = strPtr(endDate)
	f.Bullets = decodeStringList(bullets)
	f.Skills = decodeStringList(skills)
	f.SourceCVID = strPtr(sourceCV)
	f.VerifiedAt = timePtr(verifiedAt)
	f.Metadata = decodeJSON(metadata)
	return f, nil
}

func scanProposal(sc rowScanner) (FactProposal, error) {
	var (
		p                                   FactProposal
		sourceCV, org, title, location      sql.NullString
		startDate, endDate, bullets, skills sql.NullString
		factBankID                          sql.NullString
		reviewedAt                          sql.NullTime
	)
	err := sc.Scan(
		&p.ID, &sourceCV, &p.ParserVersion, &p.Kind,
		&org, &title, &location, &startDate, &endDate, &p.IsCurrent,
		&bullets, &skills, &p.SourceSnippet, &p.Confidence, &p.Status,
		&factBankID, &reviewedAt, &p.CreatedAt, &p.UpdatedAt,
	)
	if err != nil {
		return FactProposal{}, err
	}
	p.SourceCVID = strPtr(sourceCV)
	p.Organization = strPtr(org)
	p.Title = strPtr(title)
	p.Location = strPtr(location)
	p.StartDate = strPtr(startDate)
	p.EndDate = strPtr(endDate)
	p.Bullets = decodeStringList(bullets)
	p.Skills = decodeStringList(skills)
	p.FactBankItemID = strPtr(factBankID)
	p.ReviewedAt = timePtr(reviewedAt)
	return p, nil
}

func decodeNullableJSON(raw sql.NullString) json.RawMessage {
	if !raw.Valid || strings.TrimSpace(raw.String) == "" {
		return nil
	}
	return json.RawMessage(raw.String)
}

func scanBankProfileProposal(sc rowScanner) (BankProfileProposal, error) {
	var (
		p                          BankProfileProposal
		threadID, targetID, factID sql.NullString
		targetVersion              sql.NullInt64
		before, proposed, evidence sql.NullString
		reviewedAt                 sql.NullTime
	)
	err := sc.Scan(
		&p.ID, &threadID, &p.Scope, &p.Operation,
		&targetID, &targetVersion, &p.Kind, &before,
		&proposed, &evidence, &p.Rationale, &p.Status,
		&factID, &reviewedAt, &p.CreatedAt, &p.UpdatedAt,
	)
	if err != nil {
		return BankProfileProposal{}, err
	}
	p.ThreadID = strPtr(threadID)
	p.TargetFactID = strPtr(targetID)
	p.TargetFactVersion = intPtr(targetVersion)
	p.Before = decodeNullableJSON(before)
	p.Proposed = decodeNullableJSON(proposed)
	p.Evidence = decodeNullableJSON(evidence)
	if len(p.Evidence) == 0 {
		p.Evidence = json.RawMessage(`[]`)
	}
	p.FactBankItemID = strPtr(factID)
	p.ReviewedAt = timePtr(reviewedAt)
	return p, nil
}

func scanCV(sc rowScanner) (CV, error) {
	var (
		c                                             CV
		roleTag, mimeType, sha, objectKey, parseError sql.NullString
		sizeBytes                                     sql.NullInt64
		parsedAt, deletedAt                           sql.NullTime
	)
	err := sc.Scan(
		&c.ID, &c.FileName, &roleTag, &mimeType, &sizeBytes, &sha,
		&objectKey, &c.Status, &parseError, &c.IncludeInAIMemory,
		&c.UploadedAt, &parsedAt, &deletedAt, &c.Version,
		&c.CreatedAt, &c.UpdatedAt,
	)
	if err != nil {
		return CV{}, err
	}
	c.RoleTag = strPtr(roleTag)
	c.MimeType = strPtr(mimeType)
	c.SizeBytes = int64Ptr(sizeBytes)
	c.SHA256 = strPtr(sha)
	c.R2ObjectKey = strPtr(objectKey)
	c.ParseError = strPtr(parseError)
	c.ParsedAt = timePtr(parsedAt)
	c.DeletedAt = timePtr(deletedAt)
	return c, nil
}

func scanSavedJob(sc rowScanner) (SavedJob, error) {
	var (
		j    SavedJob
		snap sql.NullString
		note sql.NullString
	)
	err := sc.Scan(&j.JobKey, &snap, &note, &j.Version, &j.SavedAt, &j.UpdatedAt)
	if err != nil {
		return SavedJob{}, err
	}
	j.JobSnapshot = decodeJSON(snap)
	j.Note = strPtr(note)
	return j, nil
}

func scanApplication(sc rowScanner) (Application, error) {
	var (
		a                       Application
		snap                    sql.NullString
		resumeID, coverID, note sql.NullString
		appliedAt, followUpAt   sql.NullTime
	)
	err := sc.Scan(
		&a.ID, &a.JobKey, &snap, &a.Stage, &resumeID, &coverID,
		&note, &appliedAt, &followUpAt, &a.Version,
		&a.CreatedAt, &a.UpdatedAt,
	)
	if err != nil {
		return Application{}, err
	}
	a.JobSnapshot = decodeJSON(snap)
	a.TailoredResumeID = strPtr(resumeID)
	a.CoverLetterID = strPtr(coverID)
	a.Note = strPtr(note)
	a.AppliedAt = timePtr(appliedAt)
	a.NextFollowUpAt = timePtr(followUpAt)
	return a, nil
}

func scanApplicationEvent(sc rowScanner) (ApplicationEvent, error) {
	var (
		e                  ApplicationEvent
		fromStage, toStage sql.NullString
		note, metadata     sql.NullString
	)
	err := sc.Scan(
		&e.ID, &e.ApplicationID, &e.Kind, &fromStage, &toStage,
		&note, &metadata, &e.CreatedAt,
	)
	if err != nil {
		return ApplicationEvent{}, err
	}
	e.FromStage = strPtr(fromStage)
	e.ToStage = strPtr(toStage)
	e.Note = strPtr(note)
	e.Metadata = decodeJSON(metadata)
	return e, nil
}

func scanTailoredResume(sc rowScanner) (TailoredResume, error) {
	var (
		r                        TailoredResume
		jobKey                   sql.NullInt64
		snap, content, factCheck sql.NullString
		plan                     sql.NullString
		customJD, targetTitle    sql.NullString
		approvedAt, planApprove  sql.NullTime
		sharedAt, exportedAt     sql.NullTime
	)
	err := sc.Scan(
		&r.ID, &jobKey, &snap, &customJD, &targetTitle, &content,
		&factCheck, &plan, &r.Status, &approvedAt, &planApprove,
		&r.ShareActive, &sharedAt, &exportedAt, &r.Version,
		&r.CreatedAt, &r.UpdatedAt,
	)
	if err != nil {
		return TailoredResume{}, err
	}
	r.JobKey = int64Ptr(jobKey)
	r.JobSnapshot = decodeJSON(snap)
	r.CustomJD = strPtr(customJD)
	r.TargetTitle = strPtr(targetTitle)
	r.Content = decodeJSON(content)
	r.FactCheck = decodeJSON(factCheck)
	r.Plan = decodeJSON(plan)
	r.ApprovedAt = timePtr(approvedAt)
	r.PlanApprovedAt = timePtr(planApprove)
	r.SharedAt = timePtr(sharedAt)
	r.ExportedAt = timePtr(exportedAt)
	return r, nil
}

func scanCoverLetter(sc rowScanner) (CoverLetter, error) {
	var (
		c                                       CoverLetter
		jobKey                                  sql.NullInt64
		snapshot, customJD, resumeID, title     sql.NullString
		content, tone, notes, claims, factCheck sql.NullString
		model, instructions, status             sql.NullString
		approvedAt, generatedAt                 sql.NullTime
	)
	err := sc.Scan(
		&c.ID, &jobKey, &snapshot, &customJD, &resumeID, &title,
		&content, &tone, &notes, &claims, &factCheck, &model,
		&instructions, &status, &approvedAt, &generatedAt,
		&c.Version, &c.CreatedAt, &c.UpdatedAt,
	)
	if err != nil {
		return CoverLetter{}, err
	}
	c.JobKey = int64Ptr(jobKey)
	c.JobSnapshot = decodeJSON(snapshot)
	c.CustomJD = strPtr(customJD)
	c.TailoredResumeID = strPtr(resumeID)
	c.Title = strPtr(title)
	c.Content = content.String
	c.Tone = tone.String
	if c.Tone == "" {
		c.Tone = "professional"
	}
	c.UserNotes = strPtr(notes)
	c.Claims = decodeJSON(claims)
	c.FactCheck = decodeJSON(factCheck)
	c.Model = strPtr(model)
	c.Instructions = strPtr(instructions)
	c.Status = status.String
	c.ApprovedAt = timePtr(approvedAt)
	c.GeneratedAt = timePtr(generatedAt)
	return c, nil
}

func scanCoverLetterVersion(sc rowScanner) (CoverLetterVersion, error) {
	var (
		v                        CoverLetterVersion
		title, claims, factCheck sql.NullString
		instructions, model      sql.NullString
	)
	err := sc.Scan(
		&v.ID, &v.CoverLetterID, &v.Version, &title, &v.Content,
		&v.Tone, &claims, &factCheck, &instructions, &model,
		&v.CreatedAt,
	)
	if err != nil {
		return CoverLetterVersion{}, err
	}
	v.Title = strPtr(title)
	v.Claims = decodeJSON(claims)
	v.FactCheck = decodeJSON(factCheck)
	v.Instructions = strPtr(instructions)
	v.Model = strPtr(model)
	return v, nil
}

func scanCloseReport(sc rowScanner) (CloseReport, error) {
	var (
		r          CloseReport
		reason     sql.NullString
		reviewedAt sql.NullTime
	)
	err := sc.Scan(&r.ID, &r.JobKey, &reason, &r.Status, &reviewedAt, &r.CreatedAt, &r.UpdatedAt)
	if err != nil {
		return CloseReport{}, err
	}
	r.Reason = strPtr(reason)
	r.ReviewedAt = timePtr(reviewedAt)
	return r, nil
}

func (s *Store) ensureProfile(ctx context.Context, q queryer, userID string) error {
	_, err := q.ExecContext(ctx,
		`INSERT INTO app.user_profile (user_id) VALUES ($1::uuid)
		 ON CONFLICT (user_id) DO NOTHING`, userID)
	return err
}

func (s *Store) ensurePreferences(ctx context.Context, q queryer, userID string) error {
	_, err := q.ExecContext(ctx,
		`INSERT INTO app.job_preference (user_id) VALUES ($1::uuid)
		 ON CONFLICT (user_id) DO NOTHING`, userID)
	return err
}

func profileByUser(ctx context.Context, q queryer, userID string) (Profile, error) {
	p, err := scanProfile(q.QueryRowContext(ctx,
		`SELECT `+profileColumns+` FROM app.user_profile WHERE user_id = $1::uuid`, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Profile{}, ErrNotFound
	}
	return p, err
}

// GetMe returns the current profile, creating the default row on first read.
func (s *Store) GetMe(ctx context.Context, userID string) (Profile, error) {
	if err := s.ensureProfile(ctx, s.db, userID); err != nil {
		return Profile{}, err
	}
	return profileByUser(ctx, s.db, userID)
}

// UpdateMe applies a versioned profile patch and optional account display fields.
func (s *Store) UpdateMe(ctx context.Context, userID string, u profileUpdate) (auth.User, Profile, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return auth.User{}, Profile{}, err
	}
	defer func() { _ = tx.Rollback() }()

	if err := s.ensureProfile(ctx, tx, userID); err != nil {
		return auth.User{}, Profile{}, err
	}
	var current int
	if err := tx.QueryRowContext(ctx,
		`SELECT version FROM app.user_profile WHERE user_id = $1::uuid FOR UPDATE`, userID,
	).Scan(&current); err != nil {
		return auth.User{}, Profile{}, err
	}
	if u.ExpectedVersion != nil && current != *u.ExpectedVersion {
		return auth.User{}, Profile{}, ErrVersionConflict
	}

	args := []any{userID}
	var sets []string
	addValue := func(column string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf("%s = $%d", column, len(args)))
	}
	addExpr := func(expr string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf(expr, len(args)))
	}
	nullableStringField := func(column string, field Optional[string]) {
		if !field.Set {
			return
		}
		if field.Value == nil {
			addValue(column, nil)
		} else {
			addValue(column, *field.Value)
		}
	}
	nullableStringField("full_name", u.FullName)
	nullableStringField("headline", u.Headline)
	nullableStringField("phone", u.Phone)
	nullableStringField("location", u.Location)
	nullableStringField("portfolio_url", u.PortfolioURL)
	nullableStringField("linkedin_url", u.LinkedInURL)
	nullableStringField("summary", u.Summary)
	if u.Skills.Set {
		values := []string{}
		if u.Skills.Value != nil {
			values = *u.Skills.Value
		}
		addExpr("skills = ARRAY(SELECT jsonb_array_elements_text($%d::jsonb))", jsonList(values))
	}
	if u.YearsExperience.Set {
		if u.YearsExperience.Value == nil {
			addValue("years_experience", nil)
		} else {
			addValue("years_experience", *u.YearsExperience.Value)
		}
	}

	userArgs := []any{userID}
	userSets := []string{}
	addUserValue := func(column string, value any) {
		userArgs = append(userArgs, value)
		userSets = append(userSets, fmt.Sprintf("%s = $%d", column, len(userArgs)))
	}
	if u.DisplayName.Set {
		if u.DisplayName.Value == nil {
			addUserValue("display_name", nil)
		} else {
			addUserValue("display_name", *u.DisplayName.Value)
		}
	}
	if u.AvatarURL.Set {
		if u.AvatarURL.Value == nil {
			addUserValue("avatar_url", nil)
		} else {
			addUserValue("avatar_url", *u.AvatarURL.Value)
		}
	}
	if u.Locale.Set && u.Locale.Value != nil {
		addUserValue("locale", *u.Locale.Value)
	}
	if len(userSets) > 0 {
		if _, err := tx.ExecContext(ctx,
			`UPDATE app.users SET `+strings.Join(userSets, ", ")+` WHERE id = $1::uuid`, userArgs...); err != nil {
			return auth.User{}, Profile{}, err
		}
	}

	sets = append(sets, "version = version + 1")
	profile, err := scanProfile(tx.QueryRowContext(ctx,
		`UPDATE app.user_profile SET `+strings.Join(sets, ", ")+`
		 WHERE user_id = $1::uuid RETURNING `+profileColumns, args...))
	if err != nil {
		return auth.User{}, Profile{}, err
	}
	user, err := scanUser(tx.QueryRowContext(ctx,
		`SELECT `+userColumns+` FROM app.users WHERE id = $1::uuid`, userID))
	if err != nil {
		return auth.User{}, Profile{}, err
	}
	if err := tx.Commit(); err != nil {
		return auth.User{}, Profile{}, err
	}
	return user, profile, nil
}

// GetPreferences returns the current preferences, creating defaults on first read.
func (s *Store) GetPreferences(ctx context.Context, userID string) (Preferences, error) {
	if err := s.ensurePreferences(ctx, s.db, userID); err != nil {
		return Preferences{}, err
	}
	p, err := scanPreferences(s.db.QueryRowContext(ctx,
		`SELECT `+preferencesColumns+` FROM app.job_preference WHERE user_id = $1::uuid`, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Preferences{}, ErrNotFound
	}
	return p, err
}

// UpdatePreferences applies a versioned preferences patch.
func (s *Store) UpdatePreferences(ctx context.Context, userID string, u preferencesUpdate) (Preferences, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Preferences{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := s.ensurePreferences(ctx, tx, userID); err != nil {
		return Preferences{}, err
	}
	var current int
	if err := tx.QueryRowContext(ctx,
		`SELECT version FROM app.job_preference WHERE user_id = $1::uuid FOR UPDATE`, userID,
	).Scan(&current); err != nil {
		return Preferences{}, err
	}
	if u.ExpectedVersion != nil && current != *u.ExpectedVersion {
		return Preferences{}, ErrVersionConflict
	}
	args := []any{userID}
	var sets []string
	addValue := func(column string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf("%s = $%d", column, len(args)))
	}
	addExpr := func(expr string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf(expr, len(args)))
	}
	arrayField := func(column string, field Optional[[]string]) {
		if !field.Set {
			return
		}
		values := []string{}
		if field.Value != nil {
			values = *field.Value
		}
		addExpr(column+" = ARRAY(SELECT jsonb_array_elements_text($%d::jsonb))", jsonList(values))
	}
	arrayField("preferred_functions", u.PreferredFunctions)
	arrayField("role_families", u.RoleFamilies)
	arrayField("work_setups", u.WorkSetups)
	arrayField("skills", u.Skills)
	if u.PreferredLocation.Set {
		if u.PreferredLocation.Value == nil {
			addValue("preferred_location", nil)
		} else {
			addValue("preferred_location", *u.PreferredLocation.Value)
		}
	}
	if u.PreferredLevel.Set {
		if u.PreferredLevel.Value == nil {
			addValue("preferred_level", nil)
		} else {
			addValue("preferred_level", *u.PreferredLevel.Value)
		}
	}
	if u.MinSalary.Set {
		if u.MinSalary.Value == nil {
			addValue("min_salary", nil)
		} else {
			addValue("min_salary", *u.MinSalary.Value)
		}
	}
	if u.SalaryCurrency.Set && u.SalaryCurrency.Value != nil {
		addValue("salary_currency", *u.SalaryCurrency.Value)
	}
	if u.DailyPicksCadence.Set && u.DailyPicksCadence.Value != nil {
		addValue("daily_picks_cadence", *u.DailyPicksCadence.Value)
	}
	if u.EmailReminders.Set && u.EmailReminders.Value != nil {
		addValue("email_reminders", *u.EmailReminders.Value)
	}
	sets = append(sets, "version = version + 1")
	prefs, err := scanPreferences(tx.QueryRowContext(ctx,
		`UPDATE app.job_preference SET `+strings.Join(sets, ", ")+`
		 WHERE user_id = $1::uuid RETURNING `+preferencesColumns, args...))
	if err != nil {
		return Preferences{}, err
	}
	cadenceEnabled := u.DailyPicksCadence.Set && u.DailyPicksCadence.Value != nil &&
		*u.DailyPicksCadence.Value != "off"
	if cadenceEnabled {
		if _, err := tx.ExecContext(ctx, `
			DELETE FROM app.email_suppression
			WHERE user_id = $1::uuid AND reason = 'unsubscribe'`, userID); err != nil {
			return Preferences{}, err
		}
	}
	remindersEnabled := u.EmailReminders.Set && u.EmailReminders.Value != nil && *u.EmailReminders.Value
	if u.EmailReminders.Set && !remindersEnabled {
		if err := s.cancelUserRemindersTx(ctx, tx, userID, "reminders_disabled"); err != nil {
			return Preferences{}, err
		}
	} else if remindersEnabled || (cadenceEnabled && prefs.EmailReminders) {
		if err := s.syncUserRemindersTx(ctx, tx, userID); err != nil {
			return Preferences{}, err
		}
	}
	if err := tx.Commit(); err != nil {
		return Preferences{}, err
	}
	return prefs, nil
}

func (s *Store) cvOwned(ctx context.Context, q queryer, userID, cvID string) error {
	var one int
	err := q.QueryRowContext(ctx,
		`SELECT 1 FROM app.cv_document
		 WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL`,
		cvID, userID).Scan(&one)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrReferenceNotFound
	}
	return err
}

// CreateFact inserts an unverified resume fact.
func (s *Store) CreateFact(ctx context.Context, userID string, in factCreate) (Fact, error) {
	if in.SourceCVID != nil {
		if err := s.cvOwned(ctx, s.db, userID, *in.SourceCVID); err != nil {
			return Fact{}, err
		}
	}
	f, err := scanFact(s.db.QueryRowContext(ctx, `
		INSERT INTO app.fact_bank_item (
			user_id, kind, organization, title, location, start_date, end_date,
			is_current, bullets, skills, source_cv_id, source, metadata
		) VALUES (
			$1::uuid, $2, $3, $4, $5, $6::date, $7::date,
			$8, $9::jsonb,
			ARRAY(SELECT jsonb_array_elements_text($10::jsonb)),
			$11::uuid, $12, $13::jsonb
		) RETURNING `+factColumns,
		userID, in.Kind, nullableString(in.Organization), nullableString(in.Title),
		nullableString(in.Location), nullableString(in.StartDate), nullableString(in.EndDate),
		in.IsCurrent, jsonList(in.Bullets), jsonList(in.Skills),
		nullableString(in.SourceCVID), in.Source, string(in.Metadata)))
	return f, err
}

// ListFacts lists active (non-deleted) facts for a user.
func (s *Store) ListFacts(ctx context.Context, userID string, limit, offset int, kind *string, verified *bool) ([]Fact, int, error) {
	where := []string{"user_id = $1::uuid", "deleted_at IS NULL"}
	args := []any{userID}
	if kind != nil {
		args = append(args, *kind)
		where = append(where, fmt.Sprintf("kind = $%d", len(args)))
	}
	if verified != nil {
		args = append(args, *verified)
		where = append(where, fmt.Sprintf("verified = $%d", len(args)))
	}
	whereSQL := strings.Join(where, " AND ")
	var total int
	if err := s.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.fact_bank_item WHERE `+whereSQL, args...).Scan(&total); err != nil {
		return nil, 0, err
	}
	queryArgs := append(append([]any{}, args...), limit, offset)
	rows, err := s.db.QueryContext(ctx, fmt.Sprintf(`
		SELECT %s FROM app.fact_bank_item
		WHERE %s
		ORDER BY updated_at DESC, id DESC
		LIMIT $%d OFFSET $%d`, factColumns, whereSQL, len(args)+1, len(args)+2), queryArgs...)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	facts := make([]Fact, 0)
	for rows.Next() {
		f, err := scanFact(rows)
		if err != nil {
			return nil, 0, err
		}
		facts = append(facts, f)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return facts, total, nil
}

// GetFact returns one active fact owned by userID.
func (s *Store) GetFact(ctx context.Context, userID, id string) (Fact, error) {
	f, err := scanFact(s.db.QueryRowContext(ctx,
		`SELECT `+factColumns+` FROM app.fact_bank_item
		 WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Fact{}, ErrNotFound
	}
	return f, err
}

func (s *Store) classifyFactMiss(ctx context.Context, q queryer, userID, id string) error {
	var version int
	err := q.QueryRowContext(ctx,
		`SELECT version FROM app.fact_bank_item
		 WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL`, id, userID).Scan(&version)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	return ErrVersionConflict
}

// UpdateFact applies a versioned fact patch.
func (s *Store) UpdateFact(ctx context.Context, userID, id string, u factUpdate) (Fact, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Fact{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if u.SourceCVID.Set && u.SourceCVID.Value != nil {
		if err := s.cvOwned(ctx, tx, userID, *u.SourceCVID.Value); err != nil {
			return Fact{}, err
		}
	}
	args := []any{id, userID, u.ExpectedVersion}
	var sets []string
	addValue := func(column string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf("%s = $%d", column, len(args)))
	}
	addExpr := func(expr string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf(expr, len(args)))
	}
	nullable := func(column string, field Optional[string]) {
		if !field.Set {
			return
		}
		if field.Value == nil {
			addValue(column, nil)
		} else {
			addValue(column, *field.Value)
		}
	}
	if u.Kind.Set && u.Kind.Value != nil {
		addValue("kind", *u.Kind.Value)
	}
	nullable("organization", u.Organization)
	nullable("title", u.Title)
	nullable("location", u.Location)
	if u.StartDate.Set {
		if u.StartDate.Value == nil {
			addValue("start_date", nil)
		} else {
			addExpr("start_date = $%d::date", *u.StartDate.Value)
		}
	}
	if u.EndDate.Set {
		if u.EndDate.Value == nil {
			addValue("end_date", nil)
		} else {
			addExpr("end_date = $%d::date", *u.EndDate.Value)
		}
	}
	if u.IsCurrent.Set && u.IsCurrent.Value != nil {
		addValue("is_current", *u.IsCurrent.Value)
	}
	if u.Bullets.Set {
		values := []string{}
		if u.Bullets.Value != nil {
			values = *u.Bullets.Value
		}
		addExpr("bullets = $%d::jsonb", jsonList(values))
	}
	if u.Skills.Set {
		values := []string{}
		if u.Skills.Value != nil {
			values = *u.Skills.Value
		}
		addExpr("skills = ARRAY(SELECT jsonb_array_elements_text($%d::jsonb))", jsonList(values))
	}
	if u.SourceCVID.Set {
		if u.SourceCVID.Value == nil {
			addValue("source_cv_id", nil)
		} else {
			args = append(args, *u.SourceCVID.Value)
			sets = append(sets, fmt.Sprintf("source_cv_id = $%d::uuid", len(args)))
		}
	}
	if u.Metadata.Set && u.Metadata.Value != nil {
		addExpr("metadata = $%d::jsonb", string(*u.Metadata.Value))
	}
	sets = append(sets, "version = version + 1")
	f, err := scanFact(tx.QueryRowContext(ctx, fmt.Sprintf(`
		UPDATE app.fact_bank_item SET %s
		WHERE id = $1::uuid AND user_id = $2::uuid
		  AND deleted_at IS NULL AND version = $3
		RETURNING %s`, strings.Join(sets, ", "), factColumns), args...))
	if errors.Is(err, sql.ErrNoRows) {
		return Fact{}, s.classifyFactMiss(ctx, tx, userID, id)
	}
	if err != nil {
		return Fact{}, err
	}
	if err := tx.Commit(); err != nil {
		return Fact{}, err
	}
	return f, nil
}

// ApproveFact marks a fact verified, optionally requiring an expected version.
func (s *Store) ApproveFact(ctx context.Context, userID, id string, expectedVersion *int) (Fact, error) {
	var versionArg any
	if expectedVersion != nil {
		versionArg = *expectedVersion
	}
	f, err := scanFact(s.db.QueryRowContext(ctx, `
		UPDATE app.fact_bank_item
		SET verified = true,
		    verified_at = COALESCE(verified_at, now()),
		    version = version + 1
		WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL
		  AND NOT verified AND ($3::int IS NULL OR version = $3::int)
		RETURNING `+factColumns, id, userID, versionArg))
	if err == nil {
		return f, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return Fact{}, err
	}
	current, err := s.GetFact(ctx, userID, id)
	if err != nil {
		return Fact{}, err
	}
	if expectedVersion != nil && current.Version != *expectedVersion {
		return Fact{}, ErrVersionConflict
	}
	if current.Verified {
		return current, nil
	}
	return Fact{}, ErrVersionConflict
}

// DeleteFact soft-deletes a fact.
func (s *Store) DeleteFact(ctx context.Context, userID, id string, expectedVersion *int) error {
	var versionArg any
	if expectedVersion != nil {
		versionArg = *expectedVersion
	}
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.fact_bank_item
		SET deleted_at = now(), version = version + 1
		WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL
		  AND ($3::int IS NULL OR version = $3::int)`, id, userID, versionArg)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n > 0 {
		return nil
	}
	return s.classifyFactMiss(ctx, s.db, userID, id)
}

// ListProposals lists fact proposals for a user filtered by status.
func (s *Store) ListProposals(ctx context.Context, userID, status string, limit, offset int) ([]FactProposal, int, error) {
	var total int
	if err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.fact_proposal
		WHERE user_id = $1::uuid AND status = $2`, userID, status).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+proposalColumns+` FROM app.fact_proposal
		WHERE user_id = $1::uuid AND status = $2
		ORDER BY created_at DESC, id DESC
		LIMIT $3 OFFSET $4`, userID, status, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	proposals := make([]FactProposal, 0)
	for rows.Next() {
		p, err := scanProposal(rows)
		if err != nil {
			return nil, 0, err
		}
		proposals = append(proposals, p)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return proposals, total, nil
}

// ApproveProposal atomically creates a verified fact and marks the proposal
// approved. Reviewer edits are applied before validation; placeholders and
// empty facts are rejected. Re-approving an approved proposal is idempotent.
func (s *Store) ApproveProposal(ctx context.Context, userID, proposalID string, in proposalApproveInput) (FactProposalReviewResult, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	defer func() { _ = tx.Rollback() }()
	proposal, err := scanProposal(tx.QueryRowContext(ctx, `
		SELECT `+proposalColumns+` FROM app.fact_proposal
		WHERE id = $1::uuid AND user_id = $2::uuid
		FOR UPDATE`, proposalID, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return FactProposalReviewResult{}, ErrNotFound
	}
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	switch proposal.Status {
	case "approved":
		var fact Fact
		if proposal.FactBankItemID != nil {
			fact, err = scanFact(tx.QueryRowContext(ctx, `
				SELECT `+factColumns+` FROM app.fact_bank_item
				WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL`,
				*proposal.FactBankItemID, userID))
			if errors.Is(err, sql.ErrNoRows) {
				return FactProposalReviewResult{Proposal: proposal}, nil
			}
			if err != nil {
				return FactProposalReviewResult{}, err
			}
		}
		if err := tx.Commit(); err != nil {
			return FactProposalReviewResult{}, err
		}
		return FactProposalReviewResult{Proposal: proposal, Fact: &fact}, nil
	case "rejected":
		return FactProposalReviewResult{}, ErrProposalReviewed
	}
	factInputValue, err := mergeProposalInput(proposal, in)
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	meta, err := json.Marshal(map[string]any{
		"proposal_id":    proposal.ID,
		"parser_version": proposal.ParserVersion,
		"confidence":     proposal.Confidence,
		"source_snippet": proposal.SourceSnippet,
	})
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	fact, err := scanFact(tx.QueryRowContext(ctx, `
		INSERT INTO app.fact_bank_item (
			user_id, kind, organization, title, location, start_date, end_date,
			is_current, bullets, skills, source_cv_id, source, verified,
			verified_at, metadata
		) VALUES (
			$1::uuid, $2, $3, $4, $5, $6::date, $7::date,
			$8, $9::jsonb,
			ARRAY(SELECT jsonb_array_elements_text($10::jsonb)),
			$11::uuid, $12, true, now(), $13::jsonb
		) RETURNING `+factColumns,
		userID, factInputValue.Kind, nullableString(factInputValue.Organization),
		nullableString(factInputValue.Title), nullableString(factInputValue.Location),
		nullableString(factInputValue.StartDate), nullableString(factInputValue.EndDate),
		factInputValue.IsCurrent, jsonList(factInputValue.Bullets),
		jsonList(factInputValue.Skills), nullableString(factInputValue.SourceCVID),
		factInputValue.Source, string(meta)))
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	proposal, err = scanProposal(tx.QueryRowContext(ctx, `
		UPDATE app.fact_proposal
		SET status = 'approved', fact_bank_item_id = $3::uuid, reviewed_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'pending'
		RETURNING `+proposalColumns, proposalID, userID, fact.ID))
	if err != nil {
		return FactProposalReviewResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return FactProposalReviewResult{}, err
	}
	return FactProposalReviewResult{Proposal: proposal, Fact: &fact}, nil
}

// RejectProposal marks a pending proposal rejected (discard). Repeating a
// rejection is idempotent; already-approved proposals return ErrProposalReviewed.
func (s *Store) RejectProposal(ctx context.Context, userID, proposalID string) (FactProposal, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return FactProposal{}, err
	}
	defer func() { _ = tx.Rollback() }()
	proposal, err := scanProposal(tx.QueryRowContext(ctx, `
		SELECT `+proposalColumns+` FROM app.fact_proposal
		WHERE id = $1::uuid AND user_id = $2::uuid
		FOR UPDATE`, proposalID, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return FactProposal{}, ErrNotFound
	}
	if err != nil {
		return FactProposal{}, err
	}
	switch proposal.Status {
	case "rejected":
		if err := tx.Commit(); err != nil {
			return FactProposal{}, err
		}
		return proposal, nil
	case "approved":
		return FactProposal{}, ErrProposalReviewed
	}
	proposal, err = scanProposal(tx.QueryRowContext(ctx, `
		UPDATE app.fact_proposal
		SET status = 'rejected', reviewed_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'pending'
		RETURNING `+proposalColumns, proposalID, userID))
	if err != nil {
		return FactProposal{}, err
	}
	if err := tx.Commit(); err != nil {
		return FactProposal{}, err
	}
	return proposal, nil
}

// ListBankProfileProposals lists AI-generated fact proposals by status and
// optional scope ("profile" or a CV UUID).
func (s *Store) ListBankProfileProposals(
	ctx context.Context,
	userID, status string,
	scope *string,
	limit, offset int,
) ([]BankProfileProposal, int, error) {
	where := []string{"user_id = $1::uuid", "status = $2"}
	args := []any{userID, status}
	if scope != nil {
		args = append(args, *scope)
		where = append(where, fmt.Sprintf("scope_key = $%d", len(args)))
	}
	whereSQL := strings.Join(where, " AND ")
	var total int
	if err := s.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.bank_profile_proposal WHERE `+whereSQL, args...).Scan(&total); err != nil {
		return nil, 0, err
	}
	queryArgs := append(append([]any{}, args...), limit, offset)
	rows, err := s.db.QueryContext(ctx, fmt.Sprintf(`
		SELECT %s FROM app.bank_profile_proposal
		WHERE %s
		ORDER BY created_at DESC, id DESC
		LIMIT $%d OFFSET $%d`, bankProfileProposalColumns, whereSQL, len(args)+1, len(args)+2),
		queryArgs...)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	proposals := make([]BankProfileProposal, 0)
	for rows.Next() {
		p, err := scanBankProfileProposal(rows)
		if err != nil {
			return nil, 0, err
		}
		proposals = append(proposals, p)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return proposals, total, nil
}

// ApproveBankProfileProposal atomically applies a pending AI proposal after
// reviewer edits. New facts insert verified rows with source=ai; edits require
// the target fact to still be at the proposal's base version and bump version.
// Re-approving an approved proposal is idempotent.
func (s *Store) ApproveBankProfileProposal(
	ctx context.Context,
	userID, proposalID string,
	in bankProfileProposalApproveInput,
) (BankProfileProposalReviewResult, error) {
	versionArg, err := validateBankProfileApproveVersion(in)
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}
	defer func() { _ = tx.Rollback() }()

	proposal, err := scanBankProfileProposal(tx.QueryRowContext(ctx, `
		SELECT `+bankProfileProposalColumns+` FROM app.bank_profile_proposal
		WHERE id = $1::uuid AND user_id = $2::uuid
		FOR UPDATE`, proposalID, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return BankProfileProposalReviewResult{}, ErrNotFound
	}
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}
	switch proposal.Status {
	case "approved":
		var fact *Fact
		if proposal.FactBankItemID != nil {
			row, err := scanFact(tx.QueryRowContext(ctx, `
				SELECT `+factColumns+` FROM app.fact_bank_item
				WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL`,
				*proposal.FactBankItemID, userID))
			if err != nil && !errors.Is(err, sql.ErrNoRows) {
				return BankProfileProposalReviewResult{}, err
			}
			if err == nil {
				fact = &row
			}
		}
		if err := tx.Commit(); err != nil {
			return BankProfileProposalReviewResult{}, err
		}
		return BankProfileProposalReviewResult{Proposal: proposal, Fact: fact}, nil
	case "rejected":
		return BankProfileProposalReviewResult{}, ErrProposalReviewed
	}

	var sourceCV *string
	if proposal.Operation == "new" && proposal.Scope != "profile" {
		scope := strings.ToLower(proposal.Scope)
		if !validUUID(scope) {
			return BankProfileProposalReviewResult{}, validationErr("proposal scope is invalid")
		}
		if err := s.cvOwned(ctx, tx, userID, scope); err != nil {
			return BankProfileProposalReviewResult{}, err
		}
		sourceCV = &scope
	}
	create, err := mergeBankProfileProposalInput(proposal.Proposed, in, sourceCV)
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}

	meta := map[string]any{
		"bank_profile_proposal_id": proposal.ID,
		"proposal_operation":       proposal.Operation,
		"scope":                    proposal.Scope,
		"rationale":                proposal.Rationale,
	}
	if len(proposal.Evidence) > 0 && len(proposal.Evidence) <= 12<<10 {
		meta["evidence"] = json.RawMessage(proposal.Evidence)
	}
	metadataJSON, err := json.Marshal(meta)
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}

	var fact Fact
	if proposal.Operation == "edit" {
		if proposal.TargetFactID == nil || proposal.TargetFactVersion == nil {
			return BankProfileProposalReviewResult{}, validationErr("proposal is invalid")
		}
		current, err := scanFact(tx.QueryRowContext(ctx, `
			SELECT `+factColumns+` FROM app.fact_bank_item
			WHERE id = $1::uuid AND user_id = $2::uuid AND deleted_at IS NULL
			FOR UPDATE`, *proposal.TargetFactID, userID))
		if errors.Is(err, sql.ErrNoRows) {
			return BankProfileProposalReviewResult{}, ErrNotFound
		}
		if err != nil {
			return BankProfileProposalReviewResult{}, err
		}
		if !current.Verified || current.Version != *proposal.TargetFactVersion {
			return BankProfileProposalReviewResult{}, ErrVersionConflict
		}
		if versionArg != nil && *versionArg != current.Version {
			return BankProfileProposalReviewResult{}, ErrVersionConflict
		}
		fact, err = scanFact(tx.QueryRowContext(ctx, `
			UPDATE app.fact_bank_item
			SET kind = $1, organization = $2, title = $3, location = $4,
			    start_date = $5::date, end_date = $6::date, is_current = $7,
			    bullets = $8::jsonb,
			    skills = ARRAY(SELECT jsonb_array_elements_text($9::jsonb)),
			    verified = true,
			    verified_at = COALESCE(verified_at, now()),
			    metadata = metadata || $10::jsonb,
			    version = version + 1
			WHERE id = $11::uuid AND user_id = $12::uuid
			  AND deleted_at IS NULL AND version = $13
			RETURNING `+factColumns,
			create.Kind, nullableString(create.Organization),
			nullableString(create.Title), nullableString(create.Location),
			nullableString(create.StartDate), nullableString(create.EndDate),
			create.IsCurrent, jsonList(create.Bullets), jsonList(create.Skills),
			string(metadataJSON), current.ID, userID, current.Version))
		if errors.Is(err, sql.ErrNoRows) {
			return BankProfileProposalReviewResult{}, ErrVersionConflict
		}
		if err != nil {
			return BankProfileProposalReviewResult{}, err
		}
	} else if proposal.Operation == "new" {
		fact, err = scanFact(tx.QueryRowContext(ctx, `
			INSERT INTO app.fact_bank_item (
				user_id, kind, organization, title, location, start_date, end_date,
				is_current, bullets, skills, source_cv_id, source, verified,
				verified_at, metadata
			) VALUES (
				$1::uuid, $2, $3, $4, $5, $6::date, $7::date,
				$8, $9::jsonb,
				ARRAY(SELECT jsonb_array_elements_text($10::jsonb)),
				$11::uuid, $12, true, now(), $13::jsonb
			) RETURNING `+factColumns,
			userID, create.Kind, nullableString(create.Organization),
			nullableString(create.Title), nullableString(create.Location),
			nullableString(create.StartDate), nullableString(create.EndDate),
			create.IsCurrent, jsonList(create.Bullets), jsonList(create.Skills),
			nullableString(sourceCV), create.Source, string(metadataJSON)))
		if err != nil {
			return BankProfileProposalReviewResult{}, err
		}
	} else {
		return BankProfileProposalReviewResult{}, validationErr("proposal operation is invalid")
	}

	updatedProposal, err := scanBankProfileProposal(tx.QueryRowContext(ctx, `
		UPDATE app.bank_profile_proposal
		SET status = 'approved', fact_bank_item_id = $3::uuid, reviewed_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'pending'
		RETURNING `+bankProfileProposalColumns, proposalID, userID, fact.ID))
	if errors.Is(err, sql.ErrNoRows) {
		return BankProfileProposalReviewResult{}, ErrProposalReviewed
	}
	if err != nil {
		return BankProfileProposalReviewResult{}, err
	}
	if err := tx.Commit(); err != nil {
		return BankProfileProposalReviewResult{}, err
	}
	return BankProfileProposalReviewResult{Proposal: updatedProposal, Fact: &fact}, nil
}

// RejectBankProfileProposal discards a pending AI proposal; repeated
// rejections are idempotent and approved proposals cannot be rejected.
func (s *Store) RejectBankProfileProposal(
	ctx context.Context,
	userID, proposalID string,
) (BankProfileProposal, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return BankProfileProposal{}, err
	}
	defer func() { _ = tx.Rollback() }()
	proposal, err := scanBankProfileProposal(tx.QueryRowContext(ctx, `
		SELECT `+bankProfileProposalColumns+` FROM app.bank_profile_proposal
		WHERE id = $1::uuid AND user_id = $2::uuid
		FOR UPDATE`, proposalID, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return BankProfileProposal{}, ErrNotFound
	}
	if err != nil {
		return BankProfileProposal{}, err
	}
	switch proposal.Status {
	case "rejected":
		if err := tx.Commit(); err != nil {
			return BankProfileProposal{}, err
		}
		return proposal, nil
	case "approved":
		return BankProfileProposal{}, ErrProposalReviewed
	}
	proposal, err = scanBankProfileProposal(tx.QueryRowContext(ctx, `
		UPDATE app.bank_profile_proposal
		SET status = 'rejected', reviewed_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'pending'
		RETURNING `+bankProfileProposalColumns, proposalID, userID))
	if err != nil {
		return BankProfileProposal{}, err
	}
	if err := tx.Commit(); err != nil {
		return BankProfileProposal{}, err
	}
	return proposal, nil
}

// CompleteOnboarding stamps onboarding_completed_at once and returns profile.
func (s *Store) CompleteOnboarding(ctx context.Context, userID string) (Profile, error) {
	if err := s.ensureProfile(ctx, s.db, userID); err != nil {
		return Profile{}, err
	}
	profile, err := scanProfile(s.db.QueryRowContext(ctx, `
		UPDATE app.user_profile
		SET onboarding_completed_at = COALESCE(onboarding_completed_at, now()),
		    version = version + CASE WHEN onboarding_completed_at IS NULL THEN 1 ELSE 0 END
		WHERE user_id = $1::uuid
		RETURNING `+profileColumns, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Profile{}, ErrNotFound
	}
	return profile, err
}

// CreateCVWithJob stores CV metadata and enqueues one cv_parse job in one
// transaction; raw bytes stay in object storage only.
func (s *Store) CreateCVWithJob(ctx context.Context, userID string, in cvCreate, parserVersion string) (CV, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return CV{}, err
	}
	defer func() { _ = tx.Rollback() }()
	cv, err := scanCV(tx.QueryRowContext(ctx, `
		INSERT INTO app.cv_document (
			user_id, file_name, role_tag, mime_type, size_bytes, sha256,
			r2_object_key, include_in_ai_memory
		) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8)
		RETURNING `+cvColumns,
		userID, in.FileName, nullableString(in.RoleTag), in.MimeType, in.SizeBytes,
		nullableString(in.SHA256), in.R2ObjectKey, in.IncludeInAIMemory))
	if err != nil {
		return CV{}, err
	}
	payload, err := json.Marshal(map[string]any{
		"cv_document_id": cv.ID,
		"user_id":        userID,
		"r2_object_key":  in.R2ObjectKey,
		"sha256":         nullableString(in.SHA256),
		"parser_version": parserVersion,
	})
	if err != nil {
		return CV{}, err
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.queue_job (user_id, kind, dedupe_key, payload, status, priority, max_attempts)
		VALUES ($1::uuid, 'cv_parse', $2, $3::jsonb, 'queued', 0, 3)`,
		userID, "cv_parse:"+cv.ID, string(payload)); err != nil {
		return CV{}, err
	}
	if err := tx.Commit(); err != nil {
		return CV{}, err
	}
	return cv, nil
}

// CountActiveCVs returns the user's active CV quota usage.
func (s *Store) CountActiveCVs(ctx context.Context, userID string) (int, error) {
	var count int
	err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.cv_document
		WHERE user_id = $1::uuid AND deleted_at IS NULL AND status <> 'deleted'`, userID).Scan(&count)
	return count, err
}

// CreateCV registers CV metadata (R2 object key only, no bytes).
func (s *Store) CreateCV(ctx context.Context, userID string, in cvCreate) (CV, error) {
	c, err := scanCV(s.db.QueryRowContext(ctx, `
		INSERT INTO app.cv_document (
			user_id, file_name, role_tag, mime_type, size_bytes, sha256,
			r2_object_key, include_in_ai_memory
		) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8)
		RETURNING `+cvColumns,
		userID, in.FileName, nullableString(in.RoleTag), in.MimeType, in.SizeBytes,
		nullableString(in.SHA256), in.R2ObjectKey, in.IncludeInAIMemory))
	return c, err
}

// ListCVs lists active CV metadata.
func (s *Store) ListCVs(ctx context.Context, userID string, limit, offset int) ([]CV, int, error) {
	var total int
	if err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.cv_document
		WHERE user_id = $1::uuid AND deleted_at IS NULL AND status <> 'deleted'`, userID).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+cvColumns+` FROM app.cv_document
		WHERE user_id = $1::uuid AND deleted_at IS NULL AND status <> 'deleted'
		ORDER BY uploaded_at DESC, id DESC
		LIMIT $2 OFFSET $3`, userID, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	cvs := make([]CV, 0)
	for rows.Next() {
		c, err := scanCV(rows)
		if err != nil {
			return nil, 0, err
		}
		cvs = append(cvs, c)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return cvs, total, nil
}

// GetCV returns one active CV metadata row owned by userID.
func (s *Store) GetCV(ctx context.Context, userID, id string) (CV, error) {
	c, err := scanCV(s.db.QueryRowContext(ctx,
		`SELECT `+cvColumns+` FROM app.cv_document
		 WHERE id = $1::uuid AND user_id = $2::uuid
		   AND deleted_at IS NULL AND status <> 'deleted'`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return CV{}, ErrNotFound
	}
	return c, err
}

func (s *Store) classifyCVMiss(ctx context.Context, q queryer, userID, id string) error {
	var version int
	err := q.QueryRowContext(ctx, `
		SELECT version FROM app.cv_document
		WHERE id = $1::uuid AND user_id = $2::uuid
		  AND deleted_at IS NULL AND status <> 'deleted'`, id, userID).Scan(&version)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	return ErrVersionConflict
}

// UpdateCV applies a versioned metadata patch.
func (s *Store) UpdateCV(ctx context.Context, userID, id string, u cvUpdate) (CV, error) {
	args := []any{id, userID, u.ExpectedVersion}
	var sets []string
	addValue := func(column string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf("%s = $%d", column, len(args)))
	}
	if u.FileName.Set && u.FileName.Value != nil {
		addValue("file_name", *u.FileName.Value)
	}
	if u.RoleTag.Set {
		if u.RoleTag.Value == nil {
			addValue("role_tag", nil)
		} else {
			addValue("role_tag", *u.RoleTag.Value)
		}
	}
	if u.IncludeInAIMemory.Set && u.IncludeInAIMemory.Value != nil {
		addValue("include_in_ai_memory", *u.IncludeInAIMemory.Value)
	}
	sets = append(sets, "version = version + 1")
	c, err := scanCV(s.db.QueryRowContext(ctx, fmt.Sprintf(`
		UPDATE app.cv_document SET %s
		WHERE id = $1::uuid AND user_id = $2::uuid
		  AND deleted_at IS NULL AND status <> 'deleted' AND version = $3
		RETURNING %s`, strings.Join(sets, ", "), cvColumns), args...))
	if errors.Is(err, sql.ErrNoRows) {
		return CV{}, s.classifyCVMiss(ctx, s.db, userID, id)
	}
	return c, err
}

// DeleteCV soft-deletes CV metadata.
func (s *Store) DeleteCV(ctx context.Context, userID, id string, expectedVersion *int) error {
	var versionArg any
	if expectedVersion != nil {
		versionArg = *expectedVersion
	}
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.cv_document
		SET status = 'deleted', deleted_at = now(), version = version + 1
		WHERE id = $1::uuid AND user_id = $2::uuid
		  AND deleted_at IS NULL AND status <> 'deleted'
		  AND ($3::int IS NULL OR version = $3::int)`, id, userID, versionArg)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n > 0 {
		return nil
	}
	return s.classifyCVMiss(ctx, s.db, userID, id)
}

// ListSavedJobs lists a user's saved jobs.
func (s *Store) ListSavedJobs(ctx context.Context, userID string, limit, offset int) ([]SavedJob, int, error) {
	var total int
	if err := s.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.saved_job WHERE user_id = $1::uuid`, userID).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+savedJobColumns+` FROM app.saved_job
		WHERE user_id = $1::uuid
		ORDER BY saved_at DESC, job_key DESC
		LIMIT $2 OFFSET $3`, userID, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	jobs := make([]SavedJob, 0)
	for rows.Next() {
		j, err := scanSavedJob(rows)
		if err != nil {
			return nil, 0, err
		}
		jobs = append(jobs, j)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return jobs, total, nil
}

// UpsertSavedJob creates or updates a saved job and reports whether it was new.
func (s *Store) UpsertSavedJob(ctx context.Context, userID string, in savedJobCreate) (SavedJob, bool, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return SavedJob{}, false, err
	}
	defer func() { _ = tx.Rollback() }()
	var existing int
	err = tx.QueryRowContext(ctx,
		`SELECT 1 FROM app.saved_job WHERE user_id = $1::uuid AND job_key = $2 FOR UPDATE`,
		userID, in.JobKey).Scan(&existing)
	created := false
	var job SavedJob
	switch {
	case errors.Is(err, sql.ErrNoRows):
		job, err = scanSavedJob(tx.QueryRowContext(ctx, `
			INSERT INTO app.saved_job (user_id, job_key, job_snapshot, note)
			VALUES ($1::uuid, $2, $3::jsonb, $4)
			RETURNING `+savedJobColumns, userID, in.JobKey, string(in.JobSnapshot), nullableString(in.Note)))
		created = true
	case err != nil:
		return SavedJob{}, false, err
	default:
		job, err = scanSavedJob(tx.QueryRowContext(ctx, `
			UPDATE app.saved_job
			SET job_snapshot = $3::jsonb, note = $4, version = version + 1
			WHERE user_id = $1::uuid AND job_key = $2
			RETURNING `+savedJobColumns, userID, in.JobKey, string(in.JobSnapshot), nullableString(in.Note)))
	}
	if err != nil {
		return SavedJob{}, false, err
	}
	if err := tx.Commit(); err != nil {
		return SavedJob{}, false, err
	}
	return job, created, nil
}

func (s *Store) classifySavedJobMiss(ctx context.Context, userID string, jobKey int64) error {
	var one int
	err := s.db.QueryRowContext(ctx,
		`SELECT 1 FROM app.saved_job WHERE user_id = $1::uuid AND job_key = $2`,
		userID, jobKey).Scan(&one)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	return ErrVersionConflict
}

// UpdateSavedJob applies a versioned saved-job patch.
func (s *Store) UpdateSavedJob(ctx context.Context, userID string, jobKey int64, u savedJobUpdate) (SavedJob, error) {
	args := []any{userID, jobKey, nullableVersion(u.ExpectedVersion)}
	var sets []string
	addValue := func(column string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf("%s = $%d", column, len(args)))
	}
	addExpr := func(expr string, value any) {
		args = append(args, value)
		sets = append(sets, fmt.Sprintf(expr, len(args)))
	}
	if u.JobSnapshot.Set && u.JobSnapshot.Value != nil {
		addExpr("job_snapshot = $%d::jsonb", string(*u.JobSnapshot.Value))
	}
	if u.Note.Set {
		if u.Note.Value == nil {
			addValue("note", nil)
		} else {
			addValue("note", *u.Note.Value)
		}
	}
	sets = append(sets, "version = version + 1")
	j, err := scanSavedJob(s.db.QueryRowContext(ctx, fmt.Sprintf(`
		UPDATE app.saved_job SET %s
		WHERE user_id = $1::uuid AND job_key = $2
		  AND ($3::int IS NULL OR version = $3::int)
		RETURNING %s`, strings.Join(sets, ", "), savedJobColumns), args...))
	if errors.Is(err, sql.ErrNoRows) {
		return SavedJob{}, s.classifySavedJobMiss(ctx, userID, jobKey)
	}
	return j, err
}

// DeleteSavedJob removes a saved job.
func (s *Store) DeleteSavedJob(ctx context.Context, userID string, jobKey int64) error {
	res, err := s.db.ExecContext(ctx,
		`DELETE FROM app.saved_job WHERE user_id = $1::uuid AND job_key = $2`, userID, jobKey)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return ErrNotFound
	}
	return nil
}

func (s *Store) verifyApplicationRefs(ctx context.Context, q queryer, userID string, resumeID, coverID *string) error {
	if resumeID != nil {
		var one int
		err := q.QueryRowContext(ctx,
			`SELECT 1 FROM app.tailored_resume WHERE id = $1::uuid AND user_id = $2::uuid`,
			*resumeID, userID).Scan(&one)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrReferenceNotFound
		}
		if err != nil {
			return err
		}
	}
	if coverID != nil {
		var one int
		err := q.QueryRowContext(ctx,
			`SELECT 1 FROM app.cover_letter WHERE id = $1::uuid AND user_id = $2::uuid`,
			*coverID, userID).Scan(&one)
		if errors.Is(err, sql.ErrNoRows) {
			return ErrReferenceNotFound
		}
		if err != nil {
			return err
		}
	}
	return nil
}

// ListApplications lists a user's tracked applications.
func (s *Store) ListApplications(ctx context.Context, userID string, limit, offset int, stage *string) ([]Application, int, error) {
	where := []string{"user_id = $1::uuid"}
	args := []any{userID}
	if stage != nil {
		args = append(args, *stage)
		where = append(where, fmt.Sprintf("stage = $%d", len(args)))
	}
	whereSQL := strings.Join(where, " AND ")
	var total int
	if err := s.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.application WHERE `+whereSQL, args...).Scan(&total); err != nil {
		return nil, 0, err
	}
	queryArgs := append(append([]any{}, args...), limit, offset)
	rows, err := s.db.QueryContext(ctx, fmt.Sprintf(`
		SELECT %s FROM app.application
		WHERE %s
		ORDER BY updated_at DESC, id DESC
		LIMIT $%d OFFSET $%d`, applicationColumns, whereSQL, len(args)+1, len(args)+2), queryArgs...)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	apps := make([]Application, 0)
	for rows.Next() {
		a, err := scanApplication(rows)
		if err != nil {
			return nil, 0, err
		}
		apps = append(apps, a)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return apps, total, nil
}

// GetApplication returns one owned application.
func (s *Store) GetApplication(ctx context.Context, userID, id string) (Application, error) {
	a, err := scanApplication(s.db.QueryRowContext(ctx,
		`SELECT `+applicationColumns+` FROM app.application
		 WHERE id = $1::uuid AND user_id = $2::uuid`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Application{}, ErrNotFound
	}
	return a, err
}

// CreateApplication inserts a tracked application with its first timeline event.
func (s *Store) CreateApplication(ctx context.Context, userID string, in applicationCreate) (Application, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Application{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := s.verifyApplicationRefs(ctx, tx, userID, in.TailoredResumeID, in.CoverLetterID); err != nil {
		return Application{}, err
	}
	appliedAt := in.AppliedAt
	if appliedAt == nil && in.Stage == "applied" {
		now := s.reminderNow()
		appliedAt = &now
	}
	a, err := scanApplication(tx.QueryRowContext(ctx, `
		INSERT INTO app.application (
			user_id, job_key, job_snapshot, stage, tailored_resume_id,
			cover_letter_id, note, applied_at, next_follow_up_at
		) VALUES ($1::uuid, $2, $3::jsonb, $4, $5::uuid, $6::uuid, $7, $8, $9)
		RETURNING `+applicationColumns,
		userID, in.JobKey, string(in.JobSnapshot), in.Stage,
		nullableString(in.TailoredResumeID), nullableString(in.CoverLetterID),
		nullableString(in.Note), nullableTime(appliedAt), nullableTime(in.NextFollowUpAt)))
	if err != nil {
		if isUniqueViolation(err) {
			return Application{}, ErrAlreadyExists
		}
		if isForeignKeyViolation(err) {
			return Application{}, ErrReferenceNotFound
		}
		return Application{}, err
	}
	if err := s.insertApplicationEvent(ctx, tx, userID, a.ID, "created", nil, &a.Stage, a.Note, nil); err != nil {
		return Application{}, err
	}
	if err := s.syncApplicationReminderTx(ctx, tx, userID, a.ID); err != nil {
		return Application{}, err
	}
	if err := tx.Commit(); err != nil {
		return Application{}, err
	}
	return a, nil
}

func (s *Store) classifyApplicationMiss(ctx context.Context, q queryer, userID, id string) error {
	var version int
	err := q.QueryRowContext(ctx,
		`SELECT version FROM app.application WHERE id = $1::uuid AND user_id = $2::uuid`,
		id, userID).Scan(&version)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	return ErrVersionConflict
}

func stringPtrEqual(a, b *string) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

func timePtrEqual(a, b *time.Time) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return a.Equal(*b)
}

func jsonRawEqual(a, b json.RawMessage) bool {
	var av, bv any
	if err := json.Unmarshal(a, &av); err != nil {
		return false
	}
	if err := json.Unmarshal(b, &bv); err != nil {
		return false
	}
	ac, err := json.Marshal(av)
	if err != nil {
		return false
	}
	bc, err := json.Marshal(bv)
	if err != nil {
		return false
	}
	return bytes.Equal(ac, bc)
}

// UpdateApplication applies a versioned application patch. Repeating the same
// state is a no-op that returns the current row without bumping the version or
// appending timeline events, so retried stage transitions are idempotent.
func (s *Store) UpdateApplication(ctx context.Context, userID, id string, u applicationUpdate) (Application, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return Application{}, err
	}
	defer func() { _ = tx.Rollback() }()
	current, err := scanApplication(tx.QueryRowContext(ctx, `
		SELECT `+applicationColumns+` FROM app.application
		WHERE id = $1::uuid AND user_id = $2::uuid
		FOR UPDATE`, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return Application{}, ErrNotFound
	}
	if err != nil {
		return Application{}, err
	}

	next := current
	snapshotChanged := false
	if u.JobSnapshot.Set && u.JobSnapshot.Value != nil &&
		!jsonRawEqual(current.JobSnapshot, *u.JobSnapshot.Value) {
		next.JobSnapshot = *u.JobSnapshot.Value
		snapshotChanged = true
	}
	stageChanged := false
	if u.Stage.Set && u.Stage.Value != nil && current.Stage != *u.Stage.Value {
		next.Stage = *u.Stage.Value
		stageChanged = true
	}
	resumeChanged := false
	if u.TailoredResumeID.Set && !stringPtrEqual(current.TailoredResumeID, u.TailoredResumeID.Value) {
		next.TailoredResumeID = u.TailoredResumeID.Value
		resumeChanged = true
	}
	coverChanged := false
	if u.CoverLetterID.Set && !stringPtrEqual(current.CoverLetterID, u.CoverLetterID.Value) {
		next.CoverLetterID = u.CoverLetterID.Value
		coverChanged = true
	}
	noteChanged := false
	if u.Note.Set && !stringPtrEqual(current.Note, u.Note.Value) {
		next.Note = u.Note.Value
		noteChanged = true
	}
	appliedChanged := false
	if u.AppliedAt.Set && !timePtrEqual(current.AppliedAt, u.AppliedAt.Value) {
		next.AppliedAt = u.AppliedAt.Value
		appliedChanged = true
	}
	followUpChanged := false
	if u.NextFollowUpAt.Set && !timePtrEqual(current.NextFollowUpAt, u.NextFollowUpAt.Value) {
		next.NextFollowUpAt = u.NextFollowUpAt.Value
		followUpChanged = true
	}
	if u.Stage.Set && u.Stage.Value != nil && *u.Stage.Value == "applied" &&
		!u.AppliedAt.Set && next.AppliedAt == nil {
		now := s.reminderNow()
		next.AppliedAt = &now
		appliedChanged = true
	}
	if !snapshotChanged && !stageChanged && !resumeChanged && !coverChanged &&
		!noteChanged && !appliedChanged && !followUpChanged {
		return current, nil
	}
	if u.ExpectedVersion != nil && current.Version != *u.ExpectedVersion {
		return Application{}, ErrVersionConflict
	}
	if resumeChanged || coverChanged {
		var resumeCheck, coverCheck *string
		if resumeChanged {
			resumeCheck = next.TailoredResumeID
		}
		if coverChanged {
			coverCheck = next.CoverLetterID
		}
		if err := s.verifyApplicationRefs(ctx, tx, userID, resumeCheck, coverCheck); err != nil {
			return Application{}, err
		}
	}
	updated, err := scanApplication(tx.QueryRowContext(ctx, `
		UPDATE app.application
		SET job_snapshot = $3::jsonb,
		    stage = $4,
		    tailored_resume_id = $5::uuid,
		    cover_letter_id = $6::uuid,
		    note = $7,
		    applied_at = $8,
		    next_follow_up_at = $9,
		    version = version + 1
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+applicationColumns,
		id, userID, string(next.JobSnapshot), next.Stage,
		nullableString(next.TailoredResumeID), nullableString(next.CoverLetterID),
		nullableString(next.Note), nullableTime(next.AppliedAt),
		nullableTime(next.NextFollowUpAt)))
	if err != nil {
		if isForeignKeyViolation(err) {
			return Application{}, ErrReferenceNotFound
		}
		return Application{}, err
	}
	if stageChanged {
		from := current.Stage
		to := updated.Stage
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "stage_changed",
			&from, &to, nil, map[string]any{"from_stage": from, "to_stage": to}); err != nil {
			return Application{}, err
		}
	}
	if noteChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "note_updated",
			nil, nil, updated.Note, map[string]any{"has_note": updated.Note != nil}); err != nil {
			return Application{}, err
		}
	}
	if followUpChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "follow_up_updated",
			nil, nil, nil, map[string]any{"next_follow_up_at": updated.NextFollowUpAt}); err != nil {
			return Application{}, err
		}
	}
	if resumeChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "resume_updated",
			nil, nil, nil, map[string]any{"tailored_resume_id": updated.TailoredResumeID}); err != nil {
			return Application{}, err
		}
	}
	if coverChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "cover_letter_updated",
			nil, nil, nil, map[string]any{"cover_letter_id": updated.CoverLetterID}); err != nil {
			return Application{}, err
		}
	}
	if snapshotChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "details_updated",
			nil, nil, nil, map[string]any{"job_snapshot_changed": true}); err != nil {
			return Application{}, err
		}
	}
	if appliedChanged && !stageChanged {
		if err := s.insertApplicationEvent(ctx, tx, userID, id, "details_updated",
			nil, nil, nil, map[string]any{"applied_at": updated.AppliedAt}); err != nil {
			return Application{}, err
		}
	}
	if err := s.syncApplicationReminderTx(ctx, tx, userID, id); err != nil {
		return Application{}, err
	}
	if err := tx.Commit(); err != nil {
		return Application{}, err
	}
	return updated, nil
}

// DeleteApplication removes a tracked application, its timeline, and any pending reminder.
func (s *Store) DeleteApplication(ctx context.Context, userID, id string) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()
	res, err := tx.ExecContext(ctx,
		`DELETE FROM app.application WHERE id = $1::uuid AND user_id = $2::uuid`, id, userID)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return ErrNotFound
	}
	if err := s.cancelAppRemindersTx(ctx, tx, userID, id, "application_removed", ""); err != nil {
		return err
	}
	return tx.Commit()
}

// UpsertCloseReport records or refreshes a user's report for a job.
func (s *Store) UpsertCloseReport(ctx context.Context, userID string, jobKey int64, reason string) (CloseReport, error) {
	r, err := scanCloseReport(s.db.QueryRowContext(ctx, `
		INSERT INTO app.close_report (user_id, job_key, reason)
		VALUES ($1::uuid, $2, $3)
		ON CONFLICT (user_id, job_key) WHERE user_id IS NOT NULL DO UPDATE
		SET reason = EXCLUDED.reason, updated_at = now()
		RETURNING `+closeReportColumns, userID, jobKey, reason))
	return r, err
}

// ExportBundle is all user-owned records returned by data export.
type ExportBundle struct {
	Profile             Profile
	Preferences         Preferences
	Facts               []Fact
	CVs                 []CV
	SavedJobs           []SavedJob
	Applications        []Application
	ApplicationEvents   []ApplicationEvent
	TailoredResumes     []TailoredResume
	CoverLetters        []CoverLetter
	CoverLetterVersions []CoverLetterVersion
	CloseReports        []CloseReport
}

func scanAll[T any](ctx context.Context, db *sql.DB, scan func(rowScanner) (T, error), query string, args ...any) ([]T, error) {
	rows, err := db.QueryContext(ctx, query, args...)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	items := make([]T, 0)
	for rows.Next() {
		item, err := scan(rows)
		if err != nil {
			return nil, err
		}
		items = append(items, item)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	return items, nil
}

type coverLetterRevision struct {
	Title        *string
	Content      string
	Tone         string
	Notes        *string
	Claims       json.RawMessage
	FactCheck    json.RawMessage
	Model        *string
	Instructions *string
	Status       string
	ApprovedAt   *time.Time
	GeneratedAt  *time.Time
}

func (s *Store) insertCoverLetterVersion(ctx context.Context, tx *sql.Tx, userID string, cl CoverLetter) error {
	_, err := tx.ExecContext(ctx, `
		INSERT INTO app.cover_letter_version (
			cover_letter_id, user_id, version, title, content, tone,
			claims, fact_check, instructions, model
		) VALUES (
			$1::uuid, $2::uuid, $3, $4, $5, $6,
			$7::jsonb, $8::jsonb, $9, $10
		)`,
		cl.ID, userID, cl.Version, nullableString(cl.Title), cl.Content, cl.Tone,
		string(cl.Claims), string(cl.FactCheck), nullableString(cl.Instructions), nullableString(cl.Model))
	return err
}

// CreateCoverLetter inserts a private draft and its first version snapshot.
func (s *Store) CreateCoverLetter(ctx context.Context, userID string, in coverLetterCreate) (CoverLetter, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return CoverLetter{}, err
	}
	defer func() { _ = tx.Rollback() }()
	if in.TailoredResumeID != nil {
		var one int
		err := tx.QueryRowContext(ctx,
			`SELECT 1 FROM app.tailored_resume WHERE id = $1::uuid AND user_id = $2::uuid`,
			*in.TailoredResumeID, userID).Scan(&one)
		if errors.Is(err, sql.ErrNoRows) {
			return CoverLetter{}, ErrReferenceNotFound
		}
		if err != nil {
			return CoverLetter{}, err
		}
	}
	snapshot := in.JobSnapshot
	if len(snapshot) == 0 {
		snapshot = json.RawMessage(`{}`)
	}
	claims := in.Claims
	if len(claims) == 0 {
		claims = json.RawMessage(`[]`)
	}
	factCheck := in.FactCheck
	if len(factCheck) == 0 {
		factCheck = json.RawMessage(`{}`)
	}
	cl, err := scanCoverLetter(tx.QueryRowContext(ctx, `
		INSERT INTO app.cover_letter (
			user_id, job_key, job_snapshot, custom_jd, tailored_resume_id,
			title, content, tone, user_notes, claims, fact_check, model,
			instructions, status, generated_at, version
		) VALUES (
			$1::uuid, $2, $3::jsonb, $4, $5::uuid,
			$6, $7, $8, $9, $10::jsonb, $11::jsonb, $12,
			$13, 'draft', $14, 1
		) RETURNING `+coverLetterColumns,
		userID, nullableInt64(in.JobKey), string(snapshot), nullableString(in.CustomJD),
		nullableString(in.TailoredResumeID), nullableString(in.Title), in.Content,
		in.Tone, nullableString(in.Notes), string(claims), string(factCheck),
		nullableString(in.Model), nullableString(in.Instructions), nullableTime(in.GeneratedAt)))
	if err != nil {
		if isForeignKeyViolation(err) {
			return CoverLetter{}, ErrReferenceNotFound
		}
		return CoverLetter{}, err
	}
	if err := s.insertCoverLetterVersion(ctx, tx, userID, cl); err != nil {
		return CoverLetter{}, err
	}
	if err := tx.Commit(); err != nil {
		return CoverLetter{}, err
	}
	return cl, nil
}

// ListCoverLetters lists a user's cover letters, optionally filtered by job.
func (s *Store) ListCoverLetters(ctx context.Context, userID string, limit, offset int, jobKey *int64) ([]CoverLetter, int, error) {
	where := []string{"user_id = $1::uuid"}
	args := []any{userID}
	if jobKey != nil {
		args = append(args, *jobKey)
		where = append(where, fmt.Sprintf("job_key = $%d", len(args)))
	}
	whereSQL := strings.Join(where, " AND ")
	var total int
	if err := s.db.QueryRowContext(ctx,
		`SELECT count(*) FROM app.cover_letter WHERE `+whereSQL, args...).Scan(&total); err != nil {
		return nil, 0, err
	}
	queryArgs := append(append([]any{}, args...), limit, offset)
	rows, err := s.db.QueryContext(ctx, fmt.Sprintf(`
		SELECT %s FROM app.cover_letter
		WHERE %s
		ORDER BY updated_at DESC, created_at DESC, id DESC
		LIMIT $%d OFFSET $%d`, coverLetterColumns, whereSQL, len(args)+1, len(args)+2), queryArgs...)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	items := make([]CoverLetter, 0)
	for rows.Next() {
		cl, err := scanCoverLetter(rows)
		if err != nil {
			return nil, 0, err
		}
		items = append(items, cl)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return items, total, nil
}

// UpdateCoverLetter persists a new content/version revision atomically.
func (s *Store) UpdateCoverLetter(
	ctx context.Context,
	userID, id string,
	expectedVersion int,
	next coverLetterRevision,
) (CoverLetter, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return CoverLetter{}, err
	}
	defer func() { _ = tx.Rollback() }()
	var currentVersion int
	err = tx.QueryRowContext(ctx, `
		SELECT version FROM app.cover_letter
		WHERE id = $1::uuid AND user_id = $2::uuid FOR UPDATE`, id, userID).Scan(&currentVersion)
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	if err != nil {
		return CoverLetter{}, err
	}
	if currentVersion != expectedVersion {
		return CoverLetter{}, ErrVersionConflict
	}
	newVersion := currentVersion + 1
	claims := next.Claims
	if len(claims) == 0 {
		claims = json.RawMessage(`[]`)
	}
	factCheck := next.FactCheck
	if len(factCheck) == 0 {
		factCheck = json.RawMessage(`{}`)
	}
	cl, err := scanCoverLetter(tx.QueryRowContext(ctx, `
		UPDATE app.cover_letter
		SET title = $3, content = $4, tone = $5, user_notes = $6,
		    claims = $7::jsonb, fact_check = $8::jsonb, model = $9,
		    instructions = $10, status = $11, approved_at = $12,
		    generated_at = COALESCE($13, generated_at),
		    version = $14, updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+coverLetterColumns,
		id, userID, nullableString(next.Title), next.Content, next.Tone,
		nullableString(next.Notes), string(claims), string(factCheck),
		nullableString(next.Model), nullableString(next.Instructions), next.Status,
		nullableTime(next.ApprovedAt), nullableTime(next.GeneratedAt), newVersion))
	if err != nil {
		return CoverLetter{}, err
	}
	if err := s.insertCoverLetterVersion(ctx, tx, userID, cl); err != nil {
		return CoverLetter{}, err
	}
	if err := tx.Commit(); err != nil {
		return CoverLetter{}, err
	}
	return cl, nil
}

// ApproveCoverLetter marks the current verified content approved.
func (s *Store) ApproveCoverLetter(
	ctx context.Context,
	userID, id string,
	expectedVersion int,
	claims, factCheck json.RawMessage,
) (CoverLetter, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return CoverLetter{}, err
	}
	defer func() { _ = tx.Rollback() }()
	var currentVersion int
	err = tx.QueryRowContext(ctx, `
		SELECT version FROM app.cover_letter
		WHERE id = $1::uuid AND user_id = $2::uuid FOR UPDATE`, id, userID).Scan(&currentVersion)
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	if err != nil {
		return CoverLetter{}, err
	}
	if currentVersion != expectedVersion {
		return CoverLetter{}, ErrVersionConflict
	}
	if len(claims) == 0 {
		claims = json.RawMessage(`[]`)
	}
	if len(factCheck) == 0 {
		factCheck = json.RawMessage(`{}`)
	}
	cl, err := scanCoverLetter(tx.QueryRowContext(ctx, `
		UPDATE app.cover_letter
		SET status = 'approved', approved_at = now(),
		    claims = $3::jsonb, fact_check = $4::jsonb, updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+coverLetterColumns,
		id, userID, string(claims), string(factCheck)))
	if err != nil {
		return CoverLetter{}, err
	}
	if err := tx.Commit(); err != nil {
		return CoverLetter{}, err
	}
	return cl, nil
}

// MarkCoverLetterExported records the exported status without losing content.
func (s *Store) MarkCoverLetterExported(ctx context.Context, userID, id string) (CoverLetter, error) {
	cl, err := scanCoverLetter(s.db.QueryRowContext(ctx, `
		UPDATE app.cover_letter
		SET status = CASE WHEN status = 'archived' THEN 'archived' ELSE 'exported' END,
		    updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+coverLetterColumns, id, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	return cl, err
}

// ListCoverLetterVersions returns immutable revision snapshots for one letter.
func (s *Store) ListCoverLetterVersions(
	ctx context.Context,
	userID, coverLetterID string,
	limit, offset int,
) ([]CoverLetterVersion, int, error) {
	var total int
	if err := s.db.QueryRowContext(ctx, `
		SELECT count(*)
		FROM app.cover_letter_version v
		WHERE v.cover_letter_id = $1::uuid
		  AND EXISTS (
		    SELECT 1 FROM app.cover_letter c
		    WHERE c.id = $1::uuid AND c.user_id = $2::uuid
		  )`,
		coverLetterID, userID).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+coverLetterVersionColumns+`
		FROM app.cover_letter_version
		WHERE cover_letter_id = $1::uuid
		  AND EXISTS (
		    SELECT 1 FROM app.cover_letter c
		    WHERE c.id = $1::uuid AND c.user_id = $2::uuid
		  )
		ORDER BY version DESC
		LIMIT $3 OFFSET $4`, coverLetterID, userID, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	items := make([]CoverLetterVersion, 0)
	for rows.Next() {
		version, err := scanCoverLetterVersion(rows)
		if err != nil {
			return nil, 0, err
		}
		items = append(items, version)
	}
	if err := rows.Err(); err != nil {
		return nil, 0, err
	}
	return items, total, nil
}

// RestoreCoverLetterVersion copies an older snapshot into a new draft revision.
func (s *Store) RestoreCoverLetterVersion(
	ctx context.Context,
	userID, coverLetterID string,
	sourceVersion int,
) (CoverLetter, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return CoverLetter{}, err
	}
	defer func() { _ = tx.Rollback() }()
	var currentVersion int
	err = tx.QueryRowContext(ctx, `
		SELECT version FROM app.cover_letter
		WHERE id = $1::uuid AND user_id = $2::uuid FOR UPDATE`,
		coverLetterID, userID).Scan(&currentVersion)
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	if err != nil {
		return CoverLetter{}, err
	}
	version, err := scanCoverLetterVersion(tx.QueryRowContext(ctx, `
		SELECT `+coverLetterVersionColumns+`
		FROM app.cover_letter_version
		WHERE cover_letter_id = $1::uuid AND version = $2
		  AND EXISTS (
		    SELECT 1 FROM app.cover_letter c
		    WHERE c.id = $1::uuid AND c.user_id = $3::uuid
		  )`,
		coverLetterID, sourceVersion, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return CoverLetter{}, ErrNotFound
	}
	if err != nil {
		return CoverLetter{}, err
	}
	newVersion := currentVersion + 1
	cl, err := scanCoverLetter(tx.QueryRowContext(ctx, `
		UPDATE app.cover_letter
		SET title = $3, content = $4, tone = $5, claims = $6::jsonb,
		    fact_check = $7::jsonb, instructions = $8, model = $9,
		    status = 'draft', approved_at = NULL, version = $10, updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid
		RETURNING `+coverLetterColumns,
		coverLetterID, userID, nullableString(version.Title), version.Content,
		version.Tone, string(version.Claims), string(version.FactCheck),
		nullableString(version.Instructions), nullableString(version.Model), newVersion))
	if err != nil {
		return CoverLetter{}, err
	}
	if err := s.insertCoverLetterVersion(ctx, tx, userID, cl); err != nil {
		return CoverLetter{}, err
	}
	if err := tx.Commit(); err != nil {
		return CoverLetter{}, err
	}
	return cl, nil
}

// DeleteCoverLetter removes a cover letter and its version snapshots.
func (s *Store) DeleteCoverLetter(ctx context.Context, userID, id string, expectedVersion *int) error {
	var versionArg any
	if expectedVersion != nil {
		versionArg = *expectedVersion
	}
	res, err := s.db.ExecContext(ctx, `
		DELETE FROM app.cover_letter
		WHERE id = $1::uuid AND user_id = $2::uuid
		  AND ($3::int IS NULL OR version = $3::int)`, id, userID, versionArg)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n > 0 {
		return nil
	}
	var version int
	err = s.db.QueryRowContext(ctx, `
		SELECT version FROM app.cover_letter
		WHERE id = $1::uuid AND user_id = $2::uuid`, id, userID).Scan(&version)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	return ErrVersionConflict
}

// Export returns all user-owned records (CV metadata only, never file bytes).
func (s *Store) Export(ctx context.Context, userID string) (ExportBundle, error) {
	var out ExportBundle
	var err error
	if out.Profile, err = s.GetMe(ctx, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.Preferences, err = s.GetPreferences(ctx, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.Facts, _, err = s.ListFacts(ctx, userID, 100000, 0, nil, nil); err != nil {
		return ExportBundle{}, err
	}
	if out.CVs, _, err = s.ListCVs(ctx, userID, 100000, 0); err != nil {
		return ExportBundle{}, err
	}
	if out.SavedJobs, _, err = s.ListSavedJobs(ctx, userID, 100000, 0); err != nil {
		return ExportBundle{}, err
	}
	if out.Applications, _, err = s.ListApplications(ctx, userID, 100000, 0, nil); err != nil {
		return ExportBundle{}, err
	}
	if out.ApplicationEvents, err = scanAll(ctx, s.db, scanApplicationEvent, `
		SELECT `+applicationEventColumns+` FROM app.application_event
		WHERE user_id = $1::uuid ORDER BY created_at DESC, id DESC`, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.TailoredResumes, err = scanAll(ctx, s.db, scanTailoredResume, `
		SELECT `+tailoredResumeColumns+` FROM app.tailored_resume
		WHERE user_id = $1::uuid ORDER BY created_at DESC, id DESC`, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.CoverLetters, err = scanAll(ctx, s.db, scanCoverLetter, `
		SELECT `+coverLetterColumns+` FROM app.cover_letter
		WHERE user_id = $1::uuid ORDER BY created_at DESC, id DESC`, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.CoverLetterVersions, err = scanAll(ctx, s.db, scanCoverLetterVersion, `
		SELECT `+coverLetterVersionColumns+` FROM app.cover_letter_version
		WHERE user_id = $1::uuid ORDER BY cover_letter_id, version DESC`, userID); err != nil {
		return ExportBundle{}, err
	}
	if out.CloseReports, err = scanAll(ctx, s.db, scanCloseReport, `
		SELECT `+closeReportColumns+` FROM app.close_report
		WHERE user_id = $1::uuid ORDER BY created_at DESC, id DESC`, userID); err != nil {
		return ExportBundle{}, err
	}
	return out, nil
}

func isUniqueViolation(err error) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "23505"
}

func isForeignKeyViolation(err error) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "23503"
}

// parseJobKey is used by handlers/tests to validate numeric job ids.
func parseJobKey(raw string) (int64, bool) {
	if raw == "" {
		return 0, false
	}
	for _, r := range raw {
		if r < '0' || r > '9' {
			return 0, false
		}
	}
	n, err := strconv.ParseInt(raw, 10, 64)
	if err != nil || n <= 0 {
		return 0, false
	}
	return n, true
}

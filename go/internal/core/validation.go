package core

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

var (
	factKinds = map[string]bool{
		"experience": true, "education": true, "project": true, "skill": true,
		"certification": true, "achievement": true, "summary": true,
	}
	factSources = map[string]bool{
		"manual": true, "cv": true, "ai": true, "import": true,
	}
	cvMimeTypes = map[string]bool{
		"application/pdf": true,
		"application/vnd.openxmlformats-officedocument.wordprocessingml.document": true,
	}
	stageValues = map[string]bool{
		"saved": true, "resume_ready": true, "applied": true,
		"interview": true, "offer": true, "rejected": true, "withdrawn": true,
	}
	levelValues = map[string]bool{
		"internship": true, "entry": true, "mid": true, "senior": true, "lead": true,
	}
	workSetups = map[string]bool{"remote": true, "hybrid": true, "onsite": true}
	cadences   = map[string]bool{"daily": true, "weekly": true, "off": true}
)

func readJSONBody(w http.ResponseWriter, r *http.Request, dst any) error {
	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	if err := dec.Decode(dst); err != nil {
		var maxErr *http.MaxBytesError
		if errors.As(err, &maxErr) {
			return &validationError{message: "request body too large"}
		}
		return &validationError{message: "invalid request body"}
	}
	if err := dec.Decode(&struct{}{}); !errors.Is(err, io.EOF) {
		return &validationError{message: "invalid request body"}
	}
	return nil
}

type validationError struct {
	message string
}

func (e *validationError) Error() string { return e.message }

func validationErr(message string) error { return &validationError{message: message} }

func normalizeText(field, raw string, max int) (string, error) {
	value := strings.TrimSpace(raw)
	if !utf8.ValidString(value) {
		return "", validationErr(field + " is not valid UTF-8")
	}
	if utf8.RuneCountInString(value) > max {
		return "", validationErr(field + " is too long")
	}
	for _, r := range value {
		if unicode.IsControl(r) {
			return "", validationErr(field + " contains control characters")
		}
	}
	return value, nil
}

func normalizeNullableText(field string, value *string, max int) (*string, error) {
	if value == nil {
		return nil, nil
	}
	trimmed, err := normalizeText(field, *value, max)
	if err != nil {
		return nil, err
	}
	if trimmed == "" {
		return nil, nil
	}
	return &trimmed, nil
}

func validateHTTPURL(field, raw string, max int) (string, error) {
	value, err := normalizeText(field, raw, max)
	if err != nil {
		return "", err
	}
	if value == "" {
		return "", nil
	}
	u, err := url.Parse(value)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" || u.User != nil {
		return "", validationErr(field + " must be an http(s) URL")
	}
	return value, nil
}

func normalizeTokens(field string, values []string, maxItems, maxLen int, allowed map[string]bool) ([]string, error) {
	if len(values) > maxItems {
		return nil, validationErr(field + " has too many items")
	}
	seen := make(map[string]bool, len(values))
	out := make([]string, 0, len(values))
	for _, raw := range values {
		value, err := normalizeText(field, raw, maxLen)
		if err != nil {
			return nil, err
		}
		if value == "" {
			return nil, validationErr(field + " must not contain empty items")
		}
		if allowed != nil && !allowed[value] {
			return nil, validationErr(field + " contains an unsupported value")
		}
		key := strings.ToLower(value)
		if seen[key] {
			continue
		}
		seen[key] = true
		out = append(out, value)
	}
	return out, nil
}

func normalizeSkills(values []string) ([]string, error) {
	return normalizeTokens("skills", values, 100, 80, nil)
}

func normalizeBullets(values []string) ([]string, error) {
	if len(values) > 50 {
		return nil, validationErr("bullets has too many items")
	}
	out := make([]string, 0, len(values))
	for _, raw := range values {
		value, err := normalizeText("bullets", raw, 1000)
		if err != nil {
			return nil, err
		}
		if value == "" {
			return nil, validationErr("bullets must not contain empty items")
		}
		out = append(out, value)
	}
	return out, nil
}

func normalizeJSONObject(field string, raw json.RawMessage, maxBytes int) (json.RawMessage, error) {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return json.RawMessage(`{}`), nil
	}
	var obj map[string]json.RawMessage
	if err := json.Unmarshal(trimmed, &obj); err != nil || obj == nil {
		return nil, validationErr(field + " must be a JSON object")
	}
	var compact bytes.Buffer
	if err := json.Compact(&compact, trimmed); err != nil {
		return nil, validationErr(field + " must be valid JSON")
	}
	if compact.Len() > maxBytes {
		return nil, validationErr(field + " is too large")
	}
	return json.RawMessage(compact.Bytes()), nil
}

func validateDate(field string, raw *string) (*string, error) {
	if raw == nil {
		return nil, nil
	}
	value, err := normalizeText(field, *raw, 10)
	if err != nil {
		return nil, err
	}
	if value == "" {
		return nil, nil
	}
	parsed, err := time.Parse("2006-01-02", value)
	if err != nil {
		return nil, validationErr(field + " must be YYYY-MM-DD")
	}
	out := parsed.Format("2006-01-02")
	return &out, nil
}

func validateTimestamp(field string, raw *string) (*time.Time, error) {
	if raw == nil {
		return nil, nil
	}
	value, err := normalizeText(field, *raw, 64)
	if err != nil {
		return nil, err
	}
	if value == "" {
		return nil, nil
	}
	parsed, err := time.Parse(time.RFC3339Nano, value)
	if err != nil {
		return nil, validationErr(field + " must be an RFC3339 timestamp")
	}
	parsed = parsed.UTC()
	return &parsed, nil
}

func validUUID(raw string) bool {
	if len(raw) != 36 {
		return false
	}
	for i, r := range raw {
		switch i {
		case 8, 13, 18, 23:
			if r != '-' {
				return false
			}
		default:
			if !((r >= '0' && r <= '9') || (r >= 'a' && r <= 'f') || (r >= 'A' && r <= 'F')) {
				return false
			}
		}
	}
	return true
}

func normalizeUUIDPtr(field string, raw *string) (*string, error) {
	if raw == nil {
		return nil, nil
	}
	value, err := normalizeText(field, *raw, 36)
	if err != nil {
		return nil, err
	}
	if value == "" {
		return nil, nil
	}
	if !validUUID(value) {
		return nil, validationErr(field + " must be a UUID")
	}
	value = strings.ToLower(value)
	return &value, nil
}

func validateVersion(v *int) (int, error) {
	if v == nil || *v < 1 {
		return 0, validationErr("version is required and must be >= 1")
	}
	return *v, nil
}

func validateOptionalVersion(v *int) (*int, error) {
	if v == nil {
		return nil, nil
	}
	n, err := validateVersion(v)
	if err != nil {
		return nil, err
	}
	return &n, nil
}

// ------------------------------------------------------------------ profile

type profileInput struct {
	Version         *int               `json:"version"`
	DisplayName     Optional[string]   `json:"display_name"`
	AvatarURL       Optional[string]   `json:"avatar_url"`
	Locale          Optional[string]   `json:"locale"`
	FullName        Optional[string]   `json:"full_name"`
	Headline        Optional[string]   `json:"headline"`
	Phone           Optional[string]   `json:"phone"`
	Location        Optional[string]   `json:"location"`
	PortfolioURL    Optional[string]   `json:"portfolio_url"`
	LinkedInURL     Optional[string]   `json:"linkedin_url"`
	Summary         Optional[string]   `json:"summary"`
	Skills          Optional[[]string] `json:"skills"`
	YearsExperience Optional[int]      `json:"years_experience"`
}

type profileUpdate struct {
	ExpectedVersion *int
	DisplayName     Optional[string]
	AvatarURL       Optional[string]
	Locale          Optional[string]
	FullName        Optional[string]
	Headline        Optional[string]
	Phone           Optional[string]
	Location        Optional[string]
	PortfolioURL    Optional[string]
	LinkedInURL     Optional[string]
	Summary         Optional[string]
	Skills          Optional[[]string]
	YearsExperience Optional[int]
}

func (u profileUpdate) hasChanges() bool {
	return u.DisplayName.Set || u.AvatarURL.Set || u.Locale.Set ||
		u.FullName.Set || u.Headline.Set || u.Phone.Set || u.Location.Set ||
		u.PortfolioURL.Set || u.LinkedInURL.Set || u.Summary.Set ||
		u.Skills.Set || u.YearsExperience.Set
}

func validateProfileInput(in profileInput) (profileUpdate, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return profileUpdate{}, err
	}
	out := profileUpdate{ExpectedVersion: version}
	nullable := func(field string, src Optional[string], max int) (Optional[string], error) {
		if !src.Set {
			return Optional[string]{}, nil
		}
		value, err := normalizeNullableText(field, src.Value, max)
		if err != nil {
			return Optional[string]{}, err
		}
		return Optional[string]{Set: true, Value: value}, nil
	}
	nullableURL := func(field string, src Optional[string]) (Optional[string], error) {
		if !src.Set {
			return Optional[string]{}, nil
		}
		if src.Value == nil {
			return Optional[string]{Set: true}, nil
		}
		value, err := validateHTTPURL(field, *src.Value, 500)
		if err != nil {
			return Optional[string]{}, err
		}
		if value == "" {
			return Optional[string]{Set: true}, nil
		}
		return Optional[string]{Set: true, Value: &value}, nil
	}
	if out.DisplayName, err = nullable("display_name", in.DisplayName, 200); err != nil {
		return profileUpdate{}, err
	}
	if out.AvatarURL, err = nullableURL("avatar_url", in.AvatarURL); err != nil {
		return profileUpdate{}, err
	}
	if out.FullName, err = nullable("full_name", in.FullName, 200); err != nil {
		return profileUpdate{}, err
	}
	if out.Headline, err = nullable("headline", in.Headline, 200); err != nil {
		return profileUpdate{}, err
	}
	if out.Phone, err = nullable("phone", in.Phone, 40); err != nil {
		return profileUpdate{}, err
	}
	if out.Location, err = nullable("location", in.Location, 120); err != nil {
		return profileUpdate{}, err
	}
	if out.PortfolioURL, err = nullableURL("portfolio_url", in.PortfolioURL); err != nil {
		return profileUpdate{}, err
	}
	if out.LinkedInURL, err = nullableURL("linkedin_url", in.LinkedInURL); err != nil {
		return profileUpdate{}, err
	}
	if out.Summary, err = nullable("summary", in.Summary, 5000); err != nil {
		return profileUpdate{}, err
	}
	if in.Locale.Set {
		if in.Locale.Value == nil {
			return profileUpdate{}, validationErr("locale must be a string")
		}
		value, err := normalizeText("locale", *in.Locale.Value, 35)
		if err != nil {
			return profileUpdate{}, err
		}
		if value == "" || len(value) < 2 {
			return profileUpdate{}, validationErr("locale is invalid")
		}
		for _, r := range value {
			if !(unicode.IsLetter(r) || unicode.IsDigit(r) || r == '-' || r == '_') {
				return profileUpdate{}, validationErr("locale is invalid")
			}
		}
		out.Locale = Optional[string]{Set: true, Value: &value}
	}
	if in.Skills.Set {
		if in.Skills.Value == nil {
			return profileUpdate{}, validationErr("skills must be an array")
		}
		skills, err := normalizeSkills(*in.Skills.Value)
		if err != nil {
			return profileUpdate{}, err
		}
		out.Skills = Optional[[]string]{Set: true, Value: &skills}
	}
	if in.YearsExperience.Set {
		if in.YearsExperience.Value != nil {
			years := *in.YearsExperience.Value
			if years < 0 || years > 80 {
				return profileUpdate{}, validationErr("years_experience must be between 0 and 80")
			}
			out.YearsExperience = Optional[int]{Set: true, Value: &years}
		} else {
			out.YearsExperience = Optional[int]{Set: true}
		}
	}
	if !out.hasChanges() {
		return profileUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ preferences

type preferencesInput struct {
	Version            *int               `json:"version"`
	PreferredFunctions Optional[[]string] `json:"preferred_functions"`
	RoleFamilies       Optional[[]string] `json:"role_families"`
	PreferredLocation  Optional[string]   `json:"preferred_location"`
	WorkSetups         Optional[[]string] `json:"work_setups"`
	PreferredLevel     Optional[string]   `json:"preferred_level"`
	Skills             Optional[[]string] `json:"skills"`
	MinSalary          Optional[int64]    `json:"min_salary"`
	SalaryCurrency     Optional[string]   `json:"salary_currency"`
	DailyPicksCadence  Optional[string]   `json:"daily_picks_cadence"`
	EmailReminders     Optional[bool]     `json:"email_reminders"`
}

type preferencesUpdate struct {
	ExpectedVersion    *int
	PreferredFunctions Optional[[]string]
	RoleFamilies       Optional[[]string]
	PreferredLocation  Optional[string]
	WorkSetups         Optional[[]string]
	PreferredLevel     Optional[string]
	Skills             Optional[[]string]
	MinSalary          Optional[int64]
	SalaryCurrency     Optional[string]
	DailyPicksCadence  Optional[string]
	EmailReminders     Optional[bool]
}

func (u preferencesUpdate) hasChanges() bool {
	return u.PreferredFunctions.Set || u.RoleFamilies.Set || u.PreferredLocation.Set ||
		u.WorkSetups.Set || u.PreferredLevel.Set || u.Skills.Set ||
		u.MinSalary.Set || u.SalaryCurrency.Set || u.DailyPicksCadence.Set ||
		u.EmailReminders.Set
}

func validatePreferencesInput(in preferencesInput) (preferencesUpdate, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return preferencesUpdate{}, err
	}
	out := preferencesUpdate{ExpectedVersion: version}
	tokenField := func(field string, src Optional[[]string], maxItems int, allowed map[string]bool, lower bool) (Optional[[]string], error) {
		if !src.Set {
			return Optional[[]string]{}, nil
		}
		if src.Value == nil {
			return Optional[[]string]{}, validationErr(field + " must be an array")
		}
		values := *src.Value
		if lower {
			lowered := make([]string, len(values))
			for i, v := range values {
				lowered[i] = strings.ToLower(strings.TrimSpace(v))
			}
			values = lowered
		}
		normalized, err := normalizeTokens(field, values, maxItems, 80, allowed)
		if err != nil {
			return Optional[[]string]{}, err
		}
		return Optional[[]string]{Set: true, Value: &normalized}, nil
	}
	if out.PreferredFunctions, err = tokenField("preferred_functions", in.PreferredFunctions, 50, nil, false); err != nil {
		return preferencesUpdate{}, err
	}
	if out.RoleFamilies, err = tokenField("role_families", in.RoleFamilies, 50, nil, false); err != nil {
		return preferencesUpdate{}, err
	}
	if out.WorkSetups, err = tokenField("work_setups", in.WorkSetups, 4, workSetups, true); err != nil {
		return preferencesUpdate{}, err
	}
	if out.Skills, err = tokenField("skills", in.Skills, 100, nil, false); err != nil {
		return preferencesUpdate{}, err
	}
	if in.PreferredLocation.Set {
		value, err := normalizeNullableText("preferred_location", in.PreferredLocation.Value, 120)
		if err != nil {
			return preferencesUpdate{}, err
		}
		out.PreferredLocation = Optional[string]{Set: true, Value: value}
	}
	if in.PreferredLevel.Set {
		if in.PreferredLevel.Value == nil {
			out.PreferredLevel = Optional[string]{Set: true}
		} else {
			value, err := normalizeText("preferred_level", *in.PreferredLevel.Value, 20)
			if err != nil {
				return preferencesUpdate{}, err
			}
			value = strings.ToLower(value)
			if !levelValues[value] {
				return preferencesUpdate{}, validationErr("preferred_level is invalid")
			}
			out.PreferredLevel = Optional[string]{Set: true, Value: &value}
		}
	}
	if in.MinSalary.Set {
		if in.MinSalary.Value == nil {
			out.MinSalary = Optional[int64]{Set: true}
		} else {
			salary := *in.MinSalary.Value
			if salary < 0 || salary > 1_000_000_000_000_000 {
				return preferencesUpdate{}, validationErr("min_salary is out of range")
			}
			out.MinSalary = Optional[int64]{Set: true, Value: &salary}
		}
	}
	if in.SalaryCurrency.Set {
		if in.SalaryCurrency.Value == nil {
			return preferencesUpdate{}, validationErr("salary_currency must be a string")
		}
		value, err := normalizeText("salary_currency", *in.SalaryCurrency.Value, 3)
		if err != nil {
			return preferencesUpdate{}, err
		}
		value = strings.ToUpper(value)
		if len(value) != 3 {
			return preferencesUpdate{}, validationErr("salary_currency must be a 3-letter code")
		}
		for _, r := range value {
			if r < 'A' || r > 'Z' {
				return preferencesUpdate{}, validationErr("salary_currency must be a 3-letter code")
			}
		}
		out.SalaryCurrency = Optional[string]{Set: true, Value: &value}
	}
	if in.DailyPicksCadence.Set {
		if in.DailyPicksCadence.Value == nil {
			return preferencesUpdate{}, validationErr("daily_picks_cadence must be a string")
		}
		value, err := normalizeText("daily_picks_cadence", *in.DailyPicksCadence.Value, 10)
		if err != nil {
			return preferencesUpdate{}, err
		}
		value = strings.ToLower(value)
		if !cadences[value] {
			return preferencesUpdate{}, validationErr("daily_picks_cadence is invalid")
		}
		out.DailyPicksCadence = Optional[string]{Set: true, Value: &value}
	}
	if in.EmailReminders.Set {
		if in.EmailReminders.Value == nil {
			return preferencesUpdate{}, validationErr("email_reminders must be a boolean")
		}
		value := *in.EmailReminders.Value
		out.EmailReminders = Optional[bool]{Set: true, Value: &value}
	}
	if !out.hasChanges() {
		return preferencesUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ facts

type factInput struct {
	Kind         string          `json:"kind"`
	Organization *string         `json:"organization"`
	Title        *string         `json:"title"`
	Location     *string         `json:"location"`
	StartDate    *string         `json:"start_date"`
	EndDate      *string         `json:"end_date"`
	IsCurrent    *bool           `json:"is_current"`
	Bullets      []string        `json:"bullets"`
	Skills       []string        `json:"skills"`
	SourceCVID   *string         `json:"source_cv_id"`
	Source       *string         `json:"source"`
	Metadata     json.RawMessage `json:"metadata"`
}

type factCreate struct {
	Kind         string
	Organization *string
	Title        *string
	Location     *string
	StartDate    *string
	EndDate      *string
	IsCurrent    bool
	Bullets      []string
	Skills       []string
	SourceCVID   *string
	Source       string
	Metadata     json.RawMessage
}

type factPatchInput struct {
	Version      *int                      `json:"version"`
	Kind         Optional[string]          `json:"kind"`
	Organization Optional[string]          `json:"organization"`
	Title        Optional[string]          `json:"title"`
	Location     Optional[string]          `json:"location"`
	StartDate    Optional[string]          `json:"start_date"`
	EndDate      Optional[string]          `json:"end_date"`
	IsCurrent    Optional[bool]            `json:"is_current"`
	Bullets      Optional[[]string]        `json:"bullets"`
	Skills       Optional[[]string]        `json:"skills"`
	SourceCVID   Optional[string]          `json:"source_cv_id"`
	Metadata     Optional[json.RawMessage] `json:"metadata"`
}

type factUpdate struct {
	ExpectedVersion int
	Kind            Optional[string]
	Organization    Optional[string]
	Title           Optional[string]
	Location        Optional[string]
	StartDate       Optional[string]
	EndDate         Optional[string]
	IsCurrent       Optional[bool]
	Bullets         Optional[[]string]
	Skills          Optional[[]string]
	SourceCVID      Optional[string]
	Metadata        Optional[json.RawMessage]
}

func (u factUpdate) hasChanges() bool {
	return u.Kind.Set || u.Organization.Set || u.Title.Set || u.Location.Set ||
		u.StartDate.Set || u.EndDate.Set || u.IsCurrent.Set || u.Bullets.Set ||
		u.Skills.Set || u.SourceCVID.Set || u.Metadata.Set
}

func validateFactInput(in factInput) (factCreate, error) {
	out := factCreate{Kind: in.Kind}
	if !factKinds[out.Kind] {
		return factCreate{}, validationErr("kind is invalid")
	}
	var err error
	if out.Organization, err = normalizeNullableText("organization", in.Organization, 200); err != nil {
		return factCreate{}, err
	}
	if out.Title, err = normalizeNullableText("title", in.Title, 200); err != nil {
		return factCreate{}, err
	}
	if out.Location, err = normalizeNullableText("location", in.Location, 200); err != nil {
		return factCreate{}, err
	}
	if out.StartDate, err = validateDate("start_date", in.StartDate); err != nil {
		return factCreate{}, err
	}
	if out.EndDate, err = validateDate("end_date", in.EndDate); err != nil {
		return factCreate{}, err
	}
	if out.StartDate != nil && out.EndDate != nil && *out.EndDate < *out.StartDate {
		return factCreate{}, validationErr("end_date must not be before start_date")
	}
	if in.IsCurrent != nil {
		out.IsCurrent = *in.IsCurrent
	}
	if out.IsCurrent && out.EndDate != nil {
		return factCreate{}, validationErr("is_current facts must not have an end_date")
	}
	if out.Bullets, err = normalizeBullets(in.Bullets); err != nil {
		return factCreate{}, err
	}
	if out.Skills, err = normalizeSkills(in.Skills); err != nil {
		return factCreate{}, err
	}
	if out.SourceCVID, err = normalizeUUIDPtr("source_cv_id", in.SourceCVID); err != nil {
		return factCreate{}, err
	}
	out.Source = "manual"
	if in.Source != nil {
		source, err := normalizeText("source", *in.Source, 20)
		if err != nil {
			return factCreate{}, err
		}
		if !factSources[source] {
			return factCreate{}, validationErr("source is invalid")
		}
		out.Source = source
	}
	if out.Metadata, err = normalizeJSONObject("metadata", in.Metadata, 16<<10); err != nil {
		return factCreate{}, err
	}
	return out, nil
}

func validateFactPatch(in factPatchInput) (factUpdate, error) {
	version, err := validateVersion(in.Version)
	if err != nil {
		return factUpdate{}, err
	}
	out := factUpdate{ExpectedVersion: version}
	if in.Kind.Set {
		if in.Kind.Value == nil || !factKinds[*in.Kind.Value] {
			return factUpdate{}, validationErr("kind is invalid")
		}
		out.Kind = in.Kind
	}
	nullable := func(field string, src Optional[string], max int) (Optional[string], error) {
		if !src.Set {
			return Optional[string]{}, nil
		}
		value, err := normalizeNullableText(field, src.Value, max)
		if err != nil {
			return Optional[string]{}, err
		}
		return Optional[string]{Set: true, Value: value}, nil
	}
	if out.Organization, err = nullable("organization", in.Organization, 200); err != nil {
		return factUpdate{}, err
	}
	if out.Title, err = nullable("title", in.Title, 200); err != nil {
		return factUpdate{}, err
	}
	if out.Location, err = nullable("location", in.Location, 200); err != nil {
		return factUpdate{}, err
	}
	if in.StartDate.Set {
		value, err := validateDate("start_date", in.StartDate.Value)
		if err != nil {
			return factUpdate{}, err
		}
		out.StartDate = Optional[string]{Set: true, Value: value}
	}
	if in.EndDate.Set {
		value, err := validateDate("end_date", in.EndDate.Value)
		if err != nil {
			return factUpdate{}, err
		}
		out.EndDate = Optional[string]{Set: true, Value: value}
	}
	if in.IsCurrent.Set {
		if in.IsCurrent.Value == nil {
			return factUpdate{}, validationErr("is_current must be a boolean")
		}
		out.IsCurrent = in.IsCurrent
	}
	if in.IsCurrent.Set && in.IsCurrent.Value != nil && *in.IsCurrent.Value &&
		in.EndDate.Set && in.EndDate.Value != nil {
		return factUpdate{}, validationErr("is_current facts must not have an end_date")
	}
	if in.Bullets.Set {
		if in.Bullets.Value == nil {
			return factUpdate{}, validationErr("bullets must be an array")
		}
		bullets, err := normalizeBullets(*in.Bullets.Value)
		if err != nil {
			return factUpdate{}, err
		}
		out.Bullets = Optional[[]string]{Set: true, Value: &bullets}
	}
	if in.Skills.Set {
		if in.Skills.Value == nil {
			return factUpdate{}, validationErr("skills must be an array")
		}
		skills, err := normalizeSkills(*in.Skills.Value)
		if err != nil {
			return factUpdate{}, err
		}
		out.Skills = Optional[[]string]{Set: true, Value: &skills}
	}
	if in.SourceCVID.Set {
		value, err := normalizeUUIDPtr("source_cv_id", in.SourceCVID.Value)
		if err != nil {
			return factUpdate{}, err
		}
		out.SourceCVID = Optional[string]{Set: true, Value: value}
	}
	if in.Metadata.Set {
		if in.Metadata.Value == nil {
			return factUpdate{}, validationErr("metadata must be a JSON object")
		}
		meta, err := normalizeJSONObject("metadata", *in.Metadata.Value, 16<<10)
		if err != nil {
			return factUpdate{}, err
		}
		out.Metadata = Optional[json.RawMessage]{Set: true, Value: &meta}
	}
	if !out.hasChanges() {
		return factUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ fact proposals

type proposalApproveInput struct {
	Kind         Optional[string]   `json:"kind"`
	Organization Optional[string]   `json:"organization"`
	Title        Optional[string]   `json:"title"`
	Location     Optional[string]   `json:"location"`
	StartDate    Optional[string]   `json:"start_date"`
	EndDate      Optional[string]   `json:"end_date"`
	IsCurrent    Optional[bool]     `json:"is_current"`
	Bullets      Optional[[]string] `json:"bullets"`
	Skills       Optional[[]string] `json:"skills"`
}

var placeholderPattern = regexp.MustCompile(`(?i)\[\s*(?:x+|n+|number|metric)\s*\]`)

func containsPlaceholder(values ...*string) bool {
	for _, value := range values {
		if value != nil && placeholderPattern.MatchString(*value) {
			return true
		}
	}
	return false
}

func proposalHasPlaceholder(f factCreate) bool {
	if containsPlaceholder(f.Organization, f.Title, f.Location) {
		return true
	}
	for _, bullet := range f.Bullets {
		value := bullet
		if containsPlaceholder(&value) {
			return true
		}
	}
	for _, skill := range f.Skills {
		value := skill
		if containsPlaceholder(&value) {
			return true
		}
	}
	return false
}

func proposalHasContent(f factCreate) bool {
	return (f.Title != nil && *f.Title != "") ||
		(f.Organization != nil && *f.Organization != "") ||
		len(f.Bullets) > 0 || len(f.Skills) > 0
}

// mergeProposalInput applies reviewer edits onto a proposal and validates the
// resulting fact. Approval always writes source=cv, never raw AI output.
func mergeProposalInput(p FactProposal, in proposalApproveInput) (factCreate, error) {
	base := factInput{
		Kind:         p.Kind,
		Organization: p.Organization,
		Title:        p.Title,
		Location:     p.Location,
		StartDate:    p.StartDate,
		EndDate:      p.EndDate,
		IsCurrent:    &p.IsCurrent,
		Bullets:      p.Bullets,
		Skills:       p.Skills,
		SourceCVID:   p.SourceCVID,
		Source:       new("cv"),
	}
	if in.Kind.Set {
		if in.Kind.Value == nil {
			return factCreate{}, validationErr("kind is invalid")
		}
		base.Kind = *in.Kind.Value
	}
	applyString := func(dst **string, src Optional[string]) {
		if src.Set {
			*dst = src.Value
		}
	}
	applyString(&base.Organization, in.Organization)
	applyString(&base.Title, in.Title)
	applyString(&base.Location, in.Location)
	applyString(&base.StartDate, in.StartDate)
	applyString(&base.EndDate, in.EndDate)
	if in.IsCurrent.Set {
		if in.IsCurrent.Value == nil {
			return factCreate{}, validationErr("is_current must be a boolean")
		}
		value := *in.IsCurrent.Value
		base.IsCurrent = &value
	}
	if in.Bullets.Set {
		if in.Bullets.Value == nil {
			return factCreate{}, validationErr("bullets must be an array")
		}
		base.Bullets = *in.Bullets.Value
	}
	if in.Skills.Set {
		if in.Skills.Value == nil {
			return factCreate{}, validationErr("skills must be an array")
		}
		base.Skills = *in.Skills.Value
	}
	fact, err := validateFactInput(base)
	if err != nil {
		return factCreate{}, err
	}
	if proposalHasPlaceholder(fact) {
		return factCreate{}, validationErr("replace placeholder values before approving")
	}
	if !proposalHasContent(fact) {
		return factCreate{}, validationErr("fact has no content to approve")
	}
	return fact, nil
}

// ------------------------------------------------------------------ bank profile chat

type bankProfileChatInput struct {
	Message string `json:"message"`
	Scope   string `json:"scope"`
	Retry   bool   `json:"retry"`
}

type bankProfileScopeInput struct {
	Scope string `json:"scope"`
}

func normalizeScope(raw string) (string, error) {
	value := strings.ToLower(strings.TrimSpace(raw))
	if value == "" || value == "profile" {
		return "profile", nil
	}
	if !validUUID(value) {
		return "", validationErr("scope must be 'profile' or a CV id")
	}
	return value, nil
}

func normalizeScopeQuery(raw string) (*string, error) {
	if strings.TrimSpace(raw) == "" {
		return nil, nil
	}
	scope, err := normalizeScope(raw)
	if err != nil {
		return nil, err
	}
	return &scope, nil
}

func normalizeChatMessage(raw string) (string, error) {
	value := strings.TrimSpace(raw)
	if !utf8.ValidString(value) {
		return "", validationErr("message is not valid UTF-8")
	}
	if value == "" {
		return "", validationErr("message is required")
	}
	if utf8.RuneCountInString(value) > 4000 {
		return "", validationErr("message must be 4000 characters or fewer")
	}
	for _, r := range value {
		if r == '\n' || r == '\r' || r == '\t' {
			continue
		}
		if unicode.IsControl(r) {
			return "", validationErr("message contains control characters")
		}
	}
	return value, nil
}

func validateBankProfileChatInput(in bankProfileChatInput) (string, string, bool, error) {
	message, err := normalizeChatMessage(in.Message)
	if err != nil {
		return "", "", false, err
	}
	scope, err := normalizeScope(in.Scope)
	if err != nil {
		return "", "", false, err
	}
	return message, scope, in.Retry, nil
}

type bankProfileProposalApproveInput struct {
	Version      *int               `json:"version"`
	Kind         Optional[string]   `json:"kind"`
	Organization Optional[string]   `json:"organization"`
	Title        Optional[string]   `json:"title"`
	Location     Optional[string]   `json:"location"`
	StartDate    Optional[string]   `json:"start_date"`
	EndDate      Optional[string]   `json:"end_date"`
	IsCurrent    Optional[bool]     `json:"is_current"`
	Bullets      Optional[[]string] `json:"bullets"`
	Skills       Optional[[]string] `json:"skills"`
}

func validateBankProfileApproveVersion(in bankProfileProposalApproveInput) (*int, error) {
	if in.Version == nil {
		return nil, nil
	}
	version, err := validateVersion(in.Version)
	if err != nil {
		return nil, err
	}
	return &version, nil
}

type bankProfileFactFields struct {
	Kind         string   `json:"kind"`
	Organization *string  `json:"organization"`
	Title        *string  `json:"title"`
	Location     *string  `json:"location"`
	StartDate    *string  `json:"start_date"`
	EndDate      *string  `json:"end_date"`
	IsCurrent    bool     `json:"is_current"`
	Bullets      []string `json:"bullets"`
	Skills       []string `json:"skills"`
}

func decodeBankProfileFields(raw json.RawMessage) (factInput, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	var fields bankProfileFactFields
	if err := decoder.Decode(&fields); err != nil {
		return factInput{}, validationErr("proposal fields are invalid")
	}
	if err := decoder.Decode(&struct{}{}); !errors.Is(err, io.EOF) {
		return factInput{}, validationErr("proposal fields are invalid")
	}
	isCurrent := fields.IsCurrent
	source := "ai"
	return factInput{
		Kind:         fields.Kind,
		Organization: fields.Organization,
		Title:        fields.Title,
		Location:     fields.Location,
		StartDate:    fields.StartDate,
		EndDate:      fields.EndDate,
		IsCurrent:    &isCurrent,
		Bullets:      fields.Bullets,
		Skills:       fields.Skills,
		Source:       &source,
	}, nil
}

// mergeBankProfileProposalInput decodes the stored proposed fields, applies
// reviewer edits, and validates the final fact. Approval never trusts raw
// model text: the Go API runs the same validation/placeholder checks as manual
// facts before writing app.fact_bank_item.
func mergeBankProfileProposalInput(
	rawProposed json.RawMessage,
	in bankProfileProposalApproveInput,
	sourceCV *string,
) (factCreate, error) {
	base, err := decodeBankProfileFields(rawProposed)
	if err != nil {
		return factCreate{}, err
	}
	base.SourceCVID = sourceCV
	if in.Kind.Set {
		if in.Kind.Value == nil {
			return factCreate{}, validationErr("kind is invalid")
		}
		base.Kind = *in.Kind.Value
	}
	applyString := func(dst **string, src Optional[string]) {
		if src.Set {
			*dst = src.Value
		}
	}
	applyString(&base.Organization, in.Organization)
	applyString(&base.Title, in.Title)
	applyString(&base.Location, in.Location)
	applyString(&base.StartDate, in.StartDate)
	applyString(&base.EndDate, in.EndDate)
	if in.IsCurrent.Set {
		if in.IsCurrent.Value == nil {
			return factCreate{}, validationErr("is_current must be a boolean")
		}
		value := *in.IsCurrent.Value
		base.IsCurrent = &value
	}
	if in.Bullets.Set {
		if in.Bullets.Value == nil {
			return factCreate{}, validationErr("bullets must be an array")
		}
		base.Bullets = *in.Bullets.Value
	}
	if in.Skills.Set {
		if in.Skills.Value == nil {
			return factCreate{}, validationErr("skills must be an array")
		}
		base.Skills = *in.Skills.Value
	}
	fact, err := validateFactInput(base)
	if err != nil {
		return factCreate{}, err
	}
	if proposalHasPlaceholder(fact) {
		return factCreate{}, validationErr("replace placeholder values before approving")
	}
	if !proposalHasContent(fact) {
		return factCreate{}, validationErr("fact has no content to approve")
	}
	return fact, nil
}

// ------------------------------------------------------------------ CVs

type cvInput struct {
	FileName          string  `json:"file_name"`
	RoleTag           *string `json:"role_tag"`
	MimeType          string  `json:"mime_type"`
	SizeBytes         *int64  `json:"size_bytes"`
	SHA256            *string `json:"sha256"`
	R2ObjectKey       string  `json:"r2_object_key"`
	IncludeInAIMemory *bool   `json:"include_in_ai_memory"`
}

type cvCreate struct {
	FileName          string
	RoleTag           *string
	MimeType          string
	SizeBytes         int64
	SHA256            *string
	R2ObjectKey       string
	IncludeInAIMemory bool
}

type cvPatchInput struct {
	Version           *int             `json:"version"`
	FileName          Optional[string] `json:"file_name"`
	RoleTag           Optional[string] `json:"role_tag"`
	IncludeInAIMemory Optional[bool]   `json:"include_in_ai_memory"`
}

type cvUpdate struct {
	ExpectedVersion   int
	FileName          Optional[string]
	RoleTag           Optional[string]
	IncludeInAIMemory Optional[bool]
}

func (u cvUpdate) hasChanges() bool {
	return u.FileName.Set || u.RoleTag.Set || u.IncludeInAIMemory.Set
}

func normalizeFileName(raw string) (string, error) {
	value, err := normalizeText("file_name", raw, 255)
	if err != nil {
		return "", err
	}
	if value == "" {
		return "", validationErr("file_name is required")
	}
	if strings.ContainsAny(value, `/\`) {
		return "", validationErr("file_name must not contain path separators")
	}
	return value, nil
}

func validateCVInput(userID string, in cvInput) (cvCreate, error) {
	fileName, err := normalizeFileName(in.FileName)
	if err != nil {
		return cvCreate{}, err
	}
	roleTag, err := normalizeNullableText("role_tag", in.RoleTag, 100)
	if err != nil {
		return cvCreate{}, err
	}
	mime, err := normalizeText("mime_type", in.MimeType, 120)
	if err != nil {
		return cvCreate{}, err
	}
	if !cvMimeTypes[mime] {
		return cvCreate{}, validationErr("mime_type is not supported")
	}
	if in.SizeBytes == nil || *in.SizeBytes <= 0 || *in.SizeBytes > 2*1024*1024 {
		return cvCreate{}, validationErr("size_bytes must be between 1 and 2097152")
	}
	var sha *string
	if in.SHA256 != nil {
		value, err := normalizeText("sha256", *in.SHA256, 64)
		if err != nil {
			return cvCreate{}, err
		}
		if value != "" {
			value = strings.ToLower(value)
			if len(value) != 64 {
				return cvCreate{}, validationErr("sha256 must be 64 hex characters")
			}
			for _, r := range value {
				if !((r >= '0' && r <= '9') || (r >= 'a' && r <= 'f')) {
					return cvCreate{}, validationErr("sha256 must be 64 hex characters")
				}
			}
			sha = &value
		}
	}
	key, err := normalizeText("r2_object_key", in.R2ObjectKey, 512)
	if err != nil {
		return cvCreate{}, err
	}
	if key == "" {
		return cvCreate{}, validationErr("r2_object_key is required")
	}
	prefix := "cvs/" + userID + "/"
	if !strings.HasPrefix(key, prefix) || len(key) == len(prefix) {
		return cvCreate{}, validationErr("r2_object_key must be under cvs/{user_id}/")
	}
	if strings.Contains(key, "..") || strings.Contains(key, "//") || strings.ContainsAny(key, `\ `) {
		return cvCreate{}, validationErr("r2_object_key is invalid")
	}
	for _, r := range key {
		if unicode.IsControl(r) {
			return cvCreate{}, validationErr("r2_object_key is invalid")
		}
	}
	include := true
	if in.IncludeInAIMemory != nil {
		include = *in.IncludeInAIMemory
	}
	return cvCreate{
		FileName:          fileName,
		RoleTag:           roleTag,
		MimeType:          mime,
		SizeBytes:         *in.SizeBytes,
		SHA256:            sha,
		R2ObjectKey:       key,
		IncludeInAIMemory: include,
	}, nil
}

func validateCVPatch(in cvPatchInput) (cvUpdate, error) {
	version, err := validateVersion(in.Version)
	if err != nil {
		return cvUpdate{}, err
	}
	out := cvUpdate{ExpectedVersion: version}
	if in.FileName.Set {
		if in.FileName.Value == nil {
			return cvUpdate{}, validationErr("file_name must be a string")
		}
		value, err := normalizeFileName(*in.FileName.Value)
		if err != nil {
			return cvUpdate{}, err
		}
		out.FileName = Optional[string]{Set: true, Value: &value}
	}
	if in.RoleTag.Set {
		value, err := normalizeNullableText("role_tag", in.RoleTag.Value, 100)
		if err != nil {
			return cvUpdate{}, err
		}
		out.RoleTag = Optional[string]{Set: true, Value: value}
	}
	if in.IncludeInAIMemory.Set {
		if in.IncludeInAIMemory.Value == nil {
			return cvUpdate{}, validationErr("include_in_ai_memory must be a boolean")
		}
		out.IncludeInAIMemory = in.IncludeInAIMemory
	}
	if !out.hasChanges() {
		return cvUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ saved jobs

type savedJobInput struct {
	JobKey      *int64          `json:"job_key"`
	JobSnapshot json.RawMessage `json:"job_snapshot"`
	Note        *string         `json:"note"`
}

type savedJobCreate struct {
	JobKey      int64
	JobSnapshot json.RawMessage
	Note        *string
}

type savedJobPatchInput struct {
	Version     *int                      `json:"version"`
	JobSnapshot Optional[json.RawMessage] `json:"job_snapshot"`
	Note        Optional[string]          `json:"note"`
}

type savedJobUpdate struct {
	ExpectedVersion *int
	JobSnapshot     Optional[json.RawMessage]
	Note            Optional[string]
}

func (u savedJobUpdate) hasChanges() bool { return u.JobSnapshot.Set || u.Note.Set }

func validateSavedJobInput(in savedJobInput) (savedJobCreate, error) {
	if in.JobKey == nil || *in.JobKey <= 0 {
		return savedJobCreate{}, validationErr("job_key is required and must be positive")
	}
	snapshot, err := normalizeJSONObject("job_snapshot", in.JobSnapshot, 16<<10)
	if err != nil {
		return savedJobCreate{}, err
	}
	note, err := normalizeNullableText("note", in.Note, 4000)
	if err != nil {
		return savedJobCreate{}, err
	}
	return savedJobCreate{JobKey: *in.JobKey, JobSnapshot: snapshot, Note: note}, nil
}

func validateSavedJobPatch(in savedJobPatchInput) (savedJobUpdate, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return savedJobUpdate{}, err
	}
	out := savedJobUpdate{ExpectedVersion: version}
	if in.JobSnapshot.Set {
		if in.JobSnapshot.Value == nil {
			return savedJobUpdate{}, validationErr("job_snapshot must be a JSON object")
		}
		snapshot, err := normalizeJSONObject("job_snapshot", *in.JobSnapshot.Value, 16<<10)
		if err != nil {
			return savedJobUpdate{}, err
		}
		out.JobSnapshot = Optional[json.RawMessage]{Set: true, Value: &snapshot}
	}
	if in.Note.Set {
		value, err := normalizeNullableText("note", in.Note.Value, 4000)
		if err != nil {
			return savedJobUpdate{}, err
		}
		out.Note = Optional[string]{Set: true, Value: value}
	}
	if !out.hasChanges() {
		return savedJobUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ applications

type applicationInput struct {
	JobKey           *int64          `json:"job_key"`
	JobSnapshot      json.RawMessage `json:"job_snapshot"`
	Stage            *string         `json:"stage"`
	TailoredResumeID *string         `json:"tailored_resume_id"`
	CoverLetterID    *string         `json:"cover_letter_id"`
	Note             *string         `json:"note"`
	AppliedAt        *string         `json:"applied_at"`
	NextFollowUpAt   *string         `json:"next_follow_up_at"`
}

type applicationCreate struct {
	JobKey           int64
	JobSnapshot      json.RawMessage
	Stage            string
	TailoredResumeID *string
	CoverLetterID    *string
	Note             *string
	AppliedAt        *time.Time
	NextFollowUpAt   *time.Time
}

type applicationPatchInput struct {
	Version          *int                      `json:"version"`
	JobSnapshot      Optional[json.RawMessage] `json:"job_snapshot"`
	Stage            Optional[string]          `json:"stage"`
	TailoredResumeID Optional[string]          `json:"tailored_resume_id"`
	CoverLetterID    Optional[string]          `json:"cover_letter_id"`
	Note             Optional[string]          `json:"note"`
	AppliedAt        Optional[string]          `json:"applied_at"`
	NextFollowUpAt   Optional[string]          `json:"next_follow_up_at"`
}

type applicationUpdate struct {
	ExpectedVersion  *int
	JobSnapshot      Optional[json.RawMessage]
	Stage            Optional[string]
	TailoredResumeID Optional[string]
	CoverLetterID    Optional[string]
	Note             Optional[string]
	AppliedAt        Optional[time.Time]
	NextFollowUpAt   Optional[time.Time]
}

func (u applicationUpdate) hasChanges() bool {
	return u.JobSnapshot.Set || u.Stage.Set || u.TailoredResumeID.Set ||
		u.CoverLetterID.Set || u.Note.Set || u.AppliedAt.Set || u.NextFollowUpAt.Set
}

func validateApplicationInput(in applicationInput) (applicationCreate, error) {
	if in.JobKey == nil || *in.JobKey <= 0 {
		return applicationCreate{}, validationErr("job_key is required and must be positive")
	}
	snapshot, err := normalizeJSONObject("job_snapshot", in.JobSnapshot, 16<<10)
	if err != nil {
		return applicationCreate{}, err
	}
	stage := "saved"
	if in.Stage != nil {
		value, err := normalizeText("stage", *in.Stage, 30)
		if err != nil {
			return applicationCreate{}, err
		}
		stage = strings.ToLower(value)
		if !stageValues[stage] {
			return applicationCreate{}, validationErr("stage is invalid")
		}
	}
	resumeID, err := normalizeUUIDPtr("tailored_resume_id", in.TailoredResumeID)
	if err != nil {
		return applicationCreate{}, err
	}
	coverID, err := normalizeUUIDPtr("cover_letter_id", in.CoverLetterID)
	if err != nil {
		return applicationCreate{}, err
	}
	note, err := normalizeNullableText("note", in.Note, 4000)
	if err != nil {
		return applicationCreate{}, err
	}
	appliedAt, err := validateTimestamp("applied_at", in.AppliedAt)
	if err != nil {
		return applicationCreate{}, err
	}
	followUp, err := validateTimestamp("next_follow_up_at", in.NextFollowUpAt)
	if err != nil {
		return applicationCreate{}, err
	}
	return applicationCreate{
		JobKey:           *in.JobKey,
		JobSnapshot:      snapshot,
		Stage:            stage,
		TailoredResumeID: resumeID,
		CoverLetterID:    coverID,
		Note:             note,
		AppliedAt:        appliedAt,
		NextFollowUpAt:   followUp,
	}, nil
}

func validateApplicationPatch(in applicationPatchInput) (applicationUpdate, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return applicationUpdate{}, err
	}
	out := applicationUpdate{ExpectedVersion: version}
	if in.JobSnapshot.Set {
		if in.JobSnapshot.Value == nil {
			return applicationUpdate{}, validationErr("job_snapshot must be a JSON object")
		}
		snapshot, err := normalizeJSONObject("job_snapshot", *in.JobSnapshot.Value, 16<<10)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.JobSnapshot = Optional[json.RawMessage]{Set: true, Value: &snapshot}
	}
	if in.Stage.Set {
		if in.Stage.Value == nil {
			return applicationUpdate{}, validationErr("stage must be a string")
		}
		value, err := normalizeText("stage", *in.Stage.Value, 30)
		if err != nil {
			return applicationUpdate{}, err
		}
		value = strings.ToLower(value)
		if !stageValues[value] {
			return applicationUpdate{}, validationErr("stage is invalid")
		}
		out.Stage = Optional[string]{Set: true, Value: &value}
	}
	if in.TailoredResumeID.Set {
		value, err := normalizeUUIDPtr("tailored_resume_id", in.TailoredResumeID.Value)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.TailoredResumeID = Optional[string]{Set: true, Value: value}
	}
	if in.CoverLetterID.Set {
		value, err := normalizeUUIDPtr("cover_letter_id", in.CoverLetterID.Value)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.CoverLetterID = Optional[string]{Set: true, Value: value}
	}
	if in.Note.Set {
		value, err := normalizeNullableText("note", in.Note.Value, 4000)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.Note = Optional[string]{Set: true, Value: value}
	}
	if in.AppliedAt.Set {
		value, err := validateTimestamp("applied_at", in.AppliedAt.Value)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.AppliedAt = Optional[time.Time]{Set: true, Value: value}
	}
	if in.NextFollowUpAt.Set {
		value, err := validateTimestamp("next_follow_up_at", in.NextFollowUpAt.Value)
		if err != nil {
			return applicationUpdate{}, err
		}
		out.NextFollowUpAt = Optional[time.Time]{Set: true, Value: value}
	}
	if !out.hasChanges() {
		return applicationUpdate{}, validationErr("no fields to update")
	}
	return out, nil
}

// ------------------------------------------------------------------ report

type reportInput struct {
	Reason string `json:"reason"`
}

func validateReportInput(in reportInput) (string, error) {
	reason, err := normalizeText("reason", in.Reason, 40)
	if err != nil {
		return "", err
	}
	if reason != "closed" {
		return "", validationErr("reason must be closed")
	}
	return reason, nil
}

// ------------------------------------------------------------------ cover letters

var coverLetterTones = map[string]bool{
	"professional": true,
	"friendly":     true,
	"concise":      true,
}

func normalizeNullableMultiline(field string, value *string, max int) (*string, error) {
	if value == nil {
		return nil, nil
	}
	trimmed, err := normalizeMultilineText(field, *value, max)
	if err != nil {
		return nil, err
	}
	if trimmed == "" {
		return nil, nil
	}
	return &trimmed, nil
}

func validateCoverLetterTone(raw *string) (string, error) {
	if raw == nil || strings.TrimSpace(*raw) == "" {
		return "professional", nil
	}
	value, err := normalizeText("tone", *raw, 30)
	if err != nil {
		return "", err
	}
	value = strings.ToLower(value)
	if !coverLetterTones[value] {
		return "", validationErr("tone is invalid")
	}
	return value, nil
}

type coverLetterInput struct {
	JobKey           *int64          `json:"job_key"`
	JobSnapshot      json.RawMessage `json:"job_snapshot"`
	CustomJD         *string         `json:"custom_jd"`
	TailoredResumeID *string         `json:"tailored_resume_id"`
	Title            *string         `json:"title"`
	Content          *string         `json:"content"`
	Tone             *string         `json:"tone"`
	Notes            *string         `json:"notes"`
	Instructions     *string         `json:"instructions"`
}

type coverLetterCreate struct {
	JobKey           *int64
	JobSnapshot      json.RawMessage
	CustomJD         *string
	TailoredResumeID *string
	Title            *string
	Content          string
	Tone             string
	Notes            *string
	Instructions     *string
	Claims           json.RawMessage
	FactCheck        json.RawMessage
	Model            *string
	GeneratedAt      *time.Time
}

func validateCoverLetterInput(in coverLetterInput, requireContent bool) (coverLetterCreate, error) {
	var jobKey *int64
	if in.JobKey != nil {
		if *in.JobKey <= 0 {
			return coverLetterCreate{}, validationErr("job_key must be positive")
		}
		value := *in.JobKey
		jobKey = &value
	}
	snapshot, err := normalizeJSONObject("job_snapshot", in.JobSnapshot, 16<<10)
	if err != nil {
		return coverLetterCreate{}, err
	}
	customJD, err := normalizeNullableMultiline("custom_jd", in.CustomJD, 20000)
	if err != nil {
		return coverLetterCreate{}, err
	}
	if jobKey == nil && string(snapshot) == "{}" && customJD == nil {
		return coverLetterCreate{}, validationErr("target job or job description is required")
	}
	resumeID, err := normalizeUUIDPtr("tailored_resume_id", in.TailoredResumeID)
	if err != nil {
		return coverLetterCreate{}, err
	}
	title, err := normalizeNullableText("title", in.Title, 160)
	if err != nil {
		return coverLetterCreate{}, err
	}
	tone, err := validateCoverLetterTone(in.Tone)
	if err != nil {
		return coverLetterCreate{}, err
	}
	notes, err := normalizeNullableMultiline("notes", in.Notes, 4000)
	if err != nil {
		return coverLetterCreate{}, err
	}
	instructions, err := normalizeNullableMultiline("instructions", in.Instructions, 4000)
	if err != nil {
		return coverLetterCreate{}, err
	}
	content := ""
	if in.Content != nil {
		content, err = normalizeMultilineText("content", *in.Content, 12000)
		if err != nil {
			return coverLetterCreate{}, err
		}
	}
	if requireContent && content == "" {
		return coverLetterCreate{}, validationErr("content is required")
	}
	return coverLetterCreate{
		JobKey:           jobKey,
		JobSnapshot:      snapshot,
		CustomJD:         customJD,
		TailoredResumeID: resumeID,
		Title:            title,
		Content:          content,
		Tone:             tone,
		Notes:            notes,
		Instructions:     instructions,
		Claims:           json.RawMessage(`[]`),
		FactCheck:        json.RawMessage(`{}`),
	}, nil
}

type coverLetterPatchInput struct {
	Version *int             `json:"version"`
	Title   Optional[string] `json:"title"`
	Content Optional[string] `json:"content"`
	Tone    Optional[string] `json:"tone"`
	Notes   Optional[string] `json:"notes"`
}

type coverLetterPatch struct {
	ExpectedVersion *int
	Title           Optional[string]
	Content         Optional[string]
	Tone            Optional[string]
	Notes           Optional[string]
}

func (p coverLetterPatch) hasChanges() bool {
	return p.Title.Set || p.Content.Set || p.Tone.Set || p.Notes.Set
}

func validateCoverLetterPatch(in coverLetterPatchInput) (coverLetterPatch, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return coverLetterPatch{}, err
	}
	out := coverLetterPatch{ExpectedVersion: version}
	if in.Title.Set {
		value, err := normalizeNullableText("title", in.Title.Value, 160)
		if err != nil {
			return coverLetterPatch{}, err
		}
		out.Title = Optional[string]{Set: true, Value: value}
	}
	if in.Content.Set {
		if in.Content.Value == nil {
			return coverLetterPatch{}, validationErr("content must be a string")
		}
		value, err := normalizeMultilineText("content", *in.Content.Value, 12000)
		if err != nil {
			return coverLetterPatch{}, err
		}
		out.Content = Optional[string]{Set: true, Value: &value}
	}
	if in.Tone.Set {
		if in.Tone.Value == nil {
			return coverLetterPatch{}, validationErr("tone must be a string")
		}
		value, err := validateCoverLetterTone(in.Tone.Value)
		if err != nil {
			return coverLetterPatch{}, err
		}
		out.Tone = Optional[string]{Set: true, Value: &value}
	}
	if in.Notes.Set {
		value, err := normalizeNullableMultiline("notes", in.Notes.Value, 4000)
		if err != nil {
			return coverLetterPatch{}, err
		}
		out.Notes = Optional[string]{Set: true, Value: value}
	}
	if !out.hasChanges() {
		return coverLetterPatch{}, validationErr("no fields to update")
	}
	return out, nil
}

type coverLetterRegenerateInput struct {
	Version      *int    `json:"version"`
	Instructions string  `json:"instructions"`
	Tone         *string `json:"tone"`
	Notes        *string `json:"notes"`
}

type coverLetterRegenerate struct {
	ExpectedVersion *int
	Instructions    string
	Tone            Optional[string]
	Notes           Optional[string]
}

func validateCoverLetterRegenerate(in coverLetterRegenerateInput) (coverLetterRegenerate, error) {
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return coverLetterRegenerate{}, err
	}
	instructions, err := normalizeMultilineText("instructions", in.Instructions, 4000)
	if err != nil {
		return coverLetterRegenerate{}, err
	}
	if instructions == "" {
		return coverLetterRegenerate{}, validationErr("instructions is required")
	}
	out := coverLetterRegenerate{ExpectedVersion: version, Instructions: instructions}
	if in.Tone != nil {
		tone, err := validateCoverLetterTone(in.Tone)
		if err != nil {
			return coverLetterRegenerate{}, err
		}
		out.Tone = Optional[string]{Set: true, Value: &tone}
	}
	if in.Notes != nil {
		notes, err := normalizeNullableMultiline("notes", in.Notes, 4000)
		if err != nil {
			return coverLetterRegenerate{}, err
		}
		out.Notes = Optional[string]{Set: true, Value: notes}
	}
	return out, nil
}

type coverLetterRestoreInput struct {
	Version *int `json:"version"`
}

func validateCoverLetterRestore(in coverLetterRestoreInput) (int, error) {
	if in.Version == nil || *in.Version < 1 {
		return 0, validationErr("version is required and must be >= 1")
	}
	return *in.Version, nil
}

type coverLetterApproveInput struct {
	Version *int `json:"version"`
}

func validateCoverLetterApprove(in coverLetterApproveInput) (*int, error) {
	return validateOptionalVersion(in.Version)
}

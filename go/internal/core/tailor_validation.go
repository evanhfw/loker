package core

import (
	"bytes"
	"encoding/json"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	maxTailoredJDChars       = 20_000
	maxTailoredSnapshotBytes = 32 << 10
	maxTailoredContentBytes  = 128 << 10
)

func normalizeMultilineText(field string, raw string, max int) (string, error) {
	raw = strings.ReplaceAll(raw, "\r\n", "\n")
	raw = strings.ReplaceAll(raw, "\r", "\n")
	value := strings.TrimSpace(raw)
	if !utf8.ValidString(value) {
		return "", validationErr(field + " is not valid UTF-8")
	}
	if utf8.RuneCountInString(value) > max {
		return "", validationErr(field + " is too long")
	}
	for _, r := range value {
		if r == '\n' || r == '\t' {
			continue
		}
		if unicode.IsControl(r) {
			return "", validationErr(field + " contains control characters")
		}
	}
	return value, nil
}

type tailoredResumePlanInput struct {
	JobKey      *int64          `json:"job_key"`
	JobSnapshot json.RawMessage `json:"job_snapshot"`
	CustomJD    *string         `json:"custom_jd"`
	TargetTitle *string         `json:"target_title"`
}

type tailoredResumePlanValues struct {
	JobKey      *int64
	JobSnapshot []byte
	CustomJD    *string
	TargetTitle *string
}

func validateTailoredResumePlanInput(in tailoredResumePlanInput) (tailoredResumePlanValues, error) {
	out := tailoredResumePlanValues{}
	if in.JobKey != nil {
		if *in.JobKey <= 0 {
			return out, validationErr("job_key must be positive")
		}
		key := *in.JobKey
		out.JobKey = &key
	}
	snapshot, err := normalizeJSONObject("job_snapshot", in.JobSnapshot, maxTailoredSnapshotBytes)
	if err != nil {
		return out, err
	}
	out.JobSnapshot = snapshot
	if in.CustomJD != nil {
		jd, err := normalizeMultilineText("custom_jd", *in.CustomJD, maxTailoredJDChars)
		if err != nil {
			return out, err
		}
		if jd != "" {
			out.CustomJD = &jd
		}
	}
	if out.JobKey == nil && out.CustomJD == nil {
		return out, validationErr("job_key or custom_jd is required")
	}
	if out.TargetTitle, err = normalizeNullableText("target_title", in.TargetTitle, 200); err != nil {
		return out, err
	}
	return out, nil
}

type tailoredResumePlanApproveInput struct {
	Version         *int     `json:"version"`
	SelectedFactIDs []string `json:"selected_fact_ids"`
	Notes           *string  `json:"notes"`
}

type tailoredResumePlanApproveValues struct {
	Version      *int
	SelectedIDs  []string
	Notes        *string
	HasSelection bool
}

func validateTailoredResumePlanApprove(in tailoredResumePlanApproveInput) (tailoredResumePlanApproveValues, error) {
	out := tailoredResumePlanApproveValues{}
	version, err := validateOptionalVersion(in.Version)
	if err != nil {
		return out, err
	}
	out.Version = version
	if in.SelectedFactIDs != nil {
		if len(in.SelectedFactIDs) > 200 {
			return out, validationErr("selected_fact_ids has too many items")
		}
		seen := make(map[string]bool, len(in.SelectedFactIDs))
		for _, raw := range in.SelectedFactIDs {
			id, err := normalizeUUIDPtr("selected_fact_ids", &raw)
			if err != nil || id == nil {
				return out, validationErr("selected_fact_ids must contain UUIDs")
			}
			if !seen[*id] {
				seen[*id] = true
				out.SelectedIDs = append(out.SelectedIDs, *id)
			}
		}
		out.HasSelection = true
	}
	if in.Notes != nil {
		notes, err := normalizeMultilineText("notes", *in.Notes, 1000)
		if err != nil {
			return out, err
		}
		if notes != "" {
			out.Notes = &notes
		}
	}
	return out, nil
}

type tailoredResumePatchInput struct {
	Version     *int             `json:"version"`
	Content     json.RawMessage  `json:"content"`
	TargetTitle Optional[string] `json:"target_title"`
}

type tailoredResumePatchValues struct {
	Version     int
	Content     json.RawMessage
	TargetTitle Optional[string]
}

func validateTailoredResumePatch(in tailoredResumePatchInput) (tailoredResumePatchValues, error) {
	version, err := validateVersion(in.Version)
	if err != nil {
		return tailoredResumePatchValues{}, err
	}
	trimmed := bytes.TrimSpace(in.Content)
	if len(trimmed) == 0 || bytes.Equal(trimmed, []byte("null")) {
		return tailoredResumePatchValues{}, validationErr("content is required")
	}
	content, err := normalizeJSONObject("content", in.Content, maxTailoredContentBytes)
	if err != nil {
		return tailoredResumePatchValues{}, err
	}
	var title Optional[string]
	if in.TargetTitle.Set {
		value, err := normalizeNullableText("target_title", in.TargetTitle.Value, 200)
		if err != nil {
			return tailoredResumePatchValues{}, err
		}
		title = Optional[string]{Set: true, Value: value}
	}
	return tailoredResumePatchValues{Version: version, Content: content, TargetTitle: title}, nil
}

type tailoredResumeApproveInput struct {
	Version             *int  `json:"version"`
	AcknowledgeWarnings *bool `json:"acknowledge_warnings"`
}

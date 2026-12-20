package core

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestValidateTailoredResumePlanInput(t *testing.T) {
	snapshot := json.RawMessage(`{"title":"Data Analyst","skill_tags":["SQL"]}`)
	jd := "Line one\nLine two\twith tab"
	in := tailoredResumePlanInput{
		JobKey:      new(int64(42)),
		JobSnapshot: snapshot,
		CustomJD:    &jd,
		TargetTitle: new(" Senior Data Analyst "),
	}
	values, err := validateTailoredResumePlanInput(in)
	if err != nil {
		t.Fatalf("valid plan input rejected: %v", err)
	}
	if values.JobKey == nil || *values.JobKey != 42 || values.CustomJD == nil ||
		*values.CustomJD != jd || values.TargetTitle == nil || *values.TargetTitle != "Senior Data Analyst" {
		t.Fatalf("unexpected normalized plan input: %+v", values)
	}
	empty := tailoredResumePlanInput{}
	bare, _ := validateTailoredResumePlanInput(empty)
	if bare.JobKey != nil || bare.CustomJD != nil || string(bare.JobSnapshot) != "{}" {
		t.Fatalf("unexpected empty snapshot handling: %+v", bare)
	}
	if _, err := validateTailoredResumePlanInput(empty); err == nil {
		t.Fatal("expected job_key or custom_jd requirement")
	}
	if _, err := validateTailoredResumePlanInput(tailoredResumePlanInput{JobKey: new(int64(0))}); err == nil {
		t.Fatal("expected non-positive job_key rejection")
	}
	control := "bad\x01jd"
	if _, err := validateTailoredResumePlanInput(tailoredResumePlanInput{CustomJD: &control}); err == nil {
		t.Fatal("expected control character rejection")
	}
	tooLong := strings.Repeat("a", maxTailoredJDChars+1)
	if _, err := validateTailoredResumePlanInput(tailoredResumePlanInput{CustomJD: &tooLong}); err == nil {
		t.Fatal("expected oversized JD rejection")
	}
	badSnapshot := json.RawMessage(`["not","object"]`)
	if _, err := validateTailoredResumePlanInput(tailoredResumePlanInput{JobSnapshot: badSnapshot}); err == nil {
		t.Fatal("expected object-only job_snapshot")
	}
}

func TestValidateTailoredResumePlanApproveInput(t *testing.T) {
	id := "11111111-1111-4111-8111-111111111111"
	notes := "Prioritize analytics impact"
	values, err := validateTailoredResumePlanApprove(tailoredResumePlanApproveInput{
		SelectedFactIDs: []string{strings.ToUpper(id), id},
		Notes:           &notes,
	})
	if err != nil {
		t.Fatalf("valid plan approve rejected: %v", err)
	}
	if !values.HasSelection || len(values.SelectedIDs) != 1 || values.SelectedIDs[0] != id {
		t.Fatalf("unexpected normalized selection: %+v", values)
	}
	if values.Notes == nil || *values.Notes != notes {
		t.Fatalf("notes mismatch: %+v", values)
	}
	if _, err := validateTailoredResumePlanApprove(tailoredResumePlanApproveInput{
		SelectedFactIDs: []string{"not-a-uuid"},
	}); err == nil {
		t.Fatal("expected invalid fact UUID rejection")
	}
	noSelection, err := validateTailoredResumePlanApprove(tailoredResumePlanApproveInput{})
	if err != nil || noSelection.HasSelection {
		t.Fatalf("empty approve body should keep stored plan: %+v %v", noSelection, err)
	}
}

func TestValidateTailoredResumePatchInput(t *testing.T) {
	content := json.RawMessage(`{"header":{},"sections":[]}`)
	version := 2
	title := "New Title"
	values, err := validateTailoredResumePatch(tailoredResumePatchInput{
		Version:     &version,
		Content:     content,
		TargetTitle: Optional[string]{Set: true, Value: &title},
	})
	if err != nil {
		t.Fatalf("valid patch rejected: %v", err)
	}
	if values.Version != 2 || !values.TargetTitle.Set || values.TargetTitle.Value == nil ||
		*values.TargetTitle.Value != "New Title" || string(values.Content) != string(content) {
		t.Fatalf("unexpected patch values: %+v", values)
	}
	if _, err := validateTailoredResumePatch(tailoredResumePatchInput{
		Version: &version,
		Content: json.RawMessage(`[]`),
	}); err == nil {
		t.Fatal("expected array content rejection")
	}
	if _, err := validateTailoredResumePatch(tailoredResumePatchInput{
		Content: content,
	}); err == nil {
		t.Fatal("expected required version")
	}
	rawBig := json.RawMessage(`{"x":"` + strings.Repeat("a", maxTailoredContentBytes) + `"}`)
	if _, err := validateTailoredResumePatch(tailoredResumePatchInput{
		Version: &version,
		Content: rawBig,
	}); err == nil {
		t.Fatal("expected oversized content rejection")
	}
}

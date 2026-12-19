package aiclient

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
)

const maxAIJSONBytes = 1 << 20
const maxAIPDFBytes = 4 << 20

// APIError is a safe failure returned by the AI service (code/status only).
type APIError struct {
	StatusCode int
	Code       string
	FactCheck  json.RawMessage
}

func (e *APIError) Error() string { return e.Code }

// CoverLetterJob is the selected target job/JD sent to the AI service.
type CoverLetterJob struct {
	JobKey      *int64   `json:"job_key,omitempty"`
	Title       string   `json:"title,omitempty"`
	Company     string   `json:"company,omitempty"`
	Location    string   `json:"location,omitempty"`
	Summary     string   `json:"summary,omitempty"`
	Description string   `json:"description,omitempty"`
	Skills      []string `json:"skills,omitempty"`
}

// CoverLetterFact is one approved fact-bank item.
type CoverLetterFact struct {
	ID           string   `json:"id"`
	Kind         string   `json:"kind"`
	Title        *string  `json:"title,omitempty"`
	Organization *string  `json:"organization,omitempty"`
	Location     *string  `json:"location,omitempty"`
	StartDate    *string  `json:"start_date,omitempty"`
	EndDate      *string  `json:"end_date,omitempty"`
	IsCurrent    bool     `json:"is_current"`
	Bullets      []string `json:"bullets"`
	Skills       []string `json:"skills"`
	Verified     bool     `json:"verified"`
}

// CoverLetterProfile is the minimal profile context used for signature/name.
type CoverLetterProfile struct {
	FullName        *string  `json:"full_name,omitempty"`
	Headline        *string  `json:"headline,omitempty"`
	Summary         *string  `json:"summary,omitempty"`
	Skills          []string `json:"skills,omitempty"`
	YearsExperience *int     `json:"years_experience,omitempty"`
}

// CoverLetterClaim maps an exact letter sentence to approved fact IDs.
type CoverLetterClaim struct {
	Text    string   `json:"text"`
	FactIDs []string `json:"fact_ids"`
}

// CoverLetterFlaggedClaim is one unsupported sentence/claim.
type CoverLetterFlaggedClaim struct {
	Text    string   `json:"text"`
	Reason  string   `json:"reason"`
	FactIDs []string `json:"fact_ids"`
}

// CoverLetterFactCheck is the deterministic verifier result.
type CoverLetterFactCheck struct {
	OK            bool                      `json:"ok"`
	CheckedFacts  int                       `json:"checked_facts"`
	FlaggedClaims []CoverLetterFlaggedClaim `json:"flagged_claims"`
	Claims        []CoverLetterClaim        `json:"claims"`
}

// CoverLetterUsage records provider token/cost accounting.
type CoverLetterUsage struct {
	InputTokens  int     `json:"input_tokens"`
	OutputTokens int     `json:"output_tokens"`
	CostUSD      float64 `json:"cost_usd"`
}

// CoverLetterGenerateRequest is POST /api/v1/ai/cover-letters/generate.
type CoverLetterGenerateRequest struct {
	UserID          string             `json:"user_id"`
	Job             CoverLetterJob     `json:"job"`
	JDText          string             `json:"jd_text,omitempty"`
	Facts           []CoverLetterFact  `json:"facts"`
	Profile         CoverLetterProfile `json:"profile"`
	Notes           string             `json:"notes,omitempty"`
	Tone            string             `json:"tone,omitempty"`
	Instructions    string             `json:"instructions,omitempty"`
	PreviousContent string             `json:"previous_content,omitempty"`
	Title           string             `json:"title,omitempty"`
}

// CoverLetterDraft is the successful generation response.
type CoverLetterDraft struct {
	Title     string               `json:"title"`
	Content   string               `json:"content"`
	Tone      string               `json:"tone"`
	Claims    []CoverLetterClaim   `json:"claims"`
	FactCheck CoverLetterFactCheck `json:"fact_check"`
	Model     string               `json:"model"`
	Usage     CoverLetterUsage     `json:"usage"`
}

// CoverLetterVerifyRequest is POST /api/v1/ai/cover-letters/verify.
type CoverLetterVerifyRequest struct {
	Facts   []CoverLetterFact  `json:"facts"`
	Job     CoverLetterJob     `json:"job"`
	Profile CoverLetterProfile `json:"profile"`
	Content string             `json:"content"`
	Claims  []CoverLetterClaim `json:"claims"`
}

// CoverLetterVerifyResponse is the verifier response.
type CoverLetterVerifyResponse struct {
	FactCheck CoverLetterFactCheck `json:"fact_check"`
	Claims    []CoverLetterClaim   `json:"claims"`
}

// CoverLetterPDFRequest is POST /api/v1/ai/cover-letters/pdf.
type CoverLetterPDFRequest struct {
	Title   string `json:"title"`
	Content string `json:"content"`
}

func (c *Client) postJSON(
	ctx context.Context,
	path string,
	payload any,
	accept string,
	maxBytes int64,
) ([]byte, error) {
	raw, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.baseURL+path, bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", accept)
	resp, err := c.docHTTP.Do(req)
	if err != nil {
		return nil, &APIError{StatusCode: http.StatusServiceUnavailable, Code: "llm_unavailable"}
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return nil, decodeAPIError(resp)
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxBytes+1))
	if err != nil {
		return nil, &APIError{StatusCode: http.StatusServiceUnavailable, Code: "llm_unavailable"}
	}
	if int64(len(body)) > maxBytes {
		return nil, &APIError{StatusCode: http.StatusBadGateway, Code: "invalid_model_output"}
	}
	return body, nil
}

func decodeAPIError(resp *http.Response) error {
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 256<<10))
	var payload struct {
		Error     string          `json:"error"`
		FactCheck json.RawMessage `json:"fact_check"`
	}
	_ = json.Unmarshal(body, &payload)
	code := payload.Error
	if code == "" {
		code = "ai_error"
	}
	var factCheck json.RawMessage
	if len(bytes.TrimSpace(payload.FactCheck)) > 0 && string(bytes.TrimSpace(payload.FactCheck)) != "null" {
		factCheck = payload.FactCheck
	}
	return &APIError{StatusCode: resp.StatusCode, Code: code, FactCheck: factCheck}
}

// GenerateCoverLetter calls the Python LangGraph cover letter endpoint.
func (c *Client) GenerateCoverLetter(
	ctx context.Context,
	req CoverLetterGenerateRequest,
) (CoverLetterDraft, error) {
	var draft CoverLetterDraft
	body, err := c.postJSON(
		ctx,
		"/api/v1/ai/cover-letters/generate",
		req,
		"application/json",
		maxAIJSONBytes,
	)
	if err != nil {
		return CoverLetterDraft{}, err
	}
	if err := json.Unmarshal(body, &draft); err != nil {
		return CoverLetterDraft{}, &APIError{StatusCode: http.StatusBadGateway, Code: "invalid_model_output"}
	}
	return draft, nil
}

// VerifyCoverLetter calls the deterministic fact verifier endpoint.
func (c *Client) VerifyCoverLetter(
	ctx context.Context,
	req CoverLetterVerifyRequest,
) (CoverLetterVerifyResponse, error) {
	var out CoverLetterVerifyResponse
	body, err := c.postJSON(
		ctx,
		"/api/v1/ai/cover-letters/verify",
		req,
		"application/json",
		maxAIJSONBytes,
	)
	if err != nil {
		return CoverLetterVerifyResponse{}, err
	}
	if err := json.Unmarshal(body, &out); err != nil {
		return CoverLetterVerifyResponse{}, &APIError{StatusCode: http.StatusBadGateway, Code: "invalid_model_output"}
	}
	return out, nil
}

// RenderCoverLetterPDF calls the shared selectable-text PDF renderer.
func (c *Client) RenderCoverLetterPDF(
	ctx context.Context,
	req CoverLetterPDFRequest,
) ([]byte, error) {
	body, err := c.postJSON(
		ctx,
		"/api/v1/ai/cover-letters/pdf",
		req,
		"application/pdf",
		maxAIPDFBytes,
	)
	if err != nil {
		return nil, err
	}
	if !bytes.HasPrefix(body, []byte("%PDF-")) {
		return nil, &APIError{StatusCode: http.StatusBadGateway, Code: "invalid_model_output"}
	}
	return body, nil
}

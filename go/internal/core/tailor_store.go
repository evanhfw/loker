package core

import (
	"context"
	"database/sql"
	"errors"
	"time"
)

type tailoredResumeCreate struct {
	JobKey      *int64
	JobSnapshot []byte
	CustomJD    *string
	TargetTitle *string
	Plan        []byte
}

const nowUTCQuery = `now()`

func (s *Store) classifyTailoredResumeMiss(ctx context.Context, q queryer, userID, id string, expectedVersion *int) error {
	var version int
	err := q.QueryRowContext(ctx,
		`SELECT version FROM app.tailored_resume WHERE id = $1::uuid AND user_id = $2::uuid`,
		id, userID).Scan(&version)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	if expectedVersion != nil && version != *expectedVersion {
		return ErrVersionConflict
	}
	return ErrInvalidState
}

// CreateTailoredResume persists a planned draft linked to a job/JD.
func (s *Store) CreateTailoredResume(ctx context.Context, userID string, in tailoredResumeCreate) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		INSERT INTO app.tailored_resume (
			user_id, job_key, job_snapshot, custom_jd, target_title,
			plan, content, fact_check, status
		)
		VALUES ($1::uuid, $2, $3::jsonb, $4, $5, $6::jsonb, '{}'::jsonb, '{}'::jsonb, 'draft')
		RETURNING `+tailoredResumeColumns,
		userID, nullableInt64(in.JobKey), string(in.JobSnapshot),
		nullableString(in.CustomJD), nullableString(in.TargetTitle), string(in.Plan))
	return scanTailoredResume(row)
}

// TailoredResumeQuota counts rows created in the rolling window and returns the
// oldest timestamp for Retry-After calculations.
func (s *Store) TailoredResumeQuota(ctx context.Context, userID string, since time.Time) (int, *time.Time, error) {
	var (
		count  int
		oldest sql.NullTime
	)
	err := s.db.QueryRowContext(ctx, `
		SELECT count(*), min(created_at)
		FROM app.tailored_resume
		WHERE user_id = $1::uuid AND created_at >= $2`,
		userID, since.UTC()).Scan(&count, &oldest)
	if err != nil {
		return 0, nil, err
	}
	return count, timePtr(oldest), nil
}

// ListVerifiedFacts returns every active approved fact for the user.
func (s *Store) ListVerifiedFacts(ctx context.Context, userID string) ([]Fact, error) {
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+factColumns+`
		FROM app.fact_bank_item
		WHERE user_id = $1::uuid AND verified AND deleted_at IS NULL
		ORDER BY created_at ASC, id ASC`, userID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	facts := make([]Fact, 0)
	for rows.Next() {
		fact, err := scanFact(rows)
		if err != nil {
			return nil, err
		}
		facts = append(facts, fact)
	}
	return facts, rows.Err()
}

// ListTailoredResumes lists non-discarded resumes, newest first.
func (s *Store) ListTailoredResumes(ctx context.Context, userID string, limit, offset int) ([]TailoredResume, int, error) {
	var total int
	if err := s.db.QueryRowContext(ctx, `
		SELECT count(*) FROM app.tailored_resume
		WHERE user_id = $1::uuid AND status <> 'discarded'`, userID).Scan(&total); err != nil {
		return nil, 0, err
	}
	rows, err := s.db.QueryContext(ctx, `
		SELECT `+tailoredResumeColumns+`
		FROM app.tailored_resume
		WHERE user_id = $1::uuid AND status <> 'discarded'
		ORDER BY updated_at DESC, id DESC
		LIMIT $2 OFFSET $3`, userID, limit, offset)
	if err != nil {
		return nil, 0, err
	}
	defer rows.Close()
	out := make([]TailoredResume, 0)
	for rows.Next() {
		item, err := scanTailoredResume(rows)
		if err != nil {
			return nil, 0, err
		}
		out = append(out, item)
	}
	return out, total, rows.Err()
}

// GetTailoredResume returns one owned non-discarded resume.
func (s *Store) GetTailoredResume(ctx context.Context, userID, id string) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		SELECT `+tailoredResumeColumns+`
		FROM app.tailored_resume
		WHERE id = $1::uuid AND user_id = $2::uuid AND status <> 'discarded'`,
		id, userID)
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, ErrNotFound
	}
	return resume, err
}

// ApproveTailoredResumePlan stores an approved plan plus the verified draft.
func (s *Store) ApproveTailoredResumePlan(
	ctx context.Context,
	userID, id string,
	expectedVersion *int,
	plan, content, factCheck []byte,
) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		UPDATE app.tailored_resume
		SET plan = $1::jsonb,
		    plan_approved_at = `+nowUTCQuery+`,
		    content = $2::jsonb,
		    fact_check = $3::jsonb,
		    version = version + 1,
		    updated_at = now()
		WHERE id = $4::uuid
		  AND user_id = $5::uuid
		  AND status = 'draft'
		  AND plan_approved_at IS NULL
		  AND ($6::int IS NULL OR version = $6::int)
		RETURNING `+tailoredResumeColumns,
		string(plan), string(content), string(factCheck), id, userID, nullableVersion(expectedVersion))
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, s.classifyTailoredResumeMiss(ctx, s.db, userID, id, expectedVersion)
	}
	return resume, err
}

// UpdateTailoredResume edits content and re-runs verification results; an
// already-approved resume returns to draft so export requires re-approval.
func (s *Store) UpdateTailoredResume(
	ctx context.Context,
	userID, id string,
	expectedVersion int,
	content, factCheck []byte,
	targetTitle Optional[string],
) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		UPDATE app.tailored_resume
		SET content = $1::jsonb,
		    fact_check = $2::jsonb,
		    target_title = CASE WHEN $3::boolean THEN $4::text ELSE target_title END,
		    status = CASE WHEN status = 'approved' THEN 'draft' ELSE status END,
		    approved_at = CASE WHEN status = 'approved' THEN NULL ELSE approved_at END,
		    share_revoked_at = CASE
		      WHEN status = 'approved' AND share_token_hash IS NOT NULL THEN now()
		      ELSE share_revoked_at END,
		    version = version + 1,
		    updated_at = now()
		WHERE id = $5::uuid
		  AND user_id = $6::uuid
		  AND version = $7::int
		  AND status IN ('draft', 'approved')
		RETURNING `+tailoredResumeColumns,
		string(content), string(factCheck), targetTitle.Set,
		nullableString(targetTitle.Value), id, userID, expectedVersion)
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		v := expectedVersion
		return TailoredResume{}, s.classifyTailoredResumeMiss(ctx, s.db, userID, id, &v)
	}
	return resume, err
}

// ApproveTailoredResume marks a verified draft approved for export.
func (s *Store) ApproveTailoredResume(ctx context.Context, userID, id string, expectedVersion *int) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		UPDATE app.tailored_resume
		SET status = 'approved',
		    approved_at = now(),
		    version = version + 1,
		    updated_at = now()
		WHERE id = $1::uuid
		  AND user_id = $2::uuid
		  AND status = 'draft'
		  AND plan_approved_at IS NOT NULL
		  AND fact_check->>'status' IN ('passed', 'warning')
		  AND ($3::int IS NULL OR version = $3::int)
		RETURNING `+tailoredResumeColumns,
		id, userID, nullableVersion(expectedVersion))
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, s.classifyTailoredResumeMiss(ctx, s.db, userID, id, expectedVersion)
	}
	return resume, err
}

// DiscardTailoredResume hides a draft or approved resume before export.
func (s *Store) DiscardTailoredResume(ctx context.Context, userID, id string, expectedVersion *int) error {
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.tailored_resume
		SET status = 'discarded',
		    discarded_at = now(),
		    share_revoked_at = CASE
		      WHEN share_token_hash IS NOT NULL THEN now() ELSE share_revoked_at END,
		    version = version + 1,
		    updated_at = now()
		WHERE id = $1::uuid
		  AND user_id = $2::uuid
		  AND status IN ('draft', 'approved')
		  AND ($3::int IS NULL OR version = $3::int)`,
		id, userID, nullableVersion(expectedVersion))
	if err != nil {
		return err
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return s.classifyTailoredResumeMiss(ctx, s.db, userID, id, expectedVersion)
	}
	return nil
}

// MarkTailoredResumeExported stamps the first export after approval.
func (s *Store) MarkTailoredResumeExported(ctx context.Context, userID, id string) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		UPDATE app.tailored_resume
		SET status = 'exported',
		    exported_at = COALESCE(exported_at, now()),
		    version = version + 1,
		    updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status = 'approved'
		RETURNING `+tailoredResumeColumns,
		id, userID)
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, ErrInvalidState
	}
	return resume, err
}

// SetTailoredResumeShare stores only the SHA-256 hash of a new share token.
func (s *Store) SetTailoredResumeShare(ctx context.Context, userID, id, tokenHash string) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		UPDATE app.tailored_resume
		SET share_token_hash = $1,
		    shared_at = now(),
		    share_revoked_at = NULL,
		    updated_at = now()
		WHERE id = $2::uuid
		  AND user_id = $3::uuid
		  AND status IN ('approved', 'exported')
		RETURNING `+tailoredResumeColumns,
		tokenHash, id, userID)
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, ErrInvalidState
	}
	return resume, err
}

// RevokeTailoredResumeShare makes any previous share token unusable.
func (s *Store) RevokeTailoredResumeShare(ctx context.Context, userID, id string) error {
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.tailored_resume
		SET share_revoked_at = now(),
		    updated_at = now()
		WHERE id = $1::uuid AND user_id = $2::uuid AND status <> 'discarded'`,
		id, userID)
	if err != nil {
		return err
	}
	affected, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if affected == 0 {
		return ErrNotFound
	}
	return nil
}

// GetSharedTailoredResume looks up an active approved share by token hash.
func (s *Store) GetSharedTailoredResume(ctx context.Context, tokenHash string) (TailoredResume, error) {
	row := s.db.QueryRowContext(ctx, `
		SELECT `+tailoredResumeColumns+`
		FROM app.tailored_resume
		WHERE share_token_hash = $1
		  AND share_revoked_at IS NULL
		  AND status IN ('approved', 'exported')
		  AND EXISTS (
		    SELECT 1 FROM app.users u
		    WHERE u.id = app.tailored_resume.user_id
		      AND u.status = 'active'
		      AND u.deleted_at IS NULL
		  )`, tokenHash)
	resume, err := scanTailoredResume(row)
	if errors.Is(err, sql.ErrNoRows) {
		return TailoredResume{}, ErrNotFound
	}
	return resume, err
}

// TailoredResumeQuotaRemaining is a small helper for tests/headers.
func TailoredResumeQuotaRemaining(limit, used int) int {
	if used >= limit {
		return 0
	}
	return limit - used
}

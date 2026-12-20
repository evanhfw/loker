package auth

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"
)

var (
	// ErrNotFound means a token or row does not exist, is expired, or is revoked.
	ErrNotFound = errors.New("not found")
	// ErrInactive means the account cannot sign in (disabled/pending deletion).
	ErrInactive = errors.New("account inactive")
	// ErrConflict means an OAuth identity conflicts with an existing account link.
	ErrConflict = errors.New("identity conflict")
)

// User is the public account record returned to authenticated callers.
type User struct {
	ID            string    `json:"id"`
	Email         string    `json:"email"`
	DisplayName   string    `json:"display_name,omitempty"`
	AvatarURL     string    `json:"avatar_url,omitempty"`
	Locale        string    `json:"locale"`
	EmailVerified bool      `json:"email_verified"`
	Status        string    `json:"-"`
	GoogleSub     string    `json:"-"`
	CreatedAt     time.Time `json:"created_at"`
}

// Session is a persisted server-side session.
type Session struct {
	ID        string
	UserID    string
	ExpiresAt time.Time
}

// Store is the persistence boundary for auth.
type Store interface {
	FindOrCreateUserByEmail(ctx context.Context, email string) (User, error)
	UpsertGoogleUser(ctx context.Context, identity GoogleIdentity) (User, error)
	CreateMagicLink(ctx context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string) error
	ConsumeMagicLink(ctx context.Context, tokenHash string, now time.Time) (User, error)
	CreateSession(ctx context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string, now time.Time) error
	SessionByTokenHash(ctx context.Context, tokenHash string, now time.Time) (User, Session, error)
	RotateSession(ctx context.Context, oldTokenHash, newTokenHash string, now time.Time) (User, Session, error)
	RevokeSession(ctx context.Context, tokenHash string, now time.Time) error
	RevokeAllSessions(ctx context.Context, userID string, now time.Time) (int64, error)
	RequestAccountDeletion(ctx context.Context, userID string, now time.Time) error
}

const userColumns = `
	id::text, email, email_verified_at, display_name, avatar_url,
	locale, status, COALESCE(google_sub, ''), created_at`

type rowScanner interface {
	Scan(dest ...any) error
}

func scanUser(row rowScanner) (User, error) {
	var (
		u          User
		verifiedAt sql.NullTime
		display    sql.NullString
		avatar     sql.NullString
	)
	err := row.Scan(
		&u.ID, &u.Email, &verifiedAt, &display, &avatar,
		&u.Locale, &u.Status, &u.GoogleSub, &u.CreatedAt,
	)
	if err != nil {
		return User{}, err
	}
	u.EmailVerified = verifiedAt.Valid
	u.DisplayName = display.String
	u.AvatarURL = avatar.String
	return u, nil
}

type queryer interface {
	QueryRowContext(ctx context.Context, query string, args ...any) *sql.Row
}

// PostgresStore implements Store on the app schema.
type PostgresStore struct {
	db *sql.DB
}

// NewPostgresStore wraps db.
func NewPostgresStore(db *sql.DB) *PostgresStore {
	return &PostgresStore{db: db}
}

func userByEmail(ctx context.Context, q queryer, email string) (User, error) {
	u, err := scanUser(q.QueryRowContext(ctx,
		`SELECT `+userColumns+` FROM app.users WHERE lower(email) = $1`, email))
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, ErrNotFound
	}
	return u, err
}

func userByID(ctx context.Context, q queryer, id string) (User, error) {
	u, err := scanUser(q.QueryRowContext(ctx,
		`SELECT `+userColumns+` FROM app.users WHERE id = $1::uuid`, id))
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, ErrNotFound
	}
	return u, err
}

func userByGoogleSub(ctx context.Context, q queryer, sub string) (User, error) {
	u, err := scanUser(q.QueryRowContext(ctx,
		`SELECT `+userColumns+` FROM app.users WHERE google_sub = $1`, sub))
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, ErrNotFound
	}
	return u, err
}

func activeUser(u User) error {
	if u.Status != "active" {
		return ErrInactive
	}
	return nil
}

func (s *PostgresStore) FindOrCreateUserByEmail(ctx context.Context, email string) (User, error) {
	if u, err := userByEmail(ctx, s.db, email); err == nil {
		return u, nil
	} else if !errors.Is(err, ErrNotFound) {
		return User{}, err
	}
	u, err := scanUser(s.db.QueryRowContext(ctx,
		`INSERT INTO app.users (email) VALUES ($1)
		 ON CONFLICT DO NOTHING
		 RETURNING `+userColumns, email))
	if err == nil {
		return u, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return User{}, fmt.Errorf("insert user: %w", err)
	}
	return userByEmail(ctx, s.db, email)
}

func (s *PostgresStore) UpsertGoogleUser(ctx context.Context, identity GoogleIdentity) (User, error) {
	email, ok := NormalizeEmail(identity.Email)
	if !ok {
		return User{}, errors.New("invalid google email")
	}
	if strings.TrimSpace(identity.Sub) == "" {
		return User{}, errors.New("missing google subject")
	}
	name := truncate(identity.Name, 200)
	picture := truncate(identity.Picture, 1024)

	for range 2 {
		if u, err := userByGoogleSub(ctx, s.db, identity.Sub); err == nil {
			if err := activeUser(u); err != nil {
				return User{}, err
			}
			return u, nil
		} else if !errors.Is(err, ErrNotFound) {
			return User{}, err
		}

		u, err := userByEmail(ctx, s.db, email)
		switch {
		case err == nil:
			if u.GoogleSub != "" && u.GoogleSub != identity.Sub {
				return User{}, ErrConflict
			}
			if err := activeUser(u); err != nil {
				return User{}, err
			}
			updated, err := scanUser(s.db.QueryRowContext(ctx, `
				UPDATE app.users
				SET google_sub = $1,
				    email_verified_at = COALESCE(email_verified_at, now()),
				    display_name = COALESCE(NULLIF(display_name, ''), NULLIF($2, '')),
				    avatar_url = COALESCE(NULLIF(avatar_url, ''), NULLIF($3, ''))
				WHERE id = $4::uuid AND (google_sub IS NULL OR google_sub = $1)
				RETURNING `+userColumns, identity.Sub, name, picture, u.ID))
			if errors.Is(err, sql.ErrNoRows) {
				return User{}, ErrConflict
			}
			return updated, err
		case !errors.Is(err, ErrNotFound):
			return User{}, err
		}

		u, err = scanUser(s.db.QueryRowContext(ctx, `
			INSERT INTO app.users (email, email_verified_at, display_name, avatar_url, google_sub)
			VALUES ($1, now(), NULLIF($2, ''), NULLIF($3, ''), $4)
			ON CONFLICT DO NOTHING
			RETURNING `+userColumns, email, name, picture, identity.Sub))
		if err == nil {
			return u, nil
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return User{}, fmt.Errorf("insert google user: %w", err)
		}
		// Another request inserted concurrently; retry lookup once.
	}
	return User{}, ErrConflict
}

func (s *PostgresStore) CreateMagicLink(ctx context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string) error {
	_, err := s.db.ExecContext(ctx, `
		INSERT INTO app.sessions (user_id, purpose, token_hash, user_agent, ip, expires_at)
		VALUES ($1::uuid, 'magic_link', $2, NULLIF($3::text, ''), NULLIF($4::text, '')::inet, $5)`,
		userID, tokenHash, truncate(userAgent, 512), ip, expiresAt)
	return err
}

func (s *PostgresStore) ConsumeMagicLink(ctx context.Context, tokenHash string, now time.Time) (User, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return User{}, err
	}
	defer func() { _ = tx.Rollback() }()

	var userID string
	err = tx.QueryRowContext(ctx, `
		UPDATE app.sessions
		SET revoked_at = $2
		WHERE token_hash = $1 AND purpose = 'magic_link'
		  AND revoked_at IS NULL AND expires_at > $2
		RETURNING user_id::text`, tokenHash, now).Scan(&userID)
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, ErrNotFound
	}
	if err != nil {
		return User{}, err
	}

	u, err := scanUser(tx.QueryRowContext(ctx, `
		UPDATE app.users
		SET email_verified_at = COALESCE(email_verified_at, $2),
		    last_login_at = $2
		WHERE id = $3::uuid AND status = 'active' AND deleted_at IS NULL
		RETURNING `+userColumns, now, userID))
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, ErrInactive
	}
	if err != nil {
		return User{}, err
	}
	if err := tx.Commit(); err != nil {
		return User{}, err
	}
	return u, nil
}

func (s *PostgresStore) CreateSession(ctx context.Context, userID, tokenHash string, expiresAt time.Time, userAgent, ip string, now time.Time) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()

	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.sessions (user_id, purpose, token_hash, user_agent, ip, expires_at)
		VALUES ($1::uuid, 'session', $2, NULLIF($3::text, ''), NULLIF($4::text, '')::inet, $5)`,
		userID, tokenHash, truncate(userAgent, 512), ip, expiresAt); err != nil {
		return err
	}
	if _, err := tx.ExecContext(ctx,
		`UPDATE app.users SET last_login_at = $2 WHERE id = $1::uuid`, userID, now); err != nil {
		return err
	}
	return tx.Commit()
}

func (s *PostgresStore) SessionByTokenHash(ctx context.Context, tokenHash string, now time.Time) (User, Session, error) {
	var sess Session
	err := s.db.QueryRowContext(ctx, `
		SELECT id::text, user_id::text, expires_at
		FROM app.sessions
		WHERE token_hash = $1 AND purpose = 'session'
		  AND revoked_at IS NULL AND expires_at > $2`, tokenHash, now).
		Scan(&sess.ID, &sess.UserID, &sess.ExpiresAt)
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, Session{}, ErrNotFound
	}
	if err != nil {
		return User{}, Session{}, err
	}
	u, err := userByID(ctx, s.db, sess.UserID)
	if errors.Is(err, ErrNotFound) {
		return User{}, Session{}, ErrNotFound
	}
	if err != nil {
		return User{}, Session{}, err
	}
	if u.Status != "active" {
		return User{}, Session{}, ErrInactive
	}
	return u, sess, nil
}

func (s *PostgresStore) RotateSession(ctx context.Context, oldTokenHash, newTokenHash string, now time.Time) (User, Session, error) {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return User{}, Session{}, err
	}
	defer func() { _ = tx.Rollback() }()

	var (
		sess      Session
		userAgent sql.NullString
		ip        sql.NullString
	)
	err = tx.QueryRowContext(ctx, `
		SELECT id::text, user_id::text, expires_at, user_agent, ip::text
		FROM app.sessions
		WHERE token_hash = $1 AND purpose = 'session'
		  AND revoked_at IS NULL AND expires_at > $2
		FOR UPDATE`, oldTokenHash, now).
		Scan(&sess.ID, &sess.UserID, &sess.ExpiresAt, &userAgent, &ip)
	if errors.Is(err, sql.ErrNoRows) {
		return User{}, Session{}, ErrNotFound
	}
	if err != nil {
		return User{}, Session{}, err
	}

	u, err := userByID(ctx, tx, sess.UserID)
	if errors.Is(err, ErrNotFound) {
		return User{}, Session{}, ErrNotFound
	}
	if err != nil {
		return User{}, Session{}, err
	}
	if err := activeUser(u); err != nil {
		return User{}, Session{}, err
	}

	if _, err := tx.ExecContext(ctx,
		`UPDATE app.sessions SET revoked_at = $2 WHERE id = $1::uuid AND revoked_at IS NULL`,
		sess.ID, now); err != nil {
		return User{}, Session{}, err
	}
	if _, err := tx.ExecContext(ctx, `
		INSERT INTO app.sessions (user_id, purpose, token_hash, user_agent, ip, expires_at)
		VALUES ($1::uuid, 'session', $2, NULLIF($3::text, ''), NULLIF($4::text, '')::inet, $5)`,
		sess.UserID, newTokenHash, userAgent.String, ip.String, sess.ExpiresAt); err != nil {
		return User{}, Session{}, err
	}
	if err := tx.Commit(); err != nil {
		return User{}, Session{}, err
	}
	return u, sess, nil
}

func (s *PostgresStore) RevokeSession(ctx context.Context, tokenHash string, now time.Time) error {
	_, err := s.db.ExecContext(ctx, `
		UPDATE app.sessions SET revoked_at = $2
		WHERE token_hash = $1 AND purpose = 'session' AND revoked_at IS NULL`, tokenHash, now)
	return err
}

func (s *PostgresStore) RevokeAllSessions(ctx context.Context, userID string, now time.Time) (int64, error) {
	res, err := s.db.ExecContext(ctx, `
		UPDATE app.sessions SET revoked_at = $2
		WHERE user_id = $1::uuid AND purpose = 'session' AND revoked_at IS NULL`, userID, now)
	if err != nil {
		return 0, err
	}
	return res.RowsAffected()
}

// RequestAccountDeletion permanently removes the account and all user-owned
// rows in one transaction. Object storage deletion happens before this call so
// a failed object delete never leaves recoverable CV/export bytes behind.
// Legal backups are retained only per the documented encrypted backup policy
// (they expire on the backup retention schedule and are not queried by the app).
func (s *PostgresStore) RequestAccountDeletion(ctx context.Context, userID string, now time.Time) error {
	tx, err := s.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback() }()

	var email string
	err = tx.QueryRowContext(ctx,
		`SELECT email FROM app.users WHERE id = $1::uuid FOR UPDATE`, userID).Scan(&email)
	if errors.Is(err, sql.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	// Revoke sessions first, then purge rows that would otherwise be kept via
	// ON DELETE SET NULL (queue payloads, outbox, suppression, usage logs).
	if _, err := tx.ExecContext(ctx, `
		UPDATE app.sessions SET revoked_at = $2
		WHERE user_id = $1::uuid AND revoked_at IS NULL`, userID, now); err != nil {
		return err
	}
	for _, stmt := range []struct {
		query string
		args  []any
	}{
		{`DELETE FROM app.email_suppression WHERE user_id = $1::uuid OR lower(email) = lower($2)`,
			[]any{userID, email}},
		{`DELETE FROM app.email_outbox WHERE user_id = $1::uuid OR lower(to_email) = lower($2)`,
			[]any{userID, email}},
		{`DELETE FROM app.queue_job WHERE user_id = $1::uuid OR payload->>'user_id' = $2`,
			[]any{userID, userID}},
		{`DELETE FROM app.llm_usage WHERE user_id = $1::uuid`, []any{userID}},
	} {
		if _, err := tx.ExecContext(ctx, stmt.query, stmt.args...); err != nil {
			return err
		}
	}
	if _, err := tx.ExecContext(ctx, `DELETE FROM app.users WHERE id = $1::uuid`, userID); err != nil {
		return err
	}
	return tx.Commit()
}

func truncate(s string, max int) string {
	if len(s) <= max {
		return s
	}
	return s[:max]
}

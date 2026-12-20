package core

import (
	"context"
	"errors"
	"net/url"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

func dsnForRole(base, role string) (string, error) {
	u, err := url.Parse(base)
	if err != nil || u.Scheme == "" || u.Host == "" {
		return "", errors.New("TEST_DATABASE_URL must be a postgres URL for role privilege checks")
	}
	u.User = url.User(role)
	return u.String(), nil
}

func expectPermissionDenied(t *testing.T, conn *pgx.Conn, sql string) {
	t.Helper()
	_, err := conn.Exec(context.Background(), sql)
	if err == nil {
		t.Fatalf("expected permission denied for %q", sql)
	}
	var pgErr *pgconn.PgError
	if !errors.As(err, &pgErr) || pgErr.Code != "42501" {
		t.Fatalf("query %q error = %v, want SQLSTATE 42501 (insufficient_privilege)", sql, err)
	}
}

func TestAppRolesLeastPrivilege(t *testing.T) {
	dsn := testDSN(t)
	ensureSchema(t, dsn)
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()

	// Clean seed row used by the API-write check.
	admin, err := openPGX(ctx, dsn)
	if err != nil {
		t.Fatalf("connect admin: %v", err)
	}
	defer admin.Close(context.Background())
	if _, err := admin.Exec(ctx, `TRUNCATE app.users, app.close_report CASCADE`); err != nil {
		t.Fatalf("truncate: %v", err)
	}

	apiDSN, err := dsnForRole(dsn, "loker_api")
	if err != nil {
		t.Skip(err.Error())
	}
	apiConn, err := openPGX(ctx, apiDSN)
	if err != nil {
		t.Skipf("cannot connect as loker_api (TEST_DATABASE_URL needs trust/role setup): %v", err)
	}
	defer apiConn.Close(context.Background())
	var n int
	if err := apiConn.QueryRow(ctx, `SELECT count(*) FROM app.fact_bank_item`).Scan(&n); err != nil {
		t.Fatalf("loker_api select facts: %v", err)
	}
	var roleUserID string
	if err := apiConn.QueryRow(ctx,
		`INSERT INTO app.users (email) VALUES ('api-role@example.invalid') RETURNING id::text`,
	).Scan(&roleUserID); err != nil {
		t.Fatalf("loker_api insert user: %v", err)
	}
	if _, err := apiConn.Exec(ctx, `
		INSERT INTO app.application (user_id, job_key, job_snapshot)
		VALUES ($1::uuid, 7, '{"title":"Data Analyst"}'::jsonb)`, roleUserID); err != nil {
		t.Fatalf("loker_api insert application: %v", err)
	}
	var roleAppID string
	if err := apiConn.QueryRow(ctx,
		`SELECT id::text FROM app.application WHERE user_id = $1::uuid`, roleUserID,
	).Scan(&roleAppID); err != nil {
		t.Fatalf("loker_api select application: %v", err)
	}
	if _, err := apiConn.Exec(ctx, `
		INSERT INTO app.application_event (application_id, user_id, kind, to_stage)
		VALUES ($1::uuid, $2::uuid, 'created', 'saved')`, roleAppID, roleUserID); err != nil {
		t.Fatalf("loker_api insert application event: %v", err)
	}
	expectPermissionDenied(t, apiConn, `CREATE TABLE app.role_escape (id int)`)

	aiDSN, err := dsnForRole(dsn, "loker_ai")
	if err != nil {
		t.Skip(err.Error())
	}
	aiConn, err := openPGX(ctx, aiDSN)
	if err != nil {
		t.Skipf("cannot connect as loker_ai: %v", err)
	}
	defer aiConn.Close(context.Background())
	if err := aiConn.QueryRow(ctx, `SELECT count(*) FROM app.fact_bank_item`).Scan(&n); err != nil {
		t.Fatalf("loker_ai should read facts: %v", err)
	}
	if err := aiConn.QueryRow(ctx, `SELECT count(*) FROM app.application_event`).Scan(&n); err != nil {
		t.Fatalf("loker_ai should read application events: %v", err)
	}
	expectPermissionDenied(t, aiConn, `
		INSERT INTO app.application_event (application_id, user_id, kind)
		VALUES ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002', 'created')`)
	if err := aiConn.QueryRow(ctx, `SELECT count(*) FROM app.cv_document`).Scan(&n); err != nil {
		t.Fatalf("loker_ai should read cv metadata: %v", err)
	}

	// Bank Profile chat: AI writes its own thread/messages and pending proposals
	// only; approval columns and fact-bank writes stay denied.
	var chatUserID string
	if err := admin.QueryRow(ctx, `
		INSERT INTO app.users (email) VALUES ('bank-profile-role@example.invalid')
		RETURNING id::text`).Scan(&chatUserID); err != nil {
		t.Fatalf("seed chat user: %v", err)
	}
	defer func() {
		_, _ = admin.Exec(ctx, `DELETE FROM app.users WHERE id = $1::uuid`, chatUserID)
	}()
	var chatThreadID string
	if err := aiConn.QueryRow(ctx, `
		INSERT INTO app.bank_profile_chat_thread (id, user_id, scope_key, run_id, status)
		VALUES (gen_random_uuid(), $1::uuid, 'profile', gen_random_uuid(), 'idle')
		RETURNING id::text`, chatUserID).Scan(&chatThreadID); err != nil {
		t.Fatalf("loker_ai insert chat thread: %v", err)
	}
	if _, err := aiConn.Exec(ctx, `
		UPDATE app.bank_profile_chat_thread
		SET status = 'interrupted', updated_at = now()
		WHERE id = $1::uuid`, chatThreadID); err != nil {
		t.Fatalf("loker_ai update allowed chat thread columns: %v", err)
	}
	if _, err := aiConn.Exec(ctx, `
		INSERT INTO app.bank_profile_chat_message (id, thread_id, user_id, role, kind, content)
		VALUES (gen_random_uuid(), $1::uuid, $2::uuid, 'user', 'message', 'hello')`,
		chatThreadID, chatUserID); err != nil {
		t.Fatalf("loker_ai insert chat message: %v", err)
	}
	if _, err := aiConn.Exec(ctx, `
		INSERT INTO app.bank_profile_proposal (
			id, user_id, thread_id, scope_key, operation, kind, proposed
		) VALUES (
			gen_random_uuid(), $1::uuid, $2::uuid, 'profile', 'new', 'skill',
			'{"kind":"skill","title":"SQL"}'::jsonb
		)`, chatUserID, chatThreadID); err != nil {
		t.Fatalf("loker_ai insert pending proposal: %v", err)
	}
	expectPermissionDenied(t, aiConn,
		`UPDATE app.bank_profile_proposal SET status = 'approved'`)
	expectPermissionDenied(t, aiConn,
		`UPDATE app.bank_profile_chat_thread SET scope_key = 'other'`)
	expectPermissionDenied(t, aiConn,
		`DELETE FROM app.bank_profile_chat_message`)
	expectPermissionDenied(t, aiConn, `
		INSERT INTO app.bank_profile_proposal (
			id, user_id, scope_key, operation, kind, proposed, status
		) VALUES (
			gen_random_uuid(), '00000000-0000-0000-0000-000000000000', 'profile',
			'new', 'skill', '{"kind":"skill","title":"X"}'::jsonb, 'approved'
		)`)
	if _, err := aiConn.Exec(ctx, `UPDATE app.cv_document SET status = 'uploaded' WHERE false`); err != nil {
		t.Fatalf("loker_ai should update allowed cv metadata columns: %v", err)
	}
	expectPermissionDenied(t, aiConn,
		`INSERT INTO app.fact_bank_item (user_id, kind) VALUES ('00000000-0000-0000-0000-000000000000', 'skill')`)
	expectPermissionDenied(t, aiConn, `UPDATE app.fact_bank_item SET verified = true`)
	expectPermissionDenied(t, aiConn, `DELETE FROM app.fact_bank_item`)
	expectPermissionDenied(t, aiConn, `SELECT token_hash FROM app.sessions LIMIT 1`)
	expectPermissionDenied(t, aiConn, `UPDATE app.cv_document SET version = version + 1`)
	expectPermissionDenied(t, aiConn, `INSERT INTO app.users (email) VALUES ('ai@example.invalid')`)
	if err := aiConn.QueryRow(ctx, `SELECT count(*) FROM app.email_suppression`).Scan(&n); err != nil {
		t.Fatalf("loker_ai should read suppression list: %v", err)
	}
	expectPermissionDenied(t, aiConn,
		`INSERT INTO app.email_suppression (email, reason) VALUES ('ai@example.invalid', 'manual')`)
	expectPermissionDenied(t, aiConn, `UPDATE app.email_suppression SET reason = 'manual'`)
	var outboxID string
	if err := aiConn.QueryRow(ctx, `
		INSERT INTO app.email_outbox (to_email, template, subject, payload, idempotency_key)
		VALUES ('ai-role@example.invalid', 'magic_link', 'subject', '{}'::jsonb, 'role-test-key')
		RETURNING id::text`).Scan(&outboxID); err != nil {
		t.Fatalf("loker_ai insert outbox: %v", err)
	}
	if _, err := aiConn.Exec(ctx,
		`UPDATE app.email_outbox SET scheduled_at = now(), locked_by = 'w' WHERE id = $1::uuid`, outboxID); err != nil {
		t.Fatalf("loker_ai update outbox delivery columns: %v", err)
	}
	expectPermissionDenied(t, aiConn, `UPDATE app.email_outbox SET subject = 'changed'`)
	expectPermissionDenied(t, aiConn, `DELETE FROM app.email_outbox`)
	if _, err := admin.Exec(ctx, `DELETE FROM app.email_outbox WHERE id = $1::uuid`, outboxID); err != nil {
		t.Fatalf("cleanup outbox role row: %v", err)
	}

	roDSN, err := dsnForRole(dsn, "loker_web_ro")
	if err != nil {
		t.Skip(err.Error())
	}
	roConn, err := openPGX(ctx, roDSN)
	if err != nil {
		t.Skipf("cannot connect as loker_web_ro: %v", err)
	}
	defer roConn.Close(context.Background())
	if err := roConn.QueryRow(ctx, `SELECT count(*) FROM app.users`).Scan(&n); err != nil {
		t.Fatalf("loker_web_ro should read users: %v", err)
	}
	if err := roConn.QueryRow(ctx, `SELECT count(*) FROM app.application_event`).Scan(&n); err != nil {
		t.Fatalf("loker_web_ro should read application events: %v", err)
	}
	expectPermissionDenied(t, roConn, `
		INSERT INTO app.application_event (application_id, user_id, kind)
		VALUES ('00000000-0000-4000-8000-000000000001', '00000000-0000-4000-8000-000000000002', 'created')`)
	expectPermissionDenied(t, roConn, `SELECT token_hash FROM app.sessions LIMIT 1`)
	expectPermissionDenied(t, roConn, `INSERT INTO app.users (email) VALUES ('ro@example.invalid')`)
	expectPermissionDenied(t, roConn, `INSERT INTO app.fact_bank_item (user_id, kind) VALUES ('00000000-0000-0000-0000-000000000000', 'skill')`)
	expectPermissionDenied(t, roConn, `SELECT email FROM app.email_suppression`)
	if _, err := admin.Exec(ctx, `DELETE FROM app.users WHERE id = $1::uuid`, roleUserID); err != nil {
		t.Fatalf("cleanup role user: %v", err)
	}
}

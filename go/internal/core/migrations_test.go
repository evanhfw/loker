package core

import (
	"context"
	"strings"
	"testing"
	"time"
)

func TestMigrationsFreshAndUpgradeFrom0004(t *testing.T) {
	dsn := testDSN(t)
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	conn, err := openPGX(ctx, dsn)
	if err != nil {
		t.Fatalf("connect TEST_DATABASE_URL: %v", err)
	}
	defer conn.Close(context.Background())
	var dbName string
	if err := conn.QueryRow(ctx, `SELECT current_database()`).Scan(&dbName); err != nil {
		t.Fatalf("current_database: %v", err)
	}
	if dbName != "loker_app" && dbName != "loker_app_staging" {
		t.Skipf("TEST_DATABASE_URL database %q must be loker_app or loker_app_staging", dbName)
	}
	if err := ensureRoles(ctx, conn); err != nil {
		t.Skipf("TEST_DATABASE_URL role cannot create app roles: %T", err)
	}
	names, err := migrationFiles(migrationsDir)
	if err != nil {
		t.Fatalf("list migrations: %v", err)
	}
	upgrade := make([]string, 0, len(names))
	fresh := names
	for _, name := range names {
		if name < "0005" {
			upgrade = append(upgrade, name)
		}
	}
	if len(upgrade) == 0 || len(upgrade) == len(names) {
		t.Fatalf("expected migrations before 0005 and 0005 itself, got %v", names)
	}

	resetSchemas := func() {
		for _, stmt := range []string{
			`DROP SCHEMA IF EXISTS app CASCADE`,
			`DROP SCHEMA IF EXISTS loker_vectors CASCADE`,
		} {
			if _, err := conn.Exec(ctx, stmt); err != nil {
				t.Fatalf("%s: %v", stmt, err)
			}
		}
	}

	// Existing database at 0004 with data that predates the new columns.
	resetSchemas()
	if err := applyMigrationFiles(ctx, conn, upgrade); err != nil {
		t.Fatalf("apply pre-0005 migrations: %v", err)
	}
	var (
		userID, cvID, factID, unverifiedID string
	)
	if err := conn.QueryRow(ctx,
		`INSERT INTO app.users (email, email_verified_at) VALUES ('upgrade@example.test', now()) RETURNING id::text`,
	).Scan(&userID); err != nil {
		t.Fatalf("seed user: %v", err)
	}
	if _, err := conn.Exec(ctx,
		`INSERT INTO app.user_profile (user_id, headline) VALUES ($1::uuid, 'Legacy')`, userID); err != nil {
		t.Fatalf("seed profile: %v", err)
	}
	if _, err := conn.Exec(ctx,
		`INSERT INTO app.job_preference (user_id, preferred_location) VALUES ($1::uuid, 'Jakarta')`, userID); err != nil {
		t.Fatalf("seed preferences: %v", err)
	}
	if err := conn.QueryRow(ctx, `
		INSERT INTO app.cv_document (user_id, file_name, mime_type, size_bytes, r2_object_key)
		VALUES ($1::uuid, 'legacy.pdf', 'application/pdf', 100, 'cvs/legacy/legacy.pdf')
		RETURNING id::text`, userID).Scan(&cvID); err != nil {
		t.Fatalf("seed cv: %v", err)
	}
	if err := conn.QueryRow(ctx, `
		INSERT INTO app.fact_bank_item (user_id, kind, organization, title, bullets, source_cv_id, verified)
		VALUES ($1::uuid, 'experience', 'Example', 'Data Analyst', '["Built SQL dashboards"]'::jsonb, $2::uuid, true)
		RETURNING id::text`, userID, cvID).Scan(&factID); err != nil {
		t.Fatalf("seed verified fact: %v", err)
	}
	if err := conn.QueryRow(ctx, `
		INSERT INTO app.fact_bank_item (user_id, kind, title, verified)
		VALUES ($1::uuid, 'skill', 'SQL', false)
		RETURNING id::text`, userID).Scan(&unverifiedID); err != nil {
		t.Fatalf("seed unverified fact: %v", err)
	}
	if _, err := conn.Exec(ctx,
		`INSERT INTO app.saved_job (user_id, job_key) VALUES ($1::uuid, 7)`, userID); err != nil {
		t.Fatalf("seed saved job: %v", err)
	}
	if _, err := conn.Exec(ctx,
		`INSERT INTO app.application (user_id, job_key) VALUES ($1::uuid, 7)`, userID); err != nil {
		t.Fatalf("seed application: %v", err)
	}
	if _, err := conn.Exec(ctx,
		`INSERT INTO app.tailored_resume (user_id, job_key) VALUES ($1::uuid, 7)`, userID); err != nil {
		t.Fatalf("seed tailored resume: %v", err)
	}

	if err := applyMigrationFiles(ctx, conn, []string{"0005_core_data.sql"}); err != nil {
		t.Fatalf("apply 0005 to existing data: %v", err)
	}
	// Re-running 0005 directly is idempotent.
	if err := applyMigrationFiles(ctx, conn, []string{"0005_core_data.sql"}); err != nil {
		t.Fatalf("re-apply 0005: %v", err)
	}

	var version int
	var source string
	var verifiedAt, deletedAt *time.Time
	if err := conn.QueryRow(ctx, `
		SELECT version, source, verified_at, deleted_at
		FROM app.fact_bank_item WHERE id = $1::uuid`, factID,
	).Scan(&version, &source, &verifiedAt, &deletedAt); err != nil {
		t.Fatalf("query upgraded fact: %v", err)
	}
	if version != 1 || source != "manual" || verifiedAt == nil || deletedAt != nil {
		t.Fatalf("unexpected upgraded fact: version=%d source=%s verifiedAt=%v deletedAt=%v",
			version, source, verifiedAt, deletedAt)
	}
	if err := conn.QueryRow(ctx, `
		SELECT version, source, verified_at FROM app.fact_bank_item WHERE id = $1::uuid`, unverifiedID,
	).Scan(&version, &source, &verifiedAt); err != nil {
		t.Fatalf("query unverified fact: %v", err)
	}
	if version != 1 || source != "manual" || verifiedAt != nil {
		t.Fatalf("unexpected unverified fact backfill: version=%d source=%s verifiedAt=%v",
			version, source, verifiedAt)
	}
	for _, table := range []string{
		"user_profile", "job_preference", "cv_document", "saved_job",
		"application", "tailored_resume",
	} {
		var v int
		if err := conn.QueryRow(ctx, `SELECT version FROM app.`+table+` LIMIT 1`).Scan(&v); err != nil {
			t.Fatalf("query version from %s: %v", table, err)
		}
		if v != 1 {
			t.Fatalf("%s version = %d, want 1", table, v)
		}
	}

	var summary string
	if err := conn.QueryRow(ctx,
		`SELECT experience_summary FROM loker_vectors.profile_source WHERE user_id = $1::uuid`, userID,
	).Scan(&summary); err != nil {
		t.Fatalf("query profile_source: %v", err)
	}
	if !strings.Contains(summary, "Built SQL dashboards") {
		t.Fatalf("profile_source missing verified fact: %q", summary)
	}
	if _, err := conn.Exec(ctx,
		`UPDATE app.fact_bank_item SET deleted_at = now() WHERE id = $1::uuid`, factID); err != nil {
		t.Fatalf("soft delete fact: %v", err)
	}
	if err := conn.QueryRow(ctx,
		`SELECT experience_summary FROM loker_vectors.profile_source WHERE user_id = $1::uuid`, userID,
	).Scan(&summary); err != nil {
		t.Fatalf("query profile_source after delete: %v", err)
	}
	if strings.Contains(summary, "Built SQL dashboards") {
		t.Fatalf("profile_source still includes soft-deleted fact: %q", summary)
	}

	// Fresh install applies all migrations cleanly from an empty schema.
	resetSchemas()
	if err := applyMigrationFiles(ctx, conn, fresh); err != nil {
		t.Fatalf("fresh apply all migrations: %v", err)
	}
	if _, err := conn.Exec(ctx, `TRUNCATE app.users, app.close_report CASCADE`); err != nil {
		t.Fatalf("truncate after migration test: %v", err)
	}
}

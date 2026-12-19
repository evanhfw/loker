package main

import (
	"context"
	"fmt"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestLoadMigrationsSortsAndChecksums(t *testing.T) {
	dir := t.TempDir()
	files := map[string]string{
		"0002_second.sql": "SELECT 2;\n",
		"0001_first.sql":  "SELECT 1;\n",
		"README.md":       "ignored",
	}
	for name, body := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}

	got, err := loadMigrations(dir)
	if err != nil {
		t.Fatalf("loadMigrations: %v", err)
	}
	if len(got) != 2 {
		t.Fatalf("got %d migrations, want 2", len(got))
	}
	if got[0].Version != "0001_first" || got[1].Version != "0002_second" {
		t.Fatalf("unexpected order: %q, %q", got[0].Version, got[1].Version)
	}
	if len(got[0].Checksum) != 64 {
		t.Fatalf("checksum length = %d, want 64", len(got[0].Checksum))
	}
	if got[0].SQL != files["0001_first.sql"] {
		t.Fatalf("unexpected SQL body %q", got[0].SQL)
	}
	if _, err := loadMigrations(t.TempDir()); err == nil {
		t.Fatal("loadMigrations on empty directory should fail")
	}
}

func TestApplyMigrationsIdempotentAndDetectsDrift(t *testing.T) {
	dsn := os.Getenv("TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("TEST_DATABASE_URL not set")
	}

	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	conn, err := connect(ctx, dsn)
	if err != nil {
		t.Fatalf("connect: %v", err)
	}
	t.Cleanup(func() {
		_ = conn.Close(context.Background())
	})

	suffix := fmt.Sprintf("%d", time.Now().UnixNano())
	table := "migrate_test_" + suffix
	version := "test_" + suffix
	dir := t.TempDir()
	path := filepath.Join(dir, version+".sql")
	sql := fmt.Sprintf("CREATE TABLE public.%s (id integer PRIMARY KEY);", table)
	if err := os.WriteFile(path, []byte(sql), 0o600); err != nil {
		t.Fatal(err)
	}
	migrations, err := loadMigrations(dir)
	if err != nil {
		t.Fatalf("loadMigrations: %v", err)
	}

	t.Cleanup(func() {
		_, _ = conn.Exec(context.Background(), "DROP TABLE IF EXISTS public."+table)
		_, _ = conn.Exec(context.Background(),
			"DELETE FROM public.schema_migrations WHERE version = $1", version)
	})

	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	applied, err := applyMigrations(ctx, conn, migrations, logger)
	if err != nil || applied != 1 {
		t.Fatalf("first apply: applied=%d err=%v", applied, err)
	}
	applied, err = applyMigrations(ctx, conn, migrations, logger)
	if err != nil || applied != 0 {
		t.Fatalf("second apply: applied=%d err=%v", applied, err)
	}

	if err := os.WriteFile(path, []byte(sql+"\n-- drift\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	drifted, err := loadMigrations(dir)
	if err != nil {
		t.Fatalf("loadMigrations after drift: %v", err)
	}
	if _, err := applyMigrations(ctx, conn, drifted, logger); err == nil || !strings.Contains(err.Error(), "checksum") {
		t.Fatalf("drift apply err = %v, want checksum error", err)
	}
}

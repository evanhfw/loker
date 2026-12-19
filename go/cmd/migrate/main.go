// Command migrate applies the app database SQL migrations in lexical order.
// It is idempotent: applied versions are recorded with a SHA-256 checksum and
// skipped on later runs, while a changed already-applied file fails closed.
package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	defaultMigrationsDir       = "../db/migrations"
	migrationLockID      int64 = 7411463
)

type migration struct {
	Version  string
	Path     string
	Checksum string
	SQL      string
}

func loadMigrations(dir string) ([]migration, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, fmt.Errorf("read migrations directory: %w", err)
	}
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		if entry.IsDir() || !strings.HasSuffix(entry.Name(), ".sql") {
			continue
		}
		names = append(names, entry.Name())
	}
	sort.Strings(names)
	if len(names) == 0 {
		return nil, fmt.Errorf("no .sql migrations found in %s", dir)
	}

	out := make([]migration, 0, len(names))
	for _, name := range names {
		body, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil {
			return nil, fmt.Errorf("read migration %s: %w", name, err)
		}
		sum := sha256.Sum256(body)
		out = append(out, migration{
			Version:  strings.TrimSuffix(name, ".sql"),
			Path:     filepath.Join(dir, name),
			Checksum: hex.EncodeToString(sum[:]),
			SQL:      string(body),
		})
	}
	return out, nil
}

func connect(ctx context.Context, dsn string) (*pgx.Conn, error) {
	cfg, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, errors.New("DATABASE_URL is not a valid PostgreSQL connection string")
	}
	// Migration files contain multiple statements; simple protocol allows that.
	cfg.DefaultQueryExecMode = pgx.QueryExecModeSimpleProtocol
	return pgx.ConnectConfig(ctx, cfg)
}

func applyMigrations(ctx context.Context, conn *pgx.Conn, migrations []migration, logger *slog.Logger) (int, error) {
	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock($1)", migrationLockID); err != nil {
		return 0, fmt.Errorf("acquire migration lock: %w", err)
	}
	defer func() {
		_, _ = conn.Exec(context.Background(), "SELECT pg_advisory_unlock($1)", migrationLockID)
	}()

	if _, err := conn.Exec(ctx, `
		CREATE TABLE IF NOT EXISTS public.schema_migrations (
			version text PRIMARY KEY,
			checksum text NOT NULL,
			applied_at timestamptz NOT NULL DEFAULT now()
		)`); err != nil {
		return 0, fmt.Errorf("create schema_migrations: %w", err)
	}

	applied := 0
	for _, m := range migrations {
		var existing string
		err := conn.QueryRow(ctx,
			"SELECT checksum FROM public.schema_migrations WHERE version = $1", m.Version,
		).Scan(&existing)
		switch {
		case err == nil:
			if existing != m.Checksum {
				return applied, fmt.Errorf(
					"migration %s was already applied with a different checksum; refusing to continue",
					m.Version,
				)
			}
			continue
		case errors.Is(err, pgx.ErrNoRows):
			// Apply below.
		default:
			return applied, fmt.Errorf("check migration %s: %w", m.Version, err)
		}

		tx, err := conn.Begin(ctx)
		if err != nil {
			return applied, fmt.Errorf("begin migration %s: %w", m.Version, err)
		}
		if _, err := tx.Exec(ctx, m.SQL); err != nil {
			_ = tx.Rollback(ctx)
			return applied, fmt.Errorf("apply migration %s: %w", m.Version, err)
		}
		if _, err := tx.Exec(ctx,
			"INSERT INTO public.schema_migrations (version, checksum) VALUES ($1, $2)",
			m.Version, m.Checksum,
		); err != nil {
			_ = tx.Rollback(ctx)
			return applied, fmt.Errorf("record migration %s: %w", m.Version, err)
		}
		if err := tx.Commit(ctx); err != nil {
			return applied, fmt.Errorf("commit migration %s: %w", m.Version, err)
		}
		applied++
		logger.Info("applied migration", "version", m.Version)
	}
	return applied, nil
}

func run(dir string, logger *slog.Logger) error {
	dsn := strings.TrimSpace(os.Getenv("DATABASE_URL"))
	if dsn == "" {
		return errors.New("DATABASE_URL is required")
	}
	migrations, err := loadMigrations(dir)
	if err != nil {
		return err
	}

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	conn, err := connect(ctx, dsn)
	if err != nil {
		return fmt.Errorf("connect for migrations: %w", err)
	}
	defer conn.Close(context.Background())

	applied, err := applyMigrations(ctx, conn, migrations, logger)
	if err != nil {
		return err
	}
	logger.Info("migrations complete", "applied", applied, "total", len(migrations))
	return nil
}

func main() {
	dir := flag.String("dir", defaultMigrationsDir, "directory containing *.sql migrations")
	flag.Parse()

	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	if err := run(*dir, logger); err != nil {
		logger.Error("migrate failed", "err", err)
		os.Exit(1)
	}
}

package core

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/evanhfw/loker/go/internal/auth"
	"github.com/evanhfw/loker/go/internal/database"
	"github.com/evanhfw/loker/go/internal/storage"
)

const migrationsDir = "../../../db/migrations"

var (
	schemaOnce sync.Once
	schemaErr  error
)

type testClock struct {
	now time.Time
}

func (c *testClock) Now() time.Time { return c.now }

type fakeJobResolver struct {
	jobs map[string]int64
	err  error
}

func (f *fakeJobResolver) JobKeyBySlug(_ context.Context, slug string) (int64, error) {
	if f.err != nil {
		return 0, f.err
	}
	key, ok := f.jobs[slug]
	if !ok {
		return 0, ErrJobNotFound
	}
	return key, nil
}

type testOptions struct {
	limits         Limits
	clock          *testClock
	resolver       *fakeJobResolver
	storage        ObjectStorage
	disableStorage bool
	ai             AIProxy
	coverLetterAI  CoverLetterAI
	parserVersion  string
	tailorAI       TailorAI
	tailorCap      func(context.Context) (bool, error)
}

type testUser struct {
	ID           string
	Email        string
	SessionToken string
	CSRFRaw      string
	CSRFValue    string
}

type testEnv struct {
	t       *testing.T
	db      *sql.DB
	store   *Store
	storage *storage.Store
	mux     *http.ServeMux
	auth    *auth.Handler
	logs    *bytes.Buffer
	clock   *testClock
	opts    testOptions
}

func testDSN(t *testing.T) string {
	t.Helper()
	dsn := strings.TrimSpace(os.Getenv("TEST_DATABASE_URL"))
	if dsn == "" {
		t.Skip("TEST_DATABASE_URL not set; skipping Postgres integration test")
	}
	return dsn
}

func openPGX(ctx context.Context, dsn string) (*pgx.Conn, error) {
	cfg, err := pgx.ParseConfig(dsn)
	if err != nil {
		return nil, errors.New("invalid TEST_DATABASE_URL")
	}
	cfg.DefaultQueryExecMode = pgx.QueryExecModeSimpleProtocol
	return pgx.ConnectConfig(ctx, cfg)
}

func ensureRoles(ctx context.Context, conn *pgx.Conn) error {
	_, err := conn.Exec(ctx, `
		DO $$
		DECLARE r record;
		BEGIN
			FOR r IN SELECT * FROM (VALUES
				('loker_app_owner'), ('loker_api'), ('loker_ai'), ('loker_web_ro'),
				('loker_app_staging_owner'), ('loker_api_staging'),
				('loker_ai_staging'), ('loker_web_ro_staging'),
				('loker_embed_sync'), ('loker_embed_sync_staging')
			) AS v(role_name)
			LOOP
				IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r.role_name) THEN
					EXECUTE format(
						'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
						r.role_name
					);
				END IF;
			END LOOP;
		END $$;`)
	return err
}

func migrationFiles(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	names := make([]string, 0, len(entries))
	for _, entry := range entries {
		if !entry.IsDir() && strings.HasSuffix(entry.Name(), ".sql") {
			names = append(names, entry.Name())
		}
	}
	sort.Strings(names)
	if len(names) == 0 {
		return nil, fmt.Errorf("no migrations in %s", dir)
	}
	return names, nil
}

func applyMigrationFiles(ctx context.Context, conn *pgx.Conn, names []string) error {
	for _, name := range names {
		body, err := os.ReadFile(filepath.Join(migrationsDir, name))
		if err != nil {
			return fmt.Errorf("read migration %s: %w", name, err)
		}
		tx, err := conn.Begin(ctx)
		if err != nil {
			return fmt.Errorf("begin migration %s: %w", name, err)
		}
		if _, err := tx.Exec(ctx, string(body)); err != nil {
			_ = tx.Rollback(ctx)
			return fmt.Errorf("apply migration %s: %w", name, err)
		}
		if err := tx.Commit(ctx); err != nil {
			return fmt.Errorf("commit migration %s: %w", name, err)
		}
	}
	return nil
}

func ensureSchema(t *testing.T, dsn string) {
	t.Helper()
	schemaOnce.Do(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
		defer cancel()
		conn, err := openPGX(ctx, dsn)
		if err != nil {
			schemaErr = fmt.Errorf("connect TEST_DATABASE_URL: %w", err)
			return
		}
		defer conn.Close(context.Background())
		var dbName string
		if err := conn.QueryRow(ctx, `SELECT current_database()`).Scan(&dbName); err != nil {
			schemaErr = fmt.Errorf("current_database: %w", err)
			return
		}
		if dbName != "loker_app" && dbName != "loker_app_staging" {
			t.Skipf("TEST_DATABASE_URL database %q must be loker_app or loker_app_staging", dbName)
			return
		}
		if err := ensureRoles(ctx, conn); err != nil {
			t.Skipf("TEST_DATABASE_URL role cannot create app roles: %T", err)
			return
		}
		for _, stmt := range []string{
			`DROP SCHEMA IF EXISTS app CASCADE`,
			`DROP SCHEMA IF EXISTS loker_vectors CASCADE`,
		} {
			if _, err := conn.Exec(ctx, stmt); err != nil {
				schemaErr = fmt.Errorf("%s: %w", stmt, err)
				return
			}
		}
		names, err := migrationFiles(migrationsDir)
		if err != nil {
			schemaErr = err
			return
		}
		if err := applyMigrationFiles(ctx, conn, names); err != nil {
			schemaErr = err
			return
		}
	})
	if schemaErr != nil {
		t.Fatalf("prepare schema: %v", schemaErr)
	}
}

func newTestEnv(t *testing.T, opts ...func(*testOptions)) *testEnv {
	t.Helper()
	dsn := testDSN(t)
	ensureSchema(t, dsn)
	db, err := database.Open(dsn)
	if err != nil {
		t.Fatalf("open test db: %v", err)
	}
	t.Cleanup(func() { _ = db.Close() })
	if _, err := db.Exec(`TRUNCATE app.users, app.close_report CASCADE`); err != nil {
		t.Fatalf("truncate test data: %v", err)
	}

	o := testOptions{
		limits:   DefaultLimits(),
		clock:    &testClock{now: time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC)},
		resolver: &fakeJobResolver{jobs: map[string]int64{"data-analyst-7": 7, "backend-dev-9": 9}},
	}
	for _, opt := range opts {
		opt(&o)
	}
	var logs bytes.Buffer
	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	mux := http.NewServeMux()
	objectStore := storage.New(storage.Config{
		Mode:          storage.ModeTest,
		BucketCVs:     "loker-cvs-test",
		BucketExports: "loker-exports-test",
		SignedURLTTL:  5 * time.Minute,
	})
	authHandler := auth.RegisterRoutes(mux, auth.Deps{
		Config: auth.Config{
			SessionSecret:   "core-test-session-secret",
			MagicLinkSecret: "core-test-magic-secret",
			AllowedOrigins:  []string{"https://app.example.test"},
		},
		Store:   auth.NewPostgresStore(db),
		Storage: objectStore,
		Logger:  logger,
	})
	store := NewStore(db)
	store.now = o.clock.Now
	var coreStorage ObjectStorage = objectStore
	if o.storage != nil {
		coreStorage = o.storage
	}
	if o.disableStorage {
		coreStorage = nil
	}
	RegisterRoutes(mux, Deps{
		Auth:          authHandler,
		Store:         store,
		Jobs:          o.resolver,
		AI:            o.ai,
		CoverLetterAI: o.coverLetterAI,
		Storage:       coreStorage,
		ParserVersion: o.parserVersion,
		AppBaseURL:    "https://app.example.test",
		EmailFrom:     "noreply@mail.example.test",
		TailorAI:      o.tailorAI,
		TailorCap:     o.tailorCap,
		Logger:        logger,
		Limits:        o.limits,
		Now:           o.clock.Now,
	})
	return &testEnv{
		t:       t,
		db:      db,
		store:   store,
		storage: objectStore,
		mux:     mux,
		auth:    authHandler,
		logs:    &logs,
		clock:   o.clock,
		opts:    o,
	}
}

func randomTestToken(t *testing.T) string {
	t.Helper()
	buf := make([]byte, 18)
	if _, err := rand.Read(buf); err != nil {
		t.Fatalf("random token: %v", err)
	}
	return base64.RawURLEncoding.EncodeToString(buf)
}

func testHMAC(secret, purpose, value string) string {
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(purpose))
	mac.Write([]byte{0})
	mac.Write([]byte(value))
	return hex.EncodeToString(mac.Sum(nil))
}

func (e *testEnv) createUser(email string) testUser {
	e.t.Helper()
	var id string
	if err := e.db.QueryRow(`
		INSERT INTO app.users (email, email_verified_at)
		VALUES ($1, now()) RETURNING id::text`, email).Scan(&id); err != nil {
		e.t.Fatalf("insert user: %v", err)
	}
	token := randomTestToken(e.t)
	hash := testHMAC("core-test-session-secret", "session-token", token)
	if _, err := e.db.Exec(`
		INSERT INTO app.sessions (user_id, purpose, token_hash, expires_at)
		VALUES ($1::uuid, 'session', $2, now() + interval '1 day')`, id, hash); err != nil {
		e.t.Fatalf("insert session: %v", err)
	}
	csrfRaw := randomTestToken(e.t)
	csrfValue := csrfRaw + "." + testHMAC("core-test-session-secret", "csrf", csrfRaw)
	return testUser{ID: id, Email: email, SessionToken: token, CSRFRaw: csrfRaw, CSRFValue: csrfValue}
}

func (e *testEnv) request(user *testUser, method, path string, body any, withCSRF bool) *httptest.ResponseRecorder {
	e.t.Helper()
	var reader io.Reader
	if body != nil {
		raw, ok := body.([]byte)
		if !ok {
			var err error
			raw, err = json.Marshal(body)
			if err != nil {
				e.t.Fatalf("marshal request body: %v", err)
			}
		}
		reader = bytes.NewReader(raw)
	}
	req := httptest.NewRequest(method, "http://api.example.test"+path, reader)
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if user != nil {
		req.AddCookie(&http.Cookie{Name: "loker_session", Value: user.SessionToken})
		if withCSRF {
			req.AddCookie(&http.Cookie{Name: "loker_csrf", Value: user.CSRFValue})
			req.Header.Set("X-CSRF-Token", user.CSRFValue)
		}
	}
	rec := httptest.NewRecorder()
	e.mux.ServeHTTP(rec, req)
	return rec
}

func (e *testEnv) do(user *testUser, method, path string, body any) *httptest.ResponseRecorder {
	e.t.Helper()
	withCSRF := user != nil && method != http.MethodGet && method != http.MethodOptions && path != "/v1/jobs/" && !strings.Contains(path, "/report")
	return e.request(user, method, path, body, withCSRF)
}

func (e *testEnv) doNoCSRF(user *testUser, method, path string, body any) *httptest.ResponseRecorder {
	e.t.Helper()
	return e.request(user, method, path, body, false)
}

func decodeBody[T any](t *testing.T, rec *httptest.ResponseRecorder) T {
	t.Helper()
	var out T
	if err := json.Unmarshal(rec.Body.Bytes(), &out); err != nil {
		t.Fatalf("decode response %q: %v", rec.Body.String(), err)
	}
	return out
}

func requireStatus(t *testing.T, rec *httptest.ResponseRecorder, want int) {
	t.Helper()
	if rec.Code != want {
		t.Fatalf("status = %d, want %d body=%s", rec.Code, want, rec.Body.String())
	}
}

func requireError(t *testing.T, rec *httptest.ResponseRecorder, want int) string {
	t.Helper()
	requireStatus(t, rec, want)
	body := decodeBody[map[string]string](t, rec)
	if body["error"] == "" {
		t.Fatalf("missing error body: %s", rec.Body.String())
	}
	return body["error"]
}

func (e *testEnv) assertLogsSafe(t *testing.T, forbidden ...string) {
	t.Helper()
	logText := e.logs.String()
	for _, needle := range forbidden {
		if needle != "" && strings.Contains(logText, needle) {
			t.Fatalf("logs leaked forbidden value %q: %s", needle, logText)
		}
	}
}

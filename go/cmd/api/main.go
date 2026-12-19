package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/evanhfw/loker/go/internal/aiclient"
	"github.com/evanhfw/loker/go/internal/auth"
	"github.com/evanhfw/loker/go/internal/core"
	"github.com/evanhfw/loker/go/internal/database"
	"github.com/evanhfw/loker/go/internal/email"
	jobsvc "github.com/evanhfw/loker/go/internal/jobs"
	"github.com/evanhfw/loker/go/internal/server"
	"github.com/evanhfw/loker/go/internal/storage"
	"github.com/evanhfw/loker/go/internal/telemetry"
)

func healthcheck() int {
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("http://127.0.0.1:" + port + "/healthz")
	if err != nil {
		fmt.Fprintln(os.Stderr, "healthcheck:", err)
		return 1
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		fmt.Fprintln(os.Stderr, "healthcheck: unexpected status", resp.Status)
		return 1
	}
	return 0
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		os.Exit(healthcheck())
	}

	cfg := telemetry.LoadConfig("loker-api")
	logger := telemetry.NewLogger(cfg)

	var goldPool *pgxpool.Pool
	if dsn := strings.TrimSpace(os.Getenv("GOLD_DATABASE_URL")); dsn != "" {
		pool, err := pgxpool.New(context.Background(), dsn)
		if err != nil {
			logger.Error("GOLD_DATABASE_URL is invalid; job endpoints disabled", "error_type", fmt.Sprintf("%T", err))
		} else {
			goldPool = pool
			defer pool.Close()
		}
	} else {
		logger.Info("GOLD_DATABASE_URL not set; job endpoints disabled")
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	tel, err := telemetry.Setup(ctx, cfg, telemetry.WithLogger(logger))
	if err != nil {
		logger.Error("telemetry setup failed", "error_type", fmt.Sprintf("%T", err))
		os.Exit(1)
	}

	metrics := telemetry.NewMetrics(cfg)
	var db *sql.DB
	if dsn := strings.TrimSpace(os.Getenv("DATABASE_URL")); dsn != "" {
		db, err = database.Open(dsn)
		if err != nil {
			logger.Error("database config failed", "error_type", fmt.Sprintf("%T", err))
			os.Exit(1)
		}
		metrics.RegisterDBStats(db, cfg)
		defer db.Close()
	}

	var eltDB *sql.DB
	eltDSN := strings.TrimSpace(os.Getenv("ELT_DATABASE_URL"))
	if eltDSN == "" {
		eltDSN = strings.TrimSpace(os.Getenv("GOLD_DATABASE_URL"))
	}
	if eltDSN != "" {
		eltDB, err = database.Open(eltDSN)
		if err != nil {
			logger.Error("elt database config failed; close reports and tombstones disabled", "error_type", fmt.Sprintf("%T", err))
			eltDB = nil
		} else {
			defer eltDB.Close()
		}
	} else {
		logger.Warn("ELT_DATABASE_URL is not set; close reports and tombstones disabled")
	}

	authCfg := auth.LoadConfig()
	if !authCfg.SessionSecretConfigured() {
		logger.Info("auth secrets not set; auth endpoints disabled")
	}
	var sender email.Sender
	if db != nil {
		sender = email.NewOutboxSender(db, authCfg.EmailFrom)
	} else {
		var providerName string
		sender, providerName, err = email.LoadFromEnv()
		if err != nil {
			logger.Warn("email provider not implemented; test mode enabled", "provider", providerName)
		}
	}
	var oauthProvider auth.OAuthProvider
	if authCfg.GoogleConfigured() {
		httpClient := &http.Client{Timeout: 10 * time.Second, Transport: telemetry.NewHTTPTransport(nil)}
		googleProvider, err := auth.NewGoogleProvider(authCfg.Google, httpClient)
		if err != nil {
			logger.Error("google oauth config invalid; google login disabled", "error_type", fmt.Sprintf("%T", err))
		} else {
			oauthProvider = googleProvider
		}
	} else {
		logger.Info("google oauth not configured; google login disabled")
	}
	var authStore auth.Store
	if db != nil {
		authStore = auth.NewPostgresStore(db)
	} else if authCfg.SessionSecretConfigured() {
		logger.Info("DATABASE_URL not set; auth endpoints disabled")
	}

	var coreStore *core.Store
	if db != nil {
		coreStore = core.NewStore(db)
	}
	var jobs publicJobStore
	if goldPool != nil {
		store := &pgJobStore{pool: goldPool, eltDB: eltDB}
		if db != nil {
			store.reports = jobsvc.New(db, eltDB)
		}
		jobs = store
	}
	objectStorage := storage.FromEnv(storage.WithObserver(metrics))
	var jobResolver core.JobResolver
	if jobs != nil {
		jobResolver = coreJobResolver{store: jobs}
	}
	parserVersion := strings.TrimSpace(os.Getenv("CV_PARSER_VERSION"))
	if parserVersion == "" {
		parserVersion = "rules-v1"
	}
	var aiClient *aiclient.Client
	if base := os.Getenv("AI_BASE_URL"); strings.TrimSpace(base) != "" {
		aiClient = aiclient.New(base)
	}
	var aiProxy core.AIProxy
	var coverLetterAI core.CoverLetterAI
	if aiClient != nil {
		aiProxy = aiClient
		coverLetterAI = aiClient
	}
	handler := server.NewHandler(server.Deps{
		Config:  cfg,
		Logger:  logger,
		Metrics: metrics,
		AI:      aiClient,
		DB:      db,
		RegisterRoutes: func(mux *http.ServeMux) {
			registerJobRoutes(mux, jobs, logger)
			authHandler := auth.RegisterRoutes(mux, auth.Deps{
				Config:   authCfg,
				Store:    authStore,
				Provider: oauthProvider,
				Email:    sender,
				Storage:  objectStorage,
				Logger:   logger,
			})
			if db != nil {
				unsubscribeSecret := strings.TrimSpace(os.Getenv("EMAIL_UNSUBSCRIBE_SECRET"))
				webhookSecret := strings.TrimSpace(os.Getenv("EMAIL_WEBHOOK_SECRET"))
				unsubscribe := &email.UnsubscribeHandler{
					SigningSecret: unsubscribeSecret,
					Store:         email.NewUnsubscribeStore(db),
					Logger:        logger,
				}
				unsubscribe.RegisterRoutes(mux)
				webhook := &email.ResendWebhookHandler{
					WebhookSecret: webhookSecret,
					Store:         email.NewPostgresSuppressionStore(db),
					Logger:        logger,
				}
				webhook.RegisterRoutes(mux)
			}
			appBaseURL := authCfg.BaseURL
			if appBaseURL == "" {
				appBaseURL = strings.TrimRight(strings.TrimSpace(os.Getenv("PUBLIC_APP_ORIGIN")), "/")
			}
			core.RegisterRoutes(mux, core.Deps{
				Auth:               authHandler,
				Store:              coreStore,
				Jobs:               jobResolver,
				AI:                 aiProxy,
				CoverLetterAI:      coverLetterAI,
				Storage:            objectStorage,
				ParserVersion:      parserVersion,
				AppBaseURL:         appBaseURL,
				EmailFrom:          authCfg.EmailFrom,
				TailorAI:           aiclient.NewTailor(os.Getenv("AI_BASE_URL")),
				Logger:             logger,
				Metrics:            metrics,
				Limits:             core.LoadLimits(),
				DisableReportRoute: true,
			})
		},
	})

	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	srv := &http.Server{
		Addr:              ":" + port,
		Handler:           handler,
		ReadHeaderTimeout: 5 * time.Second,
		ErrorLog:          slog.NewLogLogger(logger.Handler(), slog.LevelError),
	}

	errCh := make(chan error, 1)
	go func() {
		logger.Info("loker-api listening", "port", port)
		errCh <- srv.ListenAndServe()
	}()

	select {
	case <-ctx.Done():
	case err := <-errCh:
		if err != nil && !errors.Is(err, http.ErrServerClosed) {
			logger.Error("server failed", "error_type", fmt.Sprintf("%T", err))
			shutdown(context.Background(), srv, tel, logger)
			os.Exit(1)
		}
	}

	shutdown(context.Background(), srv, tel, logger)
	logger.Info("loker-api stopped")
}

func shutdown(ctx context.Context, srv *http.Server, tel *telemetry.Telemetry, logger *slog.Logger) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	if err := srv.Shutdown(ctx); err != nil {
		logger.Error("shutdown failed", "error_type", fmt.Sprintf("%T", err))
	}
	if err := tel.Shutdown(ctx); err != nil {
		logger.Error("telemetry shutdown failed", "error_type", fmt.Sprintf("%T", err))
	}
}

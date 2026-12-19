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
	"github.com/evanhfw/loker/go/internal/database"
	"github.com/evanhfw/loker/go/internal/server"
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

	var jobs publicJobStore
	if dsn := strings.TrimSpace(os.Getenv("GOLD_DATABASE_URL")); dsn != "" {
		pool, err := pgxpool.New(context.Background(), dsn)
		if err != nil {
			logger.Error("GOLD_DATABASE_URL is invalid; job endpoints disabled", "error_type", fmt.Sprintf("%T", err))
		} else {
			defer pool.Close()
			jobs = &pgJobStore{pool: pool}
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

	handler := server.NewHandler(server.Deps{
		Config:  cfg,
		Logger:  logger,
		Metrics: metrics,
		AI:      aiclient.New(os.Getenv("AI_BASE_URL")),
		DB:      db,
		RegisterRoutes: func(mux *http.ServeMux) {
			registerJobRoutes(mux, jobs, logger)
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

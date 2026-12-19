package telemetry

import (
	"database/sql"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
)

// Metrics owns the Prometheus registry and Loker HTTP/DB collectors.
type Metrics struct {
	Registry      *prometheus.Registry
	requests      *prometheus.CounterVec
	duration      *prometheus.HistogramVec
	storageErrors *prometheus.CounterVec
	abuseEvents   *prometheus.CounterVec
}

// NewMetrics creates a registry with service/env labels on every series.
func NewMetrics(cfg Config) *Metrics {
	labels := prometheus.Labels{"service": cfg.Service, "env": cfg.Env}
	registry := prometheus.NewRegistry()
	m := &Metrics{
		Registry: registry,
		requests: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name:        "loker_http_requests_total",
			Help:        "Total HTTP requests handled by Loker services.",
			ConstLabels: labels,
		}, []string{"method", "route", "status"}),
		duration: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name:        "loker_http_request_duration_seconds",
			Help:        "HTTP request duration in seconds.",
			Buckets:     []float64{0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10},
			ConstLabels: labels,
		}, []string{"method", "route"}),
	}
	m.storageErrors = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name:        "loker_storage_errors_total",
		Help:        "Object storage operation errors by operation and safe error code.",
		ConstLabels: labels,
	}, []string{"operation", "code"})
	m.abuseEvents = prometheus.NewCounterVec(prometheus.CounterOpts{
		Name:        "loker_abuse_events_total",
		Help:        "Abuse guardrail triggers by safe guardrail and outcome labels.",
		ConstLabels: labels,
	}, []string{"guardrail", "outcome"})
	registry.MustRegister(m.requests, m.duration, m.storageErrors, m.abuseEvents)
	return m
}

// ObserveHTTP records one request. route must be a low-cardinality template.
func (m *Metrics) ObserveHTTP(method, route string, status int, duration time.Duration) {
	if route == "" {
		route = "unmatched"
	}
	m.requests.WithLabelValues(method, route, strconv.Itoa(status)).Inc()
	m.duration.WithLabelValues(method, route).Observe(duration.Seconds())
}

// RecordStorageError increments the safe storage error counter. Never pass keys,
// URLs, or credentials as labels.
func (m *Metrics) RecordStorageError(operation, code string) {
	if operation == "" {
		operation = "unknown"
	}
	if code == "" {
		code = "storage_error"
	}
	m.storageErrors.WithLabelValues(operation, code).Inc()
}

// RecordAbuse increments the abuse guardrail counter with safe labels only.
func (m *Metrics) RecordAbuse(guardrail, outcome string) {
	if guardrail == "" {
		guardrail = "unknown"
	}
	if outcome == "" {
		outcome = "blocked"
	}
	m.abuseEvents.WithLabelValues(guardrail, outcome).Inc()
}

// Handler returns the Prometheus scrape handler.
func (m *Metrics) Handler() http.Handler {
	return promhttp.HandlerFor(m.Registry, promhttp.HandlerOpts{})
}

// RoutePattern extracts a low-cardinality route label from a ServeMux pattern.
func RoutePattern(pattern, path string) string {
	if pattern != "" {
		if i := strings.IndexByte(pattern, ' '); i >= 0 {
			pattern = pattern[i+1:]
		}
		if pattern != "" {
			return pattern
		}
	}
	if path == "/" {
		return "/"
	}
	return "unmatched"
}

type dbStatsCollector struct {
	db    *sql.DB
	desc  map[string]*prometheus.Desc
	label prometheus.Labels
}

// RegisterDBStats adds sql.DB pool gauges for the configured database.
func (m *Metrics) RegisterDBStats(db *sql.DB, cfg Config) {
	c := &dbStatsCollector{db: db, label: prometheus.Labels{"service": cfg.Service, "env": cfg.Env}}
	c.desc = map[string]*prometheus.Desc{
		"open":   prometheus.NewDesc("loker_db_connections_open", "Open Postgres connections.", nil, c.label),
		"in_use": prometheus.NewDesc("loker_db_connections_in_use", "Postgres connections currently in use.", nil, c.label),
		"idle":   prometheus.NewDesc("loker_db_connections_idle", "Idle Postgres connections.", nil, c.label),
		"max":    prometheus.NewDesc("loker_db_connections_max", "Configured maximum open Postgres connections.", nil, c.label),
	}
	m.Registry.MustRegister(c)
}

func (c *dbStatsCollector) Describe(ch chan<- *prometheus.Desc) {
	for _, d := range c.desc {
		ch <- d
	}
}

func (c *dbStatsCollector) Collect(ch chan<- prometheus.Metric) {
	s := c.db.Stats()
	ch <- prometheus.MustNewConstMetric(c.desc["open"], prometheus.GaugeValue, float64(s.OpenConnections))
	ch <- prometheus.MustNewConstMetric(c.desc["in_use"], prometheus.GaugeValue, float64(s.InUse))
	ch <- prometheus.MustNewConstMetric(c.desc["idle"], prometheus.GaugeValue, float64(s.Idle))
	ch <- prometheus.MustNewConstMetric(c.desc["max"], prometheus.GaugeValue, float64(s.MaxOpenConnections))
}

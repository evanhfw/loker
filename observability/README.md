# Observability assets

Committed configuration for Loker monitoring (Grafana dashboard, Prometheus
alerts/scrape example, Alloy log parsing). See
[`docs/observability.md`](../docs/observability.md) for endpoints, environment
variables, PII rules, and verification steps.

- `grafana/dashboards/loker.json` — Grafana dashboard `Loker` (uid `loker`).
- `grafana/dashboards/loker-pipeline.json` — ELT data-quality dashboard (uid
  `loker-pipeline`, Postgres datasource `loker`): description coverage baseline/trend,
  status mix, duplicate clusters, source yield trend/summary.
- `grafana/provisioning/dashboards/loker.yaml` — file provider for the dashboard.
- `prometheus/rules/loker-alerts.yml` — service down, 5xx, queue backlog, storage errors, LLM spend cap alerts.
- ELT data-quality alerts are exception-only via `loker-pipeline check-alerts`:
  `jd_coverage_low`, `jd_coverage_drop`, and `source_yield_drop` (documented in
  `elt/README.md` and `docs/observability.md`).
- `prometheus/tests/loker-alerts.test.yml` — promtool unit test for the alert rules.
- `prometheus/scrape-loker.yml` — example scrape config for all five services.
- `alloy/loker-logs.alloy` — `loki.process` snippet for `service`/`env` labels and trace metadata.

On the host, merge these into the existing Grafana/Prometheus/Alloy configs
(no secrets belong in this folder). Validate the alert rules with:

```bash
promtool check rules observability/prometheus/rules/loker-alerts.yml
promtool test rules observability/prometheus/tests/loker-alerts.test.yml
```

# Docs

- [`architecture.md`](architecture.md) — stack, runtime topology, security, observability.
- [`motion.md`](motion.md) — animation guidelines for public site and app.
- [`containers.md`](containers.md) — multi-stage distroless Dockerfiles, image build contracts and smoke-test results.
- [`database.md`](database.md) — `pg-shared` app databases, least-privilege roles, migrations, backups/restore.
- [`public-job-contract.md`](public-job-contract.md) — `gold.public_job` fields/types, status/dedupe policy, privacy boundary, grants and Go/web/Python consumer contract.
- [`jd-extraction.md`](jd-extraction.md) — structured JD extractor schema, taxonomy, cache, public contract and validation.
- [`housekeeping.md`](housekeeping.md) — reversible ELT housekeeping audit/apply, backup/restore, lineage and retention.
- [`source-evaluation.md`](source-evaluation.md) — seasonal/blocked source evaluation and HN Who's Hiring adapter rationale.
- [`embeddings.md`](embeddings.md) — OVMS embeddings on z6, batch sync/auth to sumo Postgres (`loker_vectors`), canonical text/cache, schedule, fallback, monitoring and benchmark.
- [`cv-parsing.md`](cv-parsing.md) — Postgres CV parse queue contract, R2 fetch/retention, deterministic PDF/DOCX fact proposals, retries/dead-letter, metrics/traces and staging smoke test.
- [`cover-letter.md`](cover-letter.md) — grounded cover letter generation, fact verifier, versioning/restore, selectable-text PDF export, privacy/guardrails and API/UI contract.
- [`email.md`](email.md) — transactional email provider decision (Resend), sending-domain SPF/DKIM/DMARC setup, outbox/unsubscribe/suppression contract, staging capture mode, metrics/logs and live verification runbook.
- [`deployment.md`](deployment.md) — staging/production Compose deploy, promotion, rollback, routing and resource budget.
- [`observability.md`](observability.md) — OTLP endpoints, telemetry env vars, metrics/log/alert catalog, dashboard provisioning, local disable.
- [`security.md`](security.md) — threat model, XSS/prompt-injection/upload/quota guardrails, privacy lifecycle, PII redaction, and staging security checklist ([`../SECURITY.md`](../SECURITY.md) reporting path).
- [`qa.md`](qa.md) — test pyramid, shared synthetic fixtures, test DB lifecycle, Playwright e2e/accessibility smoke, AI eval harness (factuality/injection/matching/summary), perf/Lighthouse budgets, beta exit thresholds and recorded results.
- [`object-storage.md`](object-storage.md) — private Cloudflare R2 buckets, keys/presigned URLs, lifecycle/CORS, and encrypted offsite backups.
- [`runbooks/deploy.md`](runbooks/deploy.md) — build, staging auto-deploy, production promotion by SHA, health checks, rollback.
- [`runbooks/backup-restore.md`](runbooks/backup-restore.md) — pg-shared dump location/timer, scratch restore test, R2 encrypted offsite backup/restore.
- [`runbooks/observability.md`](runbooks/observability.md) — Grafana/Tempo/Loki/Prometheus endpoints, OTLP ports, dashboards/alerts, trace/log checks.
- [`runbooks/incidents.md`](runbooks/incidents.md) — first response for DB down, OVMS down, queue stuck, LLM spend kill-switch, leaked credentials.
- [`runbooks/secrets.md`](runbooks/secrets.md) — rotation, emergency revocation, history scrub/archive, GitHub security settings and public-repo/Actions-log checks; no values.
- [`env-inventory.md`](env-inventory.md) — variable names per host/repo, owning service, host-local paths (mode 600), rotation notes; no values.

Work items live in GitHub Issues.

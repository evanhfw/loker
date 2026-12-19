# Job + profile embeddings (OVMS on z6, vectors on sumo-jkt)

Issue [#12](https://github.com/evanhfw/loker/issues/12). Embedding is the
zero-API-cost matching foundation: OVMS on **z6** serves
`OpenVINO/Qwen3-Embedding-0.6B-int8-ov` (1024-dim, GPU), and vectors are stored
in **sumo-jkt `pg-shared`** so web/API request paths never depend on a z6
tunnel.

## Decision: batch sync job on z6 pushes to sumo Postgres

Chosen option: **batch sync job on z6 pushing via a private Tailscale/SSH path**
(not a per-request z6 endpoint).

```
gold.public_job + loker_vectors.profile_source
          │  on z6 (ELT host)
          ▼
  loker-pipeline embed
    ├─ OVMS local:  http://127.0.0.1:18000/v1/embeddings  (never exposed publicly)
    ├─ hash canonical text, skip unchanged rows
    └─ upsert via LOKER_VECTORS_DSN (role loker_embed_sync) over Tailscale/SSH
          │
          ▼
sumo-jkt pg-shared: loker_app / loker_app_staging
  schema loker_vectors: job_embedding, profile_embedding, sync_run
          │
          ▼
Go API / Python AI / web read vectors from local sumo Postgres (no z6 call)
```

Why this option:

- z6 only serves the model; sumo API/web never make a request-time call to z6.
- The sync job runs where OVMS is local (`127.0.0.1:18000`) and only needs a
  narrow Postgres write role to sumo, not a public OVMS endpoint.
- Existing ELT/dbt runs on z6 already read `gold.public_job` and write to
  `pg-shared`; the batch job fits that runtime.

### Firewall, network and authentication

- **OVMS**: keep bound to `127.0.0.1:18000` on z6. Do not `tailscale serve` it,
  do not publish port `18000` in a firewall/Cloudflare Tunnel, and do not expose
  it to the LAN or public internet.
- **z6 → sumo Postgres**: `LOKER_VECTORS_DSN` (host-local env file mode `600` on
  z6) connects to sumo `pg-shared` over Tailscale or an SSH local-forward
  (e.g. `ssh -N -L 127.0.0.1:5433:127.0.0.1:5433 sumo-jkt` over the tailnet).
  `pg-shared` port `5433` must remain loopback or tailnet-only; no public
  firewall rule. Prefer `sslmode=require` when connecting over the tailnet IP;
  `sslmode=disable` is only acceptable through a loopback SSH tunnel.
- **Authentication**: dedicated least-privilege Postgres roles
  `loker_embed_sync` (prod) / `loker_embed_sync_staging` (staging), created by
  `db/bootstrap.sql`. They get `CONNECT` on the matching app DB, `USAGE` on
  schema `loker_vectors`, read/write on the three vector tables, and `SELECT` on
  the owner-privilege view `loker_vectors.profile_source` only. They have no
  `app.*` base-table, ELT, admin, or superuser access. Passwords are set on the
  host with `psql \password` and stay in `Z6_ELT_ENV` mode `600`; never commit,
  log, or pass secrets in command arguments.
- **Tailnet policy**: restrict tailnet access to `pg-shared` from z6/sumo tags
  only; deploy SSH/Tailscale ACLs as with other hosts (see
  [`deployment.md`](deployment.md)).
- **Secrets in env only**: `LOKER_VECTORS_DSN`, `LOKER_PG_DSN`, and Telegram
  credentials are read from the z6 host env; `.env.example` contains names and
  placeholders only.

## Schema (`db/migrations/0003_embeddings.sql`)

Applied per app database by `go/cmd/migrate` as the env owner role. All DDL is
idempotent (`IF NOT EXISTS`, `CREATE OR REPLACE VIEW`, guarded grants).

| Object | Columns / purpose |
| --- | --- |
| `loker_vectors.job_embedding` | `job_key` PK, `model`, `model_version`, `dim` (`CHECK 1024`), `content_hash`, `embedding` (`vector(1024)` when pgvector is present, else `double precision[]` with `cardinality = 1024`), `embedded_at`, `updated_at` |
| `loker_vectors.profile_embedding` | `user_id` PK/FK `app.users` `ON DELETE CASCADE`, same model/version/dim/hash/embedding columns |
| `loker_vectors.sync_run` | One row per batch run: status (`running`/`ok`/`failed`), timestamps, job/profile seen/embedded/skipped/pruned counts, embedding calls/batches, avg/max latency, safe `error_kind`/`error`, `meta` JSONB |
| `loker_vectors.profile_source` | Owner-privilege view over active `app.users` + profile/preference/verified experience summary. Exposes no email/phone/CV/raw resume columns; only the sync role has `SELECT` |

### pgvector availability and fallback

`pg-shared` currently does not have pgvector installed; do not assume it is
present. `db/bootstrap.sql` attempts `CREATE EXTENSION IF NOT EXISTS vector` as
superuser in `loker_app`, `loker_app_staging`, and `loker` when the extension is
available. Migration `0003_embeddings.sql` also checks:

1. If `pg_available_extensions` lists `vector` and it is not enabled, it tries to
   enable it (requires superuser; failure is caught and falls back).
2. If `pg_extension` has `vector`, tables get `vector(1024)` and an HNSW cosine
   index is attempted (`vector_cosine_ops` requires pgvector >= 0.5; failure
   leaves the table usable without the ANN index).
3. Otherwise tables use `double precision[]` + 1024-dimension check. The sync
   code detects the column type from `information_schema.columns` and casts
   literals accordingly (`::vector` vs `::double precision[]`).

Verify on sumo-jkt after infra installs/enables pgvector:

```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
-- As superuser on the pg-shared instance, if not yet present:
-- CREATE EXTENSION IF NOT EXISTS vector;
```

If pgvector is enabled **after** fallback tables already exist, do not drop
production data blindly: a follow-up migration should convert the column type
and backfill. Until then the array fallback remains fully usable by the sync job.
Matching can use PostgreSQL full-text (`tsvector`/`ts_rank`) + JSONB skill
overlap when vectors are missing or ANN search is unavailable.

### Grants

`loker_api*`, `loker_ai*`, and `loker_web_ro*` receive `USAGE` on
`loker_vectors` and `SELECT` on `job_embedding`, `profile_embedding`, and
`sync_run` so they query vectors locally in sumo. Only `loker_embed_sync*` can
insert/update/delete vector rows and `sync_run`, and it has no writes to `app.*`.

## Canonical text and cache/versioning

Canonical text is deterministic, public-safe, and never includes `description`
(raw JD) or private profile columns:

- **Job** (`elt/loker_pipeline/embeddings.py:canonical_job_text`):
  `title | role | skills | requirements`
  - `title`: `gold.public_job.title`
  - `role`: `role_family` + `level` (space-separated, empty parts omitted)
  - `skills`: sorted lowercase distinct `skill_tags`
  - `requirements`: safe public `summary` (future `requirements` field wins if
    present). Raw JD text is deliberately ignored.
- **Profile** (`canonical_profile_text`):
  `target_role | skills | experience_summary`
  - `target_role`: unique `headline`, `role_families`, `preferred_functions`,
    `preferred_level` from `loker_vectors.profile_source`
  - `skills`: sorted lowercase distinct profile + preference skills
  - `experience_summary`: `experience_summary` (profile summary or verified
    summary/experience facts; never email/name/CV file).

`content_hash = sha256(canonical_text)`. A row is skipped when its stored
`(model, model_version, dim, content_hash)` already matches the current run.
Changing text, model, model version (`OVMS_MODEL_VERSION`, default `v1`), or
dimension re-embeds only affected rows. Upserts use
`INSERT ... ON CONFLICT (job_key|user_id) DO UPDATE`, so retries and reruns are
idempotent. Source rows no longer present in `gold.public_job` /
`profile_source` are pruned after a successful read when the source set is
non-empty (a transient empty source does not wipe the vector store). Rerunning
with no changes makes `embedding_calls = 0` (no OVMS requests).

## Profile embedding on change

The sync job reads `loker_vectors.profile_source` every scheduled run (every 15
minutes), computes the canonical text/hash for each active user, and embeds only
new/changed profiles. Changes made through the app/Go API are therefore picked
up within one sync interval; reverted or unchanged fields do not trigger extra
calls. Profile deletion cascades via the `app.users` FK. No request path blocks
on OVMS.

## Sync schedule and CLI

On z6 (host runtime `~/developer/personal/loker/elt`):

```bash
cd ~/developer/personal/loker/elt
uv run loker-pipeline embed                 # jobs + profiles, default batch 16
uv run loker-pipeline embed --scope jobs    # jobs only
uv run loker-pipeline embed --scope profiles
uv run loker-pipeline embed --batch-size 16 --timeout 30 --retries 2
```

`loker-pipeline embed` takes advisory lock `7391468` (separate from the
nightly/digest lock), reads `gold.public_job` from the ELT DB
(`LOKER_PG_DSN`), reads profiles and writes vectors via `LOKER_VECTORS_DSN`,
and prints a JSON summary with counts and latency (never text). `OVMS_ENDPOINT`
defaults to `http://127.0.0.1:18000`; `OVMS_MODEL` defaults to
`OpenVINO/Qwen3-Embedding-0.6B-int8-ov`.

Systemd units live in `elt/systemd/loker-embed.{service,timer}` and run every 15
minutes (`OnCalendar=*-*-* *:00/15:00`, `Persistent=true`). Install on z6 with
the host env loaded from its mode-`600` file (never print values):

```bash
cd ~/developer/personal/loker/elt
uv sync
cp systemd/loker-embed.service systemd/loker-embed.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now loker-embed.timer
systemctl --user list-timers loker-embed.timer
journalctl --user -u loker-embed.service -n 20 --no-pager
```

Nightly/digest do not fail if embedding sync is down; the timer catches up on
the next run. Manual runs are safe due to content-hash caching and upserts.

## Failure behavior, retries and fallback

OVMS calls use timeouts (`--timeout`, default 30s) and retry transient failures
(connection errors, timeouts, HTTP 429/5xx, invalid transient responses) with
exponential backoff (`--retries`, default 2 retries; backoff 0.5s, 1s, ...).
Non-retryable responses (4xx, malformed payload, wrong dimension/count) fail
immediately. Responses are validated (count matches input, indexes valid, each
vector 1024 finite floats) before any upsert.

On terminal failure:

- Batches already committed remain; failed batch rows are untouched and the
  previous vector for each changed row is preserved (no partial overwrite).
- `loker_vectors.sync_run` records `status='failed'`, counts, latency so far,
  `error_kind`, and a short safe `error` (no job/profile text).
- Telegram alert `embedding_sync_failed` is sent via the existing ELT
  exception-only alert path (deduped per hour; missing token logged in
  `ops.alert_log` like other alerts).
- The next 15-minute run retries only rows still missing/changed.
- Matching reads local vectors; while OVMS/sync is failing, existing vectors
  remain usable and missing vectors fall back to full-text/keyword + skill
  overlap. Public job browsing never depends on OVMS.

## Monitoring

Every run records `loker_vectors.sync_run`; no raw JD/profile text is logged or
stored in vectors tables. Example read-only queries on sumo (use
`loker_web_ro` / `loker_web_ro_staging`):

```sql
-- Latest run counts, failures and embedding latency
SELECT id, status, started_at, finished_at,
       jobs_seen, jobs_embedded, jobs_skipped, jobs_pruned,
       profiles_seen, profiles_embedded, profiles_skipped,
       embedding_calls, avg_embedding_latency_ms, max_embedding_latency_ms,
       error_kind
FROM loker_vectors.sync_run
ORDER BY id DESC LIMIT 10;

-- Counts in vector store
SELECT 'jobs' AS kind, count(*) AS vectors,
       count(*) FILTER (WHERE model = 'OpenVINO/Qwen3-Embedding-0.6B-int8-ov') AS model_ok
FROM loker_vectors.job_embedding
UNION ALL
SELECT 'profiles', count(*),
       count(*) FILTER (WHERE model = 'OpenVINO/Qwen3-Embedding-0.6B-int8-ov')
FROM loker_vectors.profile_embedding;

-- Lag: time since last successful sync and failures in last 24 hours
SELECT now() - max(finished_at) FILTER (WHERE status = 'ok') AS last_ok_lag,
       count(*) FILTER (WHERE status = 'failed'
                        AND started_at > now() - interval '24 hours') AS failures_24h
FROM loker_vectors.sync_run;

-- Stale/failing sync runs in the last 24 hours
SELECT id, status, started_at, jobs_embedded, profiles_embedded, error_kind
FROM loker_vectors.sync_run
WHERE status <> 'ok' AND started_at > now() - interval '24 hours'
ORDER BY id DESC LIMIT 20;
```

Alerting is exception-only: failures raise Telegram `embedding_sync_failed`
(deduped) and the timer systemd unit exit code is non-zero. Review
`journalctl --user -u loker-embed.service` and the latest `sync_run` row when
lag grows or failures repeat. Add the `loker` app DB as a Grafana Postgres
datasource if panels are wanted later; metrics stay safe (counts/latency only).

## Querying vectors locally in sumo (no z6 request dependency)

With pgvector enabled, local API/AI SQL can rank cosine similarity directly:

```sql
SELECT j.job_key, 1 - (j.embedding <=> $1::vector) AS cosine
FROM loker_vectors.job_embedding j
ORDER BY j.embedding <=> $1::vector
LIMIT 100;
```

Without pgvector, read `embedding` as `double precision[]` and compute
similarity in the application or use the full-text/keyword fallback until infra
enables the extension. Go API connects with `DATABASE_URL` (`loker_api*`) and
Python worker with `QUEUE_DATABASE_URL` (`loker_ai*`); both roles have local
`SELECT` on `loker_vectors` and no OVMS call in any HTTP request path.

## Benchmark (health + sample embedding)

`loker-pipeline embed-benchmark` calls `GET /v1/models` and synthetic sample
`POST /v1/embeddings` requests (never real JD/profile text), prints JSON with
`healthy`, `latency_ms` avg/min/max, `batches_ok`, `succeeded`, `failures`,
`error_kinds`, and `throughput_texts_per_sec`. It exits non-zero if unhealthy or
any sample fails.

From z6 (local OVMS):

```bash
cd ~/developer/personal/loker/elt
uv run loker-pipeline embed-benchmark --samples 5 --batch-size 1
```

From sumo-jkt over the private tailnet, open a loopback SSH forward to z6 (never
expose OVMS publicly) and run health + synthetic sample benchmark against the
forwarded endpoint:

```bash
# terminal 1 on sumo-jkt (tailnet only)
ssh -N -L 127.0.0.1:18000:127.0.0.1:18000 z6

# terminal 2 on sumo-jkt — health (model list)
curl -fsS -m 5 http://127.0.0.1:18000/v1/models \
  | python3 -c 'import json,sys; print([m.get("id") for m in json.load(sys.stdin).get("data", [])])'

# sample embedding (synthetic text only; summarize dimensions, don't dump vectors)
curl -fsS -m 30 http://127.0.0.1:18000/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"model":"OpenVINO/Qwen3-Embedding-0.6B-int8-ov","input":["loker embedding benchmark sample 1"]}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); e=d["data"][0]["embedding"]; print({"dim": len(e), "model": d.get("model")})'

# optional repeatable script (checkout or copy of elt/ on sumo, or run on z6)
cd ~/developer/personal/loker/elt
OVMS_ENDPOINT=http://127.0.0.1:18000 uv run loker-pipeline embed-benchmark --samples 5 --batch-size 1
```

Record measured throughput/latency in the deployment issue after running on the
host (command output is JSON counts/latency only; curl pipes summarize without
printing vectors). The local z6 baseline noted in `elt/TODO.md` is ~40–50 ms per
embedding; treat from-sumo numbers as network-dependent. Failure behavior: health
or sample failure returns non-zero curl exit / `healthy=false` / `failures>0`;
timeouts hang up to `-m`/`--timeout` and retryable sync errors back off and
retry next schedule without partial writes.

## Rollout checklist (live hosts; do not run in CI)

1. **sumo superuser**: re-run `db/bootstrap.sql` (creates
   `loker_embed_sync*` roles and attempts pgvector extension), set passwords with
   `\password` interactively, keep them host-local.
2. **sumo owner env** (`STAGING_OWNER_ENV` / `PROD_OWNER_ENV`):
   `cd go && go run ./cmd/migrate` applies `0003_embeddings.sql` to the app DB.
   Verify schema/grants with `\dp loker_vectors.*`.
3. **z6 `Z6_ELT_ENV`** (mode `600`): add `LOKER_VECTORS_DSN` using
   `loker_embed_sync` / `loker_embed_sync_staging` over Tailscale/SSH, plus
   optional `OVMS_ENDPOINT` (default `http://127.0.0.1:18000`), `OVMS_MODEL`,
   `OVMS_MODEL_VERSION`.
4. **z6**: install/enable `loker-embed.timer`; run one manual
   `loker-pipeline embed` and inspect its safe JSON summary + `sync_run`.
5. **Verify acceptance**: compare active public job count vs
   `loker_vectors.job_embedding` count, insert/use test profiles (fixture shape in
   `elt/tests/fixtures/embedding_profiles.json`; test users in staging only), run
   `embed` twice and confirm second run reports `embedding_calls=0`,
   `jobs_skipped`/`profiles_skipped` equal seen, with 1024-dim rows; query from
   sumo with `loker_api`/`loker_web_ro` and confirm no z6 network call is needed.
6. **Benchmark**: run `embed-benchmark` from z6 and from sumo via the SSH
   forward above; record latency/throughput/failure observations.

## Offline tests

`elt/tests/test_embeddings.py` uses mocked OVMS responses and fake Postgres
cursors (no network/live DB): canonical job/profile text safety, retry/backoff,
dimension validation, idempotent rerun with zero extra calls, changed-only
re-embed, model-version re-embed, OVMS-down failed run/alert/preserved vectors,
array fallback, pruning, and benchmark reporting.

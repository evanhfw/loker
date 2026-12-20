# Private object storage (Cloudflare R2) and offsite backups (#26)

R2 stores private user CV bytes, generated PDFs/exports, and encrypted offsite
Postgres backups. Buckets are **private** (no `r2.dev` public development URL,
no public custom domain, no public bucket policy). Clients receive only
short-lived presigned URLs; raw CV bytes never enter Postgres or logs.

## Ownership and account structure

- **Cloudflare account / Loker project owner:** Evan (`@evanhfw`), host admin on
  sumo-jkt. Account ID, endpoint, and API tokens are stored only in host-local
  env files (mode `600`); this document lists variable names only.
- **One Cloudflare R2 bucket set per environment** under the same Loker project
  account (separate buckets, never shared between staging and production):

| Environment | CV bucket | Exports bucket | Backup bucket | Host env files |
| --- | --- | --- | --- | --- |
| Staging | `loker-cvs-staging` | `loker-exports-staging` | `loker-backups-staging` | `/opt/loker-staging/.env` (runtime), `/home/ubuntu/loker-backup.env` (backup, mode `600`) |
| Production | `loker-cvs` | `loker-exports` | `loker-backups` | `/opt/loker/.env` (runtime), `/home/ubuntu/loker-backup.env` (backup, mode `600`) |

The actual names come from `R2_BUCKET_CVS`, `R2_BUCKET_EXPORTS`, and
`R2_BUCKET_BACKUPS` in each host env file; `.env.example` shows the production
defaults. Staging overrides with the `-staging` names.

- **Scoped API tokens per environment** (Cloudflare dashboard → R2 → Manage API
  tokens):
  - Runtime token (`R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY`): object
    read/write only on that environment's CV and exports buckets. It has no
    backup bucket access.
  - Backup token (`R2_BACKUP_ACCESS_KEY_ID` / `R2_BACKUP_SECRET_ACCESS_KEY`):
    object read/write on that environment's backup bucket only.
  - Admin/operator token: used interactively from an operator workstation via
    the host env loaded in a shell for `r2_admin apply`/`verify`; never shipped
    to application containers. Use a separate scoped token or the environment
    runtime token only for its own buckets.

Runtime env names (all host-local, mode `600`): `R2_ACCOUNT_ID`, `R2_ENDPOINT`,
`R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET_CVS`,
`R2_BUCKET_EXPORTS`, `R2_STORAGE_MODE`, `R2_SIGNED_URL_TTL_SECONDS`,
`R2_CORS_ORIGINS`, `R2_CV_RETENTION_DAYS`, `R2_EXPORT_RETENTION_DAYS`.

Backup env names (`/home/ubuntu/loker-backup.env`, mode `600`; not the app
runtime `.env` unless explicitly merged): `APP_ENV`, `R2_STORAGE_MODE`,
`R2_BACKUP_ENABLED`, `R2_BACKUP_ACCESS_KEY_ID`,
`R2_BACKUP_SECRET_ACCESS_KEY`, `R2_BUCKET_BACKUPS`, `R2_BACKUP_PREFIX`,
`R2_BACKUP_ENCRYPTION_RECIPIENT`, `R2_BACKUP_IDENTITY_FILE`,
`R2_BACKUP_RETENTION_DAYS`, `R2_BACKUP_MAX_DUMP_MB`, `BACKUP_DATABASES`,
`BACKUP_PG_HOST`, `BACKUP_PG_PORT`, `BACKUP_PG_USER`. The age identity file
(default `/home/ubuntu/.config/loker/backup-age-identity.txt`) is host-local
mode `600`; only the age public key belongs in the recipient variable.

Full secret inventory/rotation steps: [`env-inventory.md`](env-inventory.md)
and [`runbooks/secrets.md`](runbooks/secrets.md). Never commit, log, or paste
object keys, signed URLs, dumps, or credentials.

## Modes and feature flags

`R2_STORAGE_MODE` controls every Go/Python storage adapter:

| Value | Behavior |
| --- | --- |
| `test` (default) | In-memory adapter; no network calls. Used by local dev/CI and unit tests. |
| `live` | R2 S3 API via SigV4. Requires endpoint/account and scoped credentials; incomplete config fails closed with `storage_unconfigured`. |
| `disabled` | Every storage operation fails closed with `storage_disabled`; billing/network work is not attempted. |

Staging and production host env files **must** set `R2_STORAGE_MODE=live`;
`deploy/compose.*.yml` pass it through (default `test` so a missing host setting
never silently touches live buckets). Staging/prod smoke scripts also refuse to
run unless mode is `live` and `APP_ENV=staging` with `--confirm-staging`.
Offsite backups additionally require `R2_BACKUP_ENABLED=true`; while false the
backup command is a successful no-op, and in `test` mode it never shells out or
uploads.

## Object key scheme, validation, and signed URLs

Keys are generated server-side and always user-scoped:

- CVs: `cvs/{user_id}/{uuid}.{pdf|docx}` — MIME `application/pdf` or DOCX, size
  1..2,097,152 bytes (`CV_DELETE_RAW_AFTER_PARSE=true` deletes the raw object
  after a successful parse and clears `app.cv_document.r2_object_key`, setting
  `raw_deleted_at`).
- Exports: `exports/{user_id}/{uuid}.{pdf|docx|zip|json|txt}` — max 10 MiB.
- Backups: `backups/{R2_BACKUP_PREFIX}/{env}/{database}/{timestamp}.dump.age` —
  age-encrypted custom-format dump, max `R2_BACKUP_MAX_DUMP_MB` (default 256).

Python (`python/src/loker_ai/object_storage.py`) and Go
(`go/internal/storage/storage.go`) implement the same contract:

- `build_object_key` / `BuildObjectKey` validates UUID user/object IDs, kind,
  and content type; `validate_owned_key` / `ValidateOwnedKey` rejects other
  users' prefixes, traversal, and unsafe characters.
- `validate_upload` / `ValidateUpload` enforces allowed content types and size
  before bytes are sent or presigned.
- `presign_put` / `PresignPut` returns a presigned PUT with required signed
  headers `Content-Type` and `If-None-Match: *` (no overwrite of an existing
  object). `presign_get` / `PresignGet` returns a presigned GET.
- Signed URL TTL is clamped to 30..900 seconds, default 300
  (`R2_SIGNED_URL_TTL_SECONDS`). URLs are never logged.
- API routes `POST /v1/me/cvs/{id}/upload-url` and
  `POST /v1/me/cvs/{id}/download-url` authenticate the owner, enforce CSRF, and
  return `404` for another user's CV. `DELETE /v1/me/cvs/{id}` deletes the R2
  object after metadata soft-delete; `POST /v1/auth/account/delete` removes all
  objects under the user's CV/export prefixes (failed deletes are counted and
  retried by orphan cleanup).
- Raw bytes are never stored in Postgres, returned in metadata/export, or
  logged. Error logs/metrics carry only operation and safe code.

## Bucket provisioning, private access, CORS, and lifecycle

Create the three buckets per environment once (Cloudflare dashboard or
`wrangler r2 bucket create <name>` on an operator workstation; do not enable
public access / `r2.dev` / public custom domains). Then apply CORS/lifecycle
from the host env file and verify private policy + config. No live command is
run from this repo checkout:

```bash
cd python
# Offline plan: bucket names, lifecycle, CORS origins; no network, no secrets.
set -a; . /opt/loker-staging/.env; set +a
uv run --frozen python -m loker_ai.r2_admin plan

# Apply/verify: requires R2_STORAGE_MODE=live and host-only scoped credentials.
R2_STORAGE_MODE=live uv run --frozen python -m loker_ai.r2_admin apply
R2_STORAGE_MODE=live uv run --frozen python -m loker_ai.r2_admin verify
# Repeat in the production host env for production buckets.
```

For operator `apply`/`verify`, load a host-only mode `600` env with a token that
can manage all three buckets in that environment (CV/exports/backups) and the
`R2_BUCKET_*` names + `R2_CORS_ORIGINS`; the application runtime token is scoped
only to CV/exports and is not expected to manage backups. The backup timer uses
its separate backup-bucket token.

`apply` sets CORS only on CV/exports buckets and lifecycle on all three; it
fails closed if any bucket has a public policy (wildcard principal allow).
`verify` compares lifecycle rules and CORS origins and fails on drift; also
confirm in the Cloudflare dashboard that public access/r2.dev/custom domains are
disabled for every bucket. Buckets are private by default.

Lifecycle rules (applied by `r2_admin`, values from env defaults):

| Rule | Prefix | Action | Default |
| --- | --- | --- | --- |
| `expire-cv-raw` | `cvs/` | expire objects (safety net after worker delete) | 30 days (`R2_CV_RETENTION_DAYS`) |
| `abort-cv-multipart` | `cvs/` | abort incomplete multipart uploads | 1 day |
| `expire-exports` | `exports/` | expire generated exports | 7 days (`R2_EXPORT_RETENTION_DAYS`) |
| `abort-exports-multipart` | `exports/` | abort incomplete multipart uploads | 1 day |
| `expire-backups` | `backups/` | expire offsite dumps | 30 days (`R2_BACKUP_RETENTION_DAYS`) |

CORS: allowed origins come from `R2_CORS_ORIGINS` (comma-separated, default
`PUBLIC_APP_ORIGIN`); allowed methods `PUT`, `GET`, `HEAD`; allowed headers
`Content-Type`, `If-None-Match`; exposed `ETag`; max age 300s. No cookies are
sent to R2 (presigned URLs only).

### Orphan cleanup and expiry reconciliation

Worker-side raw CV delete and R2 lifecycle handle normal retention. The cleanup
job additionally reconciles the buckets against active DB metadata:

```bash
cd python
set -a; . /opt/loker/.env; set +a   # runtime token + QUEUE_DATABASE_URL (worker role)
uv run --frozen python -m loker_ai.storage_maintenance          # dry run
uv run --frozen python -m loker_ai.storage_maintenance --apply  # delete orphans/expired exports
```

It deletes CV objects with no active `app.cv_document` row (soft-deleted,
pending-deletion accounts, or unreferenced uploads), clears their stale
`r2_object_key`, and deletes `exports/` objects older than
`R2_EXPORT_RETENTION_DAYS`. Schedule via
`deploy/systemd/loker-storage-maintenance.timer` (daily, after backup). Logs
contain counts only, never keys.

### Storage metrics and privacy

Both Go API and Python services expose
`loker_storage_errors_total{service,env,operation,code}` (operations:
fetch/put/delete/presign/list; codes are safe strings such as
`storage_unavailable`, `storage_access_denied`, `file_too_large`). Prometheus
alert `LokerStorageErrors` fires on any increase in 10 minutes. No object keys,
signed URLs, bytes, CV text, or credentials are recorded in metrics, traces, or
logs.

## Staging/production verification

Run only on sumo-jkt after buckets, host env, and deployment are in place (not
from CI; synthetic data only):

```bash
cd /opt/loker-repo/python
# Staging runtime env has R2 live creds + APP_ENV=staging (loaded without printing values).
set -a; . /opt/loker-staging/.env; set +a
APP_ENV=staging R2_STORAGE_MODE=live \
  uv run --frozen python -m loker_ai.storage_smoke --confirm-staging
# Verifies presigned PUT, unsigned direct access denial, presigned GET download,
# tampered-signature denial, cross-user ownership rejection, and delete.
# Output contains booleans/counts only (no keys, URLs, or bytes).

APP_ENV=staging R2_STORAGE_MODE=live SMOKE_DATABASE_URL="$DATABASE_URL" \
  uv run --frozen python -m loker_ai.cv_smoke --confirm-staging --cleanup
# Verifies sample PDF upload -> worker parse -> raw CV delete, pending proposals,
# and no fact-bank writes (see cv-parsing.md). Uses the staging app DB only;
# refuse non-staging databases/APP_ENV.
```

Acceptance checks for staging/production:

- Staging: upload/download/delete works through signed URLs against private
  buckets; unsigned direct GET and tampered signed URL are denied; cross-user
  API routes return `404`; short TTL <= 900s.
- Production: `r2_admin verify` succeeds, bucket policies are non-public, no
  public access domain is configured, lifecycle rules are present, signed URL
  TTL is 300s, and logs/traces contain no keys/bytes/tokens.
- Account deletion and CV deletion remove objects (covered by Go integration
  test against a scratch DB; live staging verify after deployment with synthetic
  account cleanup).

## Credential rotation, revocation, and recovery

1. In Cloudflare R2 create a replacement scoped token for the same env/buckets;
   update only the host-local mode `600` env file; restart owning services
   (`api`, `ai`, `worker`) or backup timer; verify smoke/`r2_admin verify`;
   revoke the old token. Never paste values into chat/issues/logs.
2. If a token is exposed: revoke immediately at Cloudflare before rotating,
   inspect R2 access logs/usage for unexpected reads, follow
   [`runbooks/secrets.md`](runbooks/secrets.md).
3. Bucket recovery: R2 lifecycle expiration is irreversible; raw CVs are
   transient and intentionally deleted after parse, exports expire, so recovery
   is re-upload/regeneration. Database recovery uses encrypted offsite backups in
   [`runbooks/backup-restore.md`](runbooks/backup-restore.md). Keep the age
   private identity backed up offline (not only on sumo-jkt), otherwise offsite
   dumps cannot be decrypted after host loss.
4. If the age key is lost, generate a new keypair on the host (`age-keygen -o
   <identity>`, public key to `R2_BACKUP_ENCRYPTION_RECIPIENT`), keep the new
   identity offline, and run a fresh backup; old encrypted dumps are unrecoverable
   without the old identity.

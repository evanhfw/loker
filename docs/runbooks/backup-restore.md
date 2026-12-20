# Backup and restore

Covers the shared Postgres `pg-shared` on **sumo-jkt** (`127.0.0.1:5433` on the host, `pg-shared:5432` inside `pg-shared-net`), which hosts the Loker app databases (`loker_app`, `loker_app_staging`), the ELT database (`loker`), and other projects (Scoreboard). Issues: [#2](https://github.com/evanhfw/loker/issues/2) databases/roles/backups, [#26](https://github.com/evanhfw/loker/issues/26) R2 offsite backups, [#3](https://github.com/evanhfw/loker/issues/3) deployment, [#5](https://github.com/evanhfw/loker/issues/5) secret hygiene.

**Constraints:** there is one shared `pg-shared` host, so a host loss affects Loker and Scoreboard together. Daily dumps are kept host-local for 14 days and encrypted copies are uploaded offsite to private Cloudflare R2 (#26, see below). sumo-jkt has 7.5 GiB RAM shared with monitoring and all Loker services; run dump/restore tests quietly and avoid peak periods. Dumps contain user PII: never commit them, never leave them in `/tmp`, and never pass database passwords in command arguments or logs.

## Dump location and timer

The host-local script `~/docker/pg-shared/backup/nightly.sh` (outside this repo) is run by `pg-shared-backup.timer`. Daily dumps live in `~/docker/pg-shared/backup/daily/` and are retained for 14 days. The database list in that script must include:

```text
loker_app
loker_app_staging
loker
```

Check the timer, last run, and dump directory on sumo-jkt:

```bash
ssh sumo-jkt
systemctl list-timers pg-shared-backup.timer
systemctl status pg-shared-backup.service --no-pager
journalctl -u pg-shared-backup.service -n 100 --no-pager
ls -lht ~/docker/pg-shared/backup/daily/ | head -20
```

If the timer is a user unit, use `systemctl --user list-timers pg-shared-backup.timer` instead. Confirm the newest dump set is from the last scheduled run, is non-empty, and covers all three Loker databases. A database missing from the list is not protected; add it to the script on the host, then verify the next timer run.

## Restore into scratch (smoke test)

Never restore over a live database as a test. Each block below runs in a subshell with `umask 077` and a cleanup `trap`, creates temporary databases, verifies them, then drops them and deletes temporary dumps when the block exits. Use host-local `.pgpass`/interactive `psql` credentials; do not put a password in the command line.

### App databases (`loker_app`, `loker_app_staging`)

Run on sumo-jkt. This takes fresh custom-format dumps to test the dump + restore path end-to-end:

```bash
(
  set -euo pipefail
  umask 077
  TMPDIR=$(mktemp -d /tmp/loker-restore.XXXXXX)
  cleanup() {
    dropdb -h 127.0.0.1 -p 5433 -U postgres --if-exists loker_app_restore_test >/dev/null 2>&1 || true
    dropdb -h 127.0.0.1 -p 5433 -U postgres --if-exists loker_app_staging_restore_test >/dev/null 2>&1 || true
    dropdb -h 127.0.0.1 -p 5433 -U postgres --if-exists loker_restore_test >/dev/null 2>&1 || true
    rm -rf "$TMPDIR"
  }
  trap cleanup EXIT

  pg_dump -Fc -h 127.0.0.1 -p 5433 -U postgres -d loker_app \
    -f "$TMPDIR/loker_app.dump"
  pg_dump -Fc -h 127.0.0.1 -p 5433 -U postgres -d loker_app_staging \
    -f "$TMPDIR/loker_app_staging.dump"

  createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_app_owner loker_app_restore_test
  createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_app_staging_owner loker_app_staging_restore_test

  pg_restore --no-owner --role loker_app_owner \
    -h 127.0.0.1 -p 5433 -U postgres -d loker_app_restore_test "$TMPDIR/loker_app.dump"
  pg_restore --no-owner --role loker_app_staging_owner \
    -h 127.0.0.1 -p 5433 -U postgres -d loker_app_staging_restore_test "$TMPDIR/loker_app_staging.dump"

  # Verify both restored databases and compare user counts with live sources.
  for pair in \
    "loker_app:loker_app_restore_test" \
    "loker_app_staging:loker_app_staging_restore_test"; do
    src="${pair%%:*}"
    dst="${pair##*:}"
    src_users=$(psql -h 127.0.0.1 -p 5433 -U postgres -d "$src" -Atc "SELECT count(*) FROM app.users;")
    dst_users=$(psql -h 127.0.0.1 -p 5433 -U postgres -d "$dst" -Atc "SELECT count(*) FROM app.users;")
    test "$src_users" = "$dst_users"
    psql -h 127.0.0.1 -p 5433 -U postgres -d "$dst" -v ON_ERROR_STOP=1 \
      -c "SELECT count(*) AS users FROM app.users;" \
      -c "SELECT count(*) AS migrations FROM public.schema_migrations;" \
      -c "SELECT to_regclass('app.queue_job') AS queue_table, to_regclass('app.fact_bank_item') AS fact_table;"
  done
)
```

After the block exits, confirm no scratch databases remain:

```bash
psql -h 127.0.0.1 -p 5433 -U postgres -d postgres -Atc \
  "SELECT datname FROM pg_database WHERE datname LIKE '%restore_test';"
```

### ELT database (`loker`), optional

The ELT dump has `silver`/`gold` and ops/config schemas. Restore it into another scratch database and check a gold table plus migrations:

```bash
(
  set -euo pipefail
  umask 077
  TMPDIR=$(mktemp -d /tmp/loker-elt-restore.XXXXXX)
  cleanup() {
    dropdb -h 127.0.0.1 -p 5433 -U postgres --if-exists loker_restore_test >/dev/null 2>&1 || true
    rm -rf "$TMPDIR"
  }
  trap cleanup EXIT

  pg_dump -Fc -h 127.0.0.1 -p 5433 -U postgres -d loker -f "$TMPDIR/loker.dump"
  createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_etl loker_restore_test
  pg_restore --no-owner --role loker_etl \
    -h 127.0.0.1 -p 5433 -U postgres -d loker_restore_test "$TMPDIR/loker.dump"
  psql -h 127.0.0.1 -p 5433 -U postgres -d loker_restore_test -v ON_ERROR_STOP=1 \
    -c "SELECT count(*) AS jobs FROM gold.job_cluster;" \
    -c "SELECT count(*) AS migrations FROM public.schema_migrations;"
)
```

If an extension such as `vector` is unavailable or must be created by a superuser, stop and follow the pgvector note in [`../database.md`](../database.md) instead of ignoring restore errors.

### Restoring from the daily backup files

The daily directory is `~/docker/pg-shared/backup/daily/` on sumo-jkt. List the files and choose the matching file for the database; filenames are defined by the host backup script:

```bash
ls -lht ~/docker/pg-shared/backup/daily/ | head -20
DUMP="$HOME/docker/pg-shared/backup/daily/<backup-file-for-loker_app>"
file "$DUMP"
pg_restore --list "$DUMP" | head -20    # custom-format dump; use zcat/file for compressed plain SQL
```

For a custom-format backup, restore it into scratch and verify before cleanup:

```bash
(
  set -euo pipefail
  umask 077
  cleanup() {
    dropdb -h 127.0.0.1 -p 5433 -U postgres --if-exists loker_restore_test >/dev/null 2>&1 || true
  }
  trap cleanup EXIT

  DUMP="$HOME/docker/pg-shared/backup/daily/<backup-file-for-loker_app>"
  createdb -h 127.0.0.1 -p 5433 -U postgres -O loker_app_owner loker_restore_test
  pg_restore --no-owner --role loker_app_owner \
    -h 127.0.0.1 -p 5433 -U postgres -d loker_restore_test "$DUMP"
  psql -h 127.0.0.1 -p 5433 -U postgres -d loker_restore_test -v ON_ERROR_STOP=1 \
    -c "SELECT count(*) AS users FROM app.users;" \
    -c "SELECT count(*) AS migrations FROM public.schema_migrations;" \
    -c "SELECT to_regclass('app.queue_job') AS queue_table, to_regclass('app.fact_bank_item') AS fact_table;"
)
```

For a plain SQL/compressed SQL dump, use `psql -v ON_ERROR_STOP=1 -f` after decompressing into the `umask 077` temporary directory, with the same scratch database, verification, and cleanup. Never point the restore at `loker_app`, `loker_app_staging`, or `loker` directly.

## R2 offsite backup (#26)

Encrypted offsite copies are implemented in `python/src/loker_ai/offsite_backup.py`
and scheduled by `deploy/systemd/loker-r2-backup.timer` (daily `04:15 UTC`,
persistent, ~5m randomized delay). See [`../object-storage.md`](../object-storage.md)
for bucket ownership, private access, keys, and token rotation.

- **Bucket/prefix:** private `R2_BUCKET_BACKUPS` (`loker-backups` production,
  `loker-backups-staging` staging) with key
  `backups/{R2_BACKUP_PREFIX}/{env}/{database}/{UTC timestamp}.dump.age`
  (`R2_BACKUP_PREFIX` default `pg-shared`; `env` from `APP_ENV`).
- **Databases:** `BACKUP_DATABASES` defaults to `loker_app,loker_app_staging,loker`
  (both app DBs plus ELT as documented above); adjust only with owner approval.
- **Encryption:** each `pg_dump -Fc` custom-format dump is encrypted with
  `age` to `R2_BACKUP_ENCRYPTION_RECIPIENT` before upload; plaintext lives only
  in a mode `0700` temporary directory and is deleted in a `finally` block.
  Host prerequisites: `age` CLI plus Postgres client tools (`pg_dump`,
  `pg_restore`, `psql`, `createdb`, `dropdb`) and `uv`; install host-side, not in
  app containers.
  The host-only identity is `R2_BACKUP_IDENTITY_FILE` (mode `600`, default
  `/home/ubuntu/.config/loker/backup-age-identity.txt`); back it up offline
  outside sumo-jkt. Never upload unencrypted dumps or commit/print keys.
- **Feature flag/modes:** `R2_BACKUP_ENABLED=true` enables scheduled backups
  (`false`/unset is a successful no-op); `R2_STORAGE_MODE=live` is required for
  network operations (`test` is a safe no-op); credentials are
  `R2_BACKUP_ACCESS_KEY_ID` / `R2_BACKUP_SECRET_ACCESS_KEY` scoped to the
  backup bucket only, in `/home/ubuntu/loker-backup.env` mode `600`.
- **Retention/budget:** `R2_BACKUP_RETENTION_DAYS` default **30 days** (local
  dumps stay 14 days), enforced by both the CLI prune and the `expire-backups`
  R2 lifecycle rule. At current Loker sizes custom-format dumps are small; keep
  total offsite storage within the Cloudflare R2 budget (30 daily encrypted
  sets, lifecycle-expired, no egress fees for restore). `R2_BACKUP_MAX_DUMP_MB`
  (default 256) fails closed if a dump is unexpectedly large; alert on backup
  timer/journal failures.
- **Schedule on sumo-jkt (host action, not run by CI):** copy
  `deploy/systemd/loker-r2-backup.{service,timer}` and
  `loker-storage-maintenance.{service,timer}`, adjust `WorkingDirectory` to the
  host repo checkout if needed, create `/home/ubuntu/loker-backup.env` mode
  `600` (names from `.env.example`), then `systemctl daemon-reload` and
  `systemctl enable --now loker-r2-backup.timer loker-storage-maintenance.timer`.
  Confirm `systemctl list-timers loker-r2-backup.timer`, `journalctl -u
  loker-r2-backup.service -n 50 --no-pager`, and that the encrypted object count
  grows; logs must not contain dumps/keys/credentials.

### Restore test from offsite copy

Run on sumo-jkt with host-local `.pgpass`/env credentials (never password argv)
and `R2_STORAGE_MODE=live`; it downloads the latest encrypted dump into a
`umask 077` temporary directory, decrypts with the age identity, restores into a
scratch database whose name contains `restore_test`, verifies row counts, drops
the scratch database, and deletes temporary files:

```bash
set -a; . /home/ubuntu/loker-backup.env; set +a
cd /opt/loker-repo/python
R2_STORAGE_MODE=live uv run --frozen python -m loker_ai.offsite_backup \
  restore-test --database loker_app --scratch-database loker_app_restore_test \
  --verify-sql 'SELECT count(*) FROM app.users;'
# Repeat for loker_app_staging (scratch loker_app_staging_restore_test) and
# optionally loker (verify a gold table). Verify no scratch DB remains:
psql -h 127.0.0.1 -p 5433 -U postgres -d postgres -Atc \
  "SELECT datname FROM pg_database WHERE datname LIKE '%restore_test';"
```

The CLI refuses live database names (`loker_app`, `loker_app_staging`, `loker`)
as scratch targets and does not restore over production. Record only the
counts/success in the change/issue; never paste dump contents or secrets.
Rotate R2/age credentials per [`../env-inventory.md`](../env-inventory.md) if
exposed.

## Safety rules

- Never write a dump or credential into the git worktree, docs, issues, or chat.
- Use `umask 077`, temporary directories under `/tmp`, and clean up in a `trap`.
- Do not use `pg_dumpall`/`pg_restore` against the live cluster to "fix" an incident; restore into scratch, compare, then follow incident escalation ([`incidents.md`](incidents.md)).
- Keep backup verification commands read-only unless you are creating scratch databases.

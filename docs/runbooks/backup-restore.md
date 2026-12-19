# Backup and restore

Covers the shared Postgres `pg-shared` on **sumo-jkt** (`127.0.0.1:5433` on the host, `pg-shared:5432` inside `pg-shared-net`), which hosts the Loker app databases (`loker_app`, `loker_app_staging`), the ELT database (`loker`), and other projects (Scoreboard). Issues: [#2](https://github.com/evanhfw/loker/issues/2) databases/roles/backups, [#26](https://github.com/evanhfw/loker/issues/26) R2 offsite backups, [#3](https://github.com/evanhfw/loker/issues/3) deployment, [#5](https://github.com/evanhfw/loker/issues/5) secret hygiene.

**Constraints:** there is one shared `pg-shared` host, so a host loss affects Loker and Scoreboard together. Daily dumps are host-local only until #26 adds an offsite copy. sumo-jkt has 7.5 GiB RAM shared with monitoring and all Loker services; run dump/restore tests quietly and avoid peak periods. Dumps contain user PII: never commit them, never leave them in `/tmp`, and never pass database passwords in command arguments or logs.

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

## R2 offsite backup

**Status:** not available yet; tracked in [#26](https://github.com/evanhfw/loker/issues/26). Until it lands, backups are only on the single sumo-jkt host, so host loss loses both the databases and their local dumps.

When #26 is implemented, document the private backup bucket name, schedule, encryption, and retention here, using env variable names only (no credentials). Verify offsite recovery by downloading the latest encrypted dump into a `umask 077` temporary directory, decrypting with host-local credentials, restoring into scratch with the procedure above, checking row counts, and deleting the temporary copy. Rotate R2 credentials per [`../env-inventory.md`](../env-inventory.md) if a key is exposed.

## Safety rules

- Never write a dump or credential into the git worktree, docs, issues, or chat.
- Use `umask 077`, temporary directories under `/tmp`, and clean up in a `trap`.
- Do not use `pg_dumpall`/`pg_restore` against the live cluster to "fix" an incident; restore into scratch, compare, then follow incident escalation ([`incidents.md`](incidents.md)).
- Keep backup verification commands read-only unless you are creating scratch databases.

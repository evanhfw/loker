"""Encrypted offsite Postgres backups to private R2 and scratch restore test.

Safety: `R2_BACKUP_ENABLED` defaults off; `R2_STORAGE_MODE=test` is a no-op.
Dumps are encrypted with `age` before leaving the host, written to a mode-0700
temporary directory, and never logged. Restore is allowed only into a scratch
database whose name contains `restore_test`, never over a live database.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import normalize_env
from .object_storage import (
    CVStorageError,
    ObjectStorage,
    load_backup_r2_config,
    normalize_storage_mode,
    open_object_storage,
)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DEFAULT_DATABASES = ("loker_app", "loker_app_staging", "loker")
_DEFAULT_MAX_DUMP_BYTES = 256 * 1024 * 1024


class BackupError(Exception):
    """Safe backup/restore error (never includes credentials or file contents)."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


Runner = Callable[[list[str]], CommandResult]


def default_runner(args: list[str]) -> CommandResult:
    try:
        completed = subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
        )
    except (OSError, ValueError) as exc:
        raise BackupError("command_unavailable") from exc
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


def _run_checked(args: list[str], runner: Runner, failure_code: str) -> CommandResult:
    try:
        result = runner(args)
    except BackupError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalize external runner errors
        raise BackupError("command_failed") from exc
    if result.returncode != 0:
        raise BackupError(failure_code)
    return result


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _int_env(env: Mapping[str, str], name: str, default: int, minimum: int = 1) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def _databases(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = (env.get("BACKUP_DATABASES") or "").strip()
    if not raw:
        return _DEFAULT_DATABASES
    items = tuple(item.strip() for item in raw.split(",") if item.strip())
    return items or _DEFAULT_DATABASES


@dataclass(frozen=True)
class BackupConfig:
    enabled: bool
    environment: str
    bucket: str
    prefix: str
    recipient: str
    identity_file: str
    retention_days: int
    databases: tuple[str, ...]
    pg_host: str
    pg_port: int
    pg_user: str
    max_dump_bytes: int
    age_binary: str = "age"

    @property
    def pg_dump_binary(self) -> str:
        return "pg_dump"

    @property
    def pg_restore_binary(self) -> str:
        return "pg_restore"

    @property
    def psql_binary(self) -> str:
        return "psql"

    @property
    def createdb_binary(self) -> str:
        return "createdb"

    @property
    def dropdb_binary(self) -> str:
        return "dropdb"


def load_backup_config(env: Mapping[str, str] | None = None) -> BackupConfig:
    source = os.environ if env is None else env
    return BackupConfig(
        enabled=_truthy(source.get("R2_BACKUP_ENABLED")),
        environment=normalize_env(source.get("APP_ENV")),
        bucket=(source.get("R2_BUCKET_BACKUPS") or "loker-backups").strip(),
        prefix=(source.get("R2_BACKUP_PREFIX") or "pg-shared").strip().strip("/") or "pg-shared",
        recipient=(source.get("R2_BACKUP_ENCRYPTION_RECIPIENT") or "").strip(),
        identity_file=(source.get("R2_BACKUP_IDENTITY_FILE") or "").strip(),
        retention_days=_int_env(source, "R2_BACKUP_RETENTION_DAYS", 30),
        databases=_databases(source),
        pg_host=(source.get("BACKUP_PG_HOST") or "127.0.0.1").strip(),
        pg_port=_int_env(source, "BACKUP_PG_PORT", 5433),
        pg_user=(source.get("BACKUP_PG_USER") or "postgres").strip(),
        max_dump_bytes=_int_env(source, "R2_BACKUP_MAX_DUMP_MB", 256) * 1024 * 1024,
    )


def _require_identifier(value: str, code: str = "invalid_database_name") -> str:
    if not _IDENTIFIER_RE.match(value or ""):
        raise BackupError(code)
    return value


def backup_object_key(cfg: BackupConfig, database: str, timestamp: datetime) -> str:
    db = _require_identifier(database)
    stamp = timestamp.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{cfg.prefix}/{cfg.environment}/{db}/{stamp}.dump.age"


def _temp_dir() -> tempfile.TemporaryDirectory[str]:
    directory = tempfile.TemporaryDirectory(prefix="loker-backup-")
    os.chmod(directory.name, 0o700)
    return directory


def backup_database(
    cfg: BackupConfig,
    storage: ObjectStorage,
    database: str,
    *,
    runner: Runner = default_runner,
    now: datetime | None = None,
) -> dict[str, object]:
    db = _require_identifier(database)
    if not cfg.recipient:
        raise BackupError("missing_encryption_recipient")
    moment = now or datetime.now(UTC)
    key = backup_object_key(cfg, db, moment)
    with _temp_dir() as tmp:
        plain = Path(tmp) / f"{db}.dump"
        encrypted = Path(tmp) / f"{db}.dump.age"
        _run_checked(
            [
                cfg.pg_dump_binary,
                "-Fc",
                "-h",
                cfg.pg_host,
                "-p",
                str(cfg.pg_port),
                "-U",
                cfg.pg_user,
                "-d",
                db,
                "-f",
                str(plain),
            ],
            runner,
            "pg_dump_failed",
        )
        try:
            size = plain.stat().st_size
        except OSError as exc:
            raise BackupError("dump_missing") from exc
        if size <= 0:
            raise BackupError("dump_empty")
        if size > cfg.max_dump_bytes:
            raise BackupError("dump_too_large")
        _run_checked(
            [cfg.age_binary, "-r", cfg.recipient, "-o", str(encrypted), str(plain)],
            runner,
            "encrypt_failed",
        )
        plain.unlink(missing_ok=True)
        try:
            encrypted_size = encrypted.stat().st_size
        except OSError as exc:
            raise BackupError("encrypted_backup_missing") from exc
        if encrypted_size <= 0:
            raise BackupError("encrypted_backup_empty")
        uploaded = storage.put_file(
            key,
            encrypted,
            content_type="application/octet-stream",
            kind="backups",
        )
    return {
        "database": db,
        "size_bytes": uploaded,
        "encrypted": True,
    }


def prune_old_backups(
    cfg: BackupConfig,
    storage: ObjectStorage,
    *,
    now: datetime | None = None,
) -> int:
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    cutoff = moment.astimezone(UTC) - timedelta(days=cfg.retention_days)
    deleted = 0
    for item in storage.list_objects(f"{cfg.prefix}/{cfg.environment}/"):
        if not item.key.endswith(".dump.age"):
            continue
        if item.last_modified is None:
            continue
        modified = item.last_modified
        if modified.tzinfo is None:
            modified = modified.replace(tzinfo=UTC)
        if modified.astimezone(UTC) < cutoff:
            storage.delete(item.key)
            deleted += 1
    return deleted


def run_backup(
    cfg: BackupConfig,
    storage: ObjectStorage,
    *,
    runner: Runner = default_runner,
    now: datetime | None = None,
) -> dict[str, Any]:
    moment = now or datetime.now(UTC)
    results = [
        backup_database(cfg, storage, database, runner=runner, now=moment)
        for database in cfg.databases
    ]
    pruned = prune_old_backups(cfg, storage, now=moment)
    return {
        "ok": True,
        "environment": cfg.environment,
        "databases": len(results),
        "uploaded": len(results),
        "pruned": pruned,
        "encrypted": True,
        "retention_days": cfg.retention_days,
    }


def restore_test(
    cfg: BackupConfig,
    storage: ObjectStorage,
    *,
    database: str,
    scratch_database: str,
    verify_sql: str = "SELECT count(*) FROM app.users;",
    runner: Runner = default_runner,
    now: datetime | None = None,
    cleanup: bool = True,
) -> dict[str, Any]:
    source_db = _require_identifier(database)
    scratch = _require_identifier(scratch_database, "invalid_scratch_database")
    if "restore_test" not in scratch:
        raise BackupError("scratch_database_must_be_restore_test")
    if scratch in cfg.databases or scratch == source_db:
        raise BackupError("refusing_live_database_restore")
    if not cfg.identity_file:
        raise BackupError("missing_identity_file")
    if not Path(cfg.identity_file).is_file():
        raise BackupError("identity_file_missing")

    prefix = f"{cfg.prefix}/{cfg.environment}/{source_db}/"
    candidates = [
        item
        for item in storage.list_objects(prefix)
        if item.key.endswith(".dump.age")
    ]
    if not candidates:
        raise BackupError("backup_not_found")
    candidates.sort(
        key=lambda item: (
            item.last_modified or datetime.min.replace(tzinfo=UTC),
            item.key,
        )
    )
    latest = candidates[-1]
    created = False
    rows: int | None = None
    with _temp_dir() as tmp:
        encrypted = Path(tmp) / "latest.dump.age"
        plain = Path(tmp) / "latest.dump"
        try:
            data = storage.fetch(latest.key, max_bytes=cfg.max_dump_bytes + 1024 * 1024)
        except CVStorageError as exc:
            raise BackupError("download_failed") from exc
        encrypted.write_bytes(data)
        os.chmod(encrypted, 0o600)
        _run_checked(
            [
                cfg.age_binary,
                "-d",
                "-i",
                cfg.identity_file,
                "-o",
                str(plain),
                str(encrypted),
            ],
            runner,
            "decrypt_failed",
        )
        encrypted.unlink(missing_ok=True)
        if not plain.exists() or plain.stat().st_size == 0:
            raise BackupError("decrypted_dump_missing")
        _run_checked(
            [
                cfg.createdb_binary,
                "-h",
                cfg.pg_host,
                "-p",
                str(cfg.pg_port),
                "-U",
                cfg.pg_user,
                scratch,
            ],
            runner,
            "createdb_failed",
        )
        created = True
        try:
            _run_checked(
                [
                    cfg.pg_restore_binary,
                    "--no-owner",
                    "-h",
                    cfg.pg_host,
                    "-p",
                    str(cfg.pg_port),
                    "-U",
                    cfg.pg_user,
                    "-d",
                    scratch,
                    str(plain),
                ],
                runner,
                "pg_restore_failed",
            )
            verify = _run_checked(
                [
                    cfg.psql_binary,
                    "-h",
                    cfg.pg_host,
                    "-p",
                    str(cfg.pg_port),
                    "-U",
                    cfg.pg_user,
                    "-d",
                    scratch,
                    "-Atc",
                    verify_sql,
                ],
                runner,
                "verify_failed",
            )
            output = verify.stdout.strip()
            if output.isdigit():
                rows = int(output)
            elif not output:
                raise BackupError("verify_empty")
        finally:
            if created and cleanup:
                try:
                    _run_checked(
                        [
                            cfg.dropdb_binary,
                            "-h",
                            cfg.pg_host,
                            "-p",
                            str(cfg.pg_port),
                            "-U",
                            cfg.pg_user,
                            scratch,
                        ],
                        runner,
                        "dropdb_failed",
                    )
                except BackupError:
                    # Keep primary result; scratch cleanup is reported by docs.
                    pass
    return {
        "ok": True,
        "database": source_db,
        "restored": True,
        "verified_rows": rows,
        "cleaned_up": cleanup,
    }


def _open_storage(env: Mapping[str, str], metrics: object | None = None) -> ObjectStorage:
    cfg = load_backup_r2_config(env)
    return open_object_storage(config=cfg, metrics=metrics)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    backup_parser = sub.add_parser("backup")
    backup_parser.add_argument("--dry-run", action="store_true")
    restore_parser = sub.add_parser("restore-test")
    restore_parser.add_argument("--database", required=True)
    restore_parser.add_argument("--scratch-database", required=True)
    restore_parser.add_argument("--verify-sql", default="SELECT count(*) FROM app.users;")
    restore_parser.add_argument("--no-cleanup", action="store_true")
    sub.add_parser("prune")
    args = parser.parse_args(argv)
    env = os.environ
    try:
        cfg = load_backup_config(env)
        mode = normalize_storage_mode(env.get("R2_STORAGE_MODE"))
        if args.command == "backup":
            if not cfg.enabled:
                print(json.dumps({"ok": True, "status": "disabled"}))
                return 0
            if mode == "test":
                print(json.dumps({"ok": True, "status": "test_noop", "environment": cfg.environment}))
                return 0
            if args.dry_run:
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "status": "dry_run",
                            "environment": cfg.environment,
                            "bucket": cfg.bucket,
                            "databases": list(cfg.databases),
                            "retention_days": cfg.retention_days,
                            "encrypted": True,
                        }
                    )
                )
                return 0
        if mode != "live":
            raise BackupError("r2_storage_mode_must_be_live")
        storage = _open_storage(env)
        if not storage.config.configured:
            raise BackupError("r2_backup_storage_unconfigured")
        try:
            if args.command == "backup":
                summary = run_backup(cfg, storage)
            elif args.command == "prune":
                summary = {
                    "ok": True,
                    "pruned": prune_old_backups(cfg, storage),
                    "retention_days": cfg.retention_days,
                }
            else:
                summary = restore_test(
                    cfg,
                    storage,
                    database=args.database,
                    scratch_database=args.scratch_database,
                    verify_sql=args.verify_sql,
                    cleanup=not args.no_cleanup,
                )
        finally:
            storage.close()
        print(json.dumps(summary))
        return 0 if summary.get("ok") else 1
    except Exception as exc:  # noqa: BLE001 - never log dump contents/credentials
        code = exc.code if isinstance(exc, BackupError) else type(exc).__name__
        print(json.dumps({"ok": False, "error": code}))
        return 1


if __name__ == "__main__":
    sys.exit(main())

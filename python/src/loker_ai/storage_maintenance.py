"""Private storage lifecycle cleanup: orphan CVs, deleted-account objects, expired exports.

The worker deletes raw CVs right after successful parsing when configured; R2
lifecycle rules are the server-side safety net. This job reconciles the bucket
against active database metadata and expiry windows. Never logs object keys/bytes.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .object_storage import (
    CVStorageError,
    ObjectStorage,
    R2Config,
    load_r2_config,
    normalize_storage_mode,
    open_object_storage,
)

DEFAULT_CV_RETENTION_DAYS = 30
DEFAULT_EXPORT_RETENTION_DAYS = 7


def retention_days(env: Mapping[str, str] | None = None) -> tuple[int, int]:
    source = os.environ if env is None else env

    def _days(name: str, default: int) -> int:
        raw = (source.get(name) or "").strip()
        if not raw:
            return default
        try:
            value = int(raw)
        except ValueError:
            return default
        return value if value >= 1 else default

    return (
        _days("R2_CV_RETENTION_DAYS", DEFAULT_CV_RETENTION_DAYS),
        _days("R2_EXPORT_RETENTION_DAYS", DEFAULT_EXPORT_RETENTION_DAYS),
    )


@dataclass(frozen=True)
class CleanupSummary:
    scanned_cvs: int = 0
    scanned_exports: int = 0
    deleted_cvs: int = 0
    deleted_exports: int = 0
    cleared_cv_keys: int = 0
    dry_run: bool = True
    errors: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "scanned_cvs": self.scanned_cvs,
            "scanned_exports": self.scanned_exports,
            "deleted_cvs": self.deleted_cvs,
            "deleted_exports": self.deleted_exports,
            "cleared_cv_keys": self.cleared_cv_keys,
            "dry_run": self.dry_run,
            "errors": self.errors,
        }


class StorageMaintenanceRepository:
    """Reads active CV keys and clears keys for deleted rows (worker role)."""

    def __init__(self, dsn: str):
        self.dsn = (dsn or "").strip()

    def _connect(self):  # noqa: ANN202
        import psycopg
        from psycopg.rows import tuple_row

        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=tuple_row)

    def active_cv_keys(self) -> set[str]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.r2_object_key
                FROM app.cv_document c
                JOIN app.users u ON u.id = c.user_id
                WHERE c.r2_object_key IS NOT NULL
                  AND c.deleted_at IS NULL
                  AND c.status <> 'deleted'
                  AND u.deleted_at IS NULL
                  AND u.status <> 'pending_deletion'
                """
            )
            return {str(row[0]) for row in cur.fetchall() if row and row[0]}

    def clear_raw_keys(self, keys: Iterable[str]) -> int:
        key_list = sorted(set(keys))
        if not key_list:
            return 0
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE app.cv_document
                SET r2_object_key = NULL,
                    raw_deleted_at = COALESCE(raw_deleted_at, now()),
                    updated_at = now()
                WHERE r2_object_key = ANY(%s)
                """,
                (key_list,),
            )
            return max(cur.rowcount, 0)


def _older_than(modified: datetime | None, cutoff: datetime) -> bool:
    if modified is None:
        return False
    moment = modified if modified.tzinfo is not None else modified.replace(tzinfo=UTC)
    return moment.astimezone(UTC) < cutoff


def cleanup_storage(
    *,
    cv_store: ObjectStorage,
    export_store: ObjectStorage | None,
    repository: StorageMaintenanceRepository,
    now: datetime | None = None,
    cv_retention_days: int = DEFAULT_CV_RETENTION_DAYS,
    export_retention_days: int = DEFAULT_EXPORT_RETENTION_DAYS,
    apply: bool = False,
) -> CleanupSummary:
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    cutoff_cv = moment - timedelta(days=max(cv_retention_days, 1))
    cutoff_export = moment - timedelta(days=max(export_retention_days, 1))

    active_cv_keys = repository.active_cv_keys()
    cv_objects = cv_store.list_objects("cvs/")
    orphan_cv_keys: list[str] = []
    for item in cv_objects:
        if item.key not in active_cv_keys or _older_than(item.last_modified, cutoff_cv):
            orphan_cv_keys.append(item.key)

    deleted_cvs = 0
    errors = 0
    for key in orphan_cv_keys:
        if not apply:
            deleted_cvs += 1
            continue
        try:
            cv_store.delete(key)
            deleted_cvs += 1
        except CVStorageError:
            errors += 1

    cleared = 0
    if apply and orphan_cv_keys:
        try:
            cleared = repository.clear_raw_keys(orphan_cv_keys)
        except Exception:  # noqa: BLE001 - report safe count, keep cleanup going
            errors += 1

    export_objects = export_store.list_objects("exports/") if export_store is not None else []
    expired_exports = [
        item.key for item in export_objects if _older_than(item.last_modified, cutoff_export)
    ]
    deleted_exports = 0
    if export_store is not None:
        for key in expired_exports:
            if not apply:
                deleted_exports += 1
                continue
            try:
                export_store.delete(key)
                deleted_exports += 1
            except CVStorageError:
                errors += 1

    return CleanupSummary(
        scanned_cvs=len(cv_objects),
        scanned_exports=len(export_objects),
        deleted_cvs=deleted_cvs,
        deleted_exports=deleted_exports,
        cleared_cv_keys=cleared,
        dry_run=not apply,
        errors=errors,
    )


def _load_stores(env: Mapping[str, str]) -> tuple[ObjectStorage, ObjectStorage | None]:
    cv_cfg = load_r2_config(env)
    cv_store = open_object_storage(config=cv_cfg)
    export_bucket = (env.get("R2_BUCKET_EXPORTS") or "").strip()
    export_store: ObjectStorage | None = None
    if export_bucket:
        export_cfg = R2Config(
            endpoint=cv_cfg.endpoint,
            bucket=export_bucket,
            access_key=cv_cfg.access_key,
            secret_key=cv_cfg.secret_key,
            mode=cv_cfg.mode,
            signed_url_ttl_seconds=cv_cfg.signed_url_ttl_seconds,
        )
        export_store = open_object_storage(config=export_cfg)
    return cv_store, export_store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="delete expired/orphan objects (default is a dry run)",
    )
    args = parser.parse_args(argv)
    env = os.environ
    dsn = (
        env.get("QUEUE_DATABASE_URL") or env.get("DATABASE_URL") or env.get("SMOKE_DATABASE_URL") or ""
    ).strip()
    if normalize_storage_mode(env.get("R2_STORAGE_MODE")) == "test":
        print(json.dumps({"ok": True, "mode": "test", "dry_run": True, "deleted_cvs": 0}))
        return 0
    if not dsn:
        print(json.dumps({"ok": False, "error_type": "MissingDatabaseURL"}))
        return 1
    cv_store, export_store = _load_stores(env)
    try:
        cv_days, export_days = retention_days(env)
        summary = cleanup_storage(
            cv_store=cv_store,
            export_store=export_store,
            repository=StorageMaintenanceRepository(dsn),
            cv_retention_days=cv_days,
            export_retention_days=export_days,
            apply=args.apply,
        )
        print(json.dumps({"ok": summary.errors == 0, **summary.as_dict()}))
        return 0 if summary.errors == 0 else 1
    except Exception as exc:  # noqa: BLE001 - never log keys/DSN
        print(json.dumps({"ok": False, "error_type": type(exc).__name__}))
        return 1
    finally:
        cv_store.close()
        if export_store is not None:
            export_store.close()


if __name__ == "__main__":
    raise SystemExit(main())

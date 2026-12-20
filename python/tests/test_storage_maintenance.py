from datetime import UTC, datetime, timedelta

from loker_ai.metrics import Metrics
from loker_ai.object_storage import MemoryObjectStorage, R2Config
from loker_ai.storage_maintenance import cleanup_storage, retention_days

USER = "11111111-1111-4111-8111-111111111111"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


class FakeRepo:
    def __init__(self, active: set[str]):
        self.active = active
        self.cleared: list[str] = []

    def active_cv_keys(self) -> set[str]:
        return set(self.active)

    def clear_raw_keys(self, keys) -> int:
        values = sorted(set(keys))
        self.cleared.extend(values)
        return len(values)


def _store(bucket: str, now: datetime = NOW) -> MemoryObjectStorage:
    return MemoryObjectStorage(
        R2Config(
            endpoint="https://account.r2.cloudflarestorage.com",
            bucket=bucket,
            access_key="key",
            secret_key="secret",
            mode="test",
        ),
        metrics=Metrics("loker-worker", "test"),
        now_fn=lambda: now,
    )


def test_cleanup_dry_run_and_apply_remove_orphans_deleted_and_expired_exports():
    cv_store = _store("loker-cvs")
    export_store = _store("loker-exports")
    active = f"cvs/{USER}/active.pdf"
    orphan = f"cvs/{USER}/orphan.pdf"
    old_active = f"cvs/{USER}/old.pdf"
    fresh_export = f"exports/{USER}/fresh.zip"
    old_export = f"exports/{USER}/old.zip"
    old_time = NOW - timedelta(days=45)
    cv_store._objects[active] = (b"%PDF-1.4", "application/pdf", NOW)
    cv_store._objects[orphan] = (b"%PDF-1.4", "application/pdf", NOW)
    cv_store._objects[old_active] = (b"%PDF-1.4", "application/pdf", old_time)
    export_store._objects[fresh_export] = (b"PK", "application/zip", NOW - timedelta(days=2))
    export_store._objects[old_export] = (b"PK", "application/zip", NOW - timedelta(days=10))
    repo = FakeRepo({active, old_active})

    dry = cleanup_storage(
        cv_store=cv_store,
        export_store=export_store,
        repository=repo,
        now=NOW,
        cv_retention_days=30,
        export_retention_days=7,
        apply=False,
    )
    assert dry.dry_run is True
    assert dry.scanned_cvs == 3 and dry.scanned_exports == 2
    assert dry.deleted_cvs == 2 and dry.deleted_exports == 1
    assert dry.cleared_cv_keys == 0
    assert orphan in cv_store._objects and old_export in export_store._objects

    applied = cleanup_storage(
        cv_store=cv_store,
        export_store=export_store,
        repository=repo,
        now=NOW,
        cv_retention_days=30,
        export_retention_days=7,
        apply=True,
    )
    assert applied.deleted_cvs == 2 and applied.deleted_exports == 1
    assert applied.cleared_cv_keys == 2
    assert active in cv_store._objects
    assert orphan not in cv_store._objects and old_active not in cv_store._objects
    assert fresh_export in export_store._objects and old_export not in export_store._objects
    assert set(repo.cleared) == {orphan, old_active}


def test_retention_days_env_defaults_and_minimums():
    assert retention_days({}) == (30, 7)
    assert retention_days({"R2_CV_RETENTION_DAYS": "0", "R2_EXPORT_RETENTION_DAYS": "bad"}) == (30, 7)
    assert retention_days({"R2_CV_RETENTION_DAYS": "14", "R2_EXPORT_RETENTION_DAYS": "3"}) == (14, 3)

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loker_ai.metrics import Metrics
from loker_ai.object_storage import MemoryObjectStorage, R2Config
from loker_ai.offsite_backup import (
    BackupConfig,
    BackupError,
    CommandResult,
    backup_object_key,
    default_runner,
    load_backup_config,
    main,
    restore_test,
    run_backup,
)

NOW = datetime(2026, 12, 20, 3, 30, tzinfo=UTC)


def _cfg(**overrides) -> BackupConfig:
    values = dict(
        enabled=True,
        environment="staging",
        bucket="loker-backups",
        prefix="pg-shared",
        recipient="age1examplepublickey",
        identity_file="/tmp/identity.txt",
        retention_days=30,
        databases=("loker_app", "loker_app_staging"),
        pg_host="127.0.0.1",
        pg_port=5433,
        pg_user="postgres",
        max_dump_bytes=10 * 1024 * 1024,
    )
    values.update(overrides)
    return BackupConfig(**values)


def _storage(now: datetime = NOW) -> MemoryObjectStorage:
    return MemoryObjectStorage(
        R2Config(
            endpoint="https://account.r2.cloudflarestorage.com",
            bucket="loker-backups",
            access_key="key",
            secret_key="secret",
            mode="test",
        ),
        metrics=Metrics("loker-worker", "test"),
        now_fn=lambda: now,
    )


def test_backup_encrypts_uploads_and_prunes_old_copies_without_logging_dump():
    storage = _storage()
    old_key = "pg-shared/staging/loker_app/20261101T033000Z.dump.age"
    storage._objects[old_key] = (b"oldencrypted", "application/octet-stream", NOW - timedelta(days=40))
    commands: list[list[str]] = []

    def runner(args: list[str]) -> CommandResult:
        commands.append(args)
        if args[0] == "pg_dump":
            out = Path(args[args.index("-f") + 1])
            out.write_bytes(b"FAKE-DUMP-CONTENT")
        elif args[0] == "age":
            source = Path(args[-1])
            target = Path(args[args.index("-o") + 1])
            target.write_bytes(b"ENC:" + source.read_bytes())
        return CommandResult(0, "", "")

    summary = run_backup(_cfg(), storage, runner=runner, now=NOW)
    assert summary["ok"] is True
    assert summary["uploaded"] == 2
    assert summary["pruned"] == 1
    assert old_key not in storage._objects
    expected = backup_object_key(_cfg(), "loker_app", NOW)
    assert expected == "pg-shared/staging/loker_app/20261220T033000Z.dump.age"
    assert expected in storage._objects
    uploaded = storage._objects[expected][0]
    assert uploaded == b"ENC:FAKE-DUMP-CONTENT"
    assert "FAKE-DUMP-CONTENT" not in json.dumps(summary)
    assert "age1examplepublickey" not in json.dumps(summary)
    # Plain dump is removed before leaving the temporary directory.
    for args in commands:
        if args[0] == "pg_dump":
            assert not Path(args[args.index("-f") + 1]).exists()


def test_restore_test_downloads_latest_decrypts_restores_scratch_and_cleans_up(tmp_path):
    storage = _storage()
    user_key = "pg-shared/staging/loker_app/20261219T033000Z.dump.age"
    latest_key = "pg-shared/staging/loker_app/20261220T033000Z.dump.age"
    storage._objects[user_key] = (
        b"older",
        "application/octet-stream",
        NOW - timedelta(days=1),
    )
    storage._objects[latest_key] = (
        b"latest-encrypted",
        "application/octet-stream",
        NOW,
    )
    identity = tmp_path / "identity.txt"
    identity.write_text("AGE-SECRET-KEY-TEST\n", encoding="utf-8")
    os.chmod(identity, 0o600)
    commands: list[list[str]] = []

    def runner(args: list[str]) -> CommandResult:
        commands.append(args)
        if args[0] == "age":
            target = Path(args[args.index("-o") + 1])
            target.write_bytes(b"restored-dump")
        elif args[0] == "psql":
            assert args[-1] == "SELECT count(*) FROM app.users;"
            return CommandResult(0, "7\n", "")
        return CommandResult(0, "", "")

    summary = restore_test(
        _cfg(identity_file=str(identity)),
        storage,
        database="loker_app",
        scratch_database="loker_app_restore_test",
        runner=runner,
        now=NOW,
    )
    assert summary == {
        "ok": True,
        "database": "loker_app",
        "restored": True,
        "verified_rows": 7,
        "cleaned_up": True,
    }
    assert commands[0][0] == "age" and commands[0][1] == "-d"
    assert commands[0][commands[0].index("-i") + 1] == str(identity)
    assert any(cmd[0] == "createdb" and cmd[-1] == "loker_app_restore_test" for cmd in commands)
    assert any(cmd[0] == "pg_restore" and cmd[-1].endswith("latest.dump") for cmd in commands)
    assert any(cmd[0] == "dropdb" and cmd[-1] == "loker_app_restore_test" for cmd in commands)
    # Scratch database is never left behind and identity key is never logged.
    assert "AGE-SECRET-KEY-TEST" not in json.dumps(summary)


def test_restore_test_refuses_live_or_missing_backups(tmp_path):
    storage = _storage()
    identity = tmp_path / "identity.txt"
    identity.write_text("key", encoding="utf-8")
    for scratch in ("loker_app", "loker_app_staging", "scratch"):
        with pytest.raises(BackupError):
            restore_test(
                _cfg(identity_file=str(identity)),
                storage,
                database="loker_app",
                scratch_database=scratch,
                runner=lambda args: CommandResult(0),
            )
    with pytest.raises(BackupError) as exc:
        restore_test(
            _cfg(identity_file=str(identity)),
            storage,
            database="loker_app",
            scratch_database="loker_app_restore_test",
            runner=lambda args: CommandResult(0),
        )
    assert exc.value.code == "backup_not_found"
    with pytest.raises(BackupError) as exc:
        restore_test(
            _cfg(identity_file=str(tmp_path / "missing")),
            storage,
            database="loker_app",
            scratch_database="loker_app_restore_test",
            runner=lambda args: CommandResult(0),
        )
    assert exc.value.code == "identity_file_missing"


@pytest.mark.skipif(
    shutil.which("age") is None or shutil.which("age-keygen") is None,
    reason="age CLI not installed",
)
def test_age_encryption_round_trip_with_real_age(tmp_path):
    keygen = subprocess.run(
        ["age-keygen"], capture_output=True, text=True, check=True
    )
    identity = tmp_path / "identity.txt"
    identity.write_text(keygen.stdout, encoding="utf-8")
    os.chmod(identity, 0o600)
    recipient = next(
        line.split(":", 1)[1].strip()
        for line in keygen.stderr.splitlines()
        if line.startswith("Public key:")
    )

    def real_age_runner(args: list[str]) -> CommandResult:
        if args[0] == "pg_dump":
            Path(args[args.index("-f") + 1]).write_bytes(b"REAL-DUMP-PAYLOAD")
            return CommandResult(0)
        if args[0] == "age":
            return default_runner(args)
        return CommandResult(0, "3\n")

    storage = _storage()
    cfg = _cfg(
        environment="production",
        bucket="loker-backups",
        recipient=recipient,
        identity_file=str(identity),
        databases=("loker_app",),
    )
    run_backup(cfg, storage, runner=real_age_runner, now=NOW)
    key = backup_object_key(cfg, "loker_app", NOW)
    assert key in storage._objects
    ciphertext = storage._objects[key][0]
    assert b"REAL-DUMP-PAYLOAD" not in ciphertext
    stored = storage._objects[key]
    storage._objects[key] = (ciphertext, stored[1], stored[2])
    summary = restore_test(
        cfg,
        storage,
        database="loker_app",
        scratch_database="loker_app_restore_test",
        runner=real_age_runner,
        now=NOW,
    )
    assert summary["ok"] is True and summary["verified_rows"] == 3


def test_backup_cli_is_disabled_and_test_mode_noop(monkeypatch, capsys):
    monkeypatch.setenv("R2_BACKUP_ENABLED", "false")
    assert main(["backup"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "disabled"
    monkeypatch.setenv("R2_BACKUP_ENABLED", "true")
    monkeypatch.setenv("R2_STORAGE_MODE", "test")
    assert main(["backup"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "test_noop"
    monkeypatch.setenv("R2_STORAGE_MODE", "live")
    assert main(["backup", "--dry-run"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "dry_run" and output["encrypted"] is True
    # live without configured credentials fails closed safely
    assert main(["restore-test", "--database", "loker_app", "--scratch-database", "loker_app"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_backup_config_env_defaults():
    cfg = load_backup_config({})
    assert cfg.enabled is False
    assert cfg.databases == ("loker_app", "loker_app_staging", "loker")
    assert cfg.retention_days == 30 and cfg.pg_port == 5433
    assert cfg.bucket == "loker-backups"
    enabled = load_backup_config(
        {
            "R2_BACKUP_ENABLED": "true",
            "APP_ENV": "production",
            "BACKUP_DATABASES": "loker_app",
            "BACKUP_PG_PORT": "5432",
            "R2_BACKUP_RETENTION_DAYS": "14",
        }
    )
    assert enabled.enabled and enabled.environment == "production"
    assert enabled.databases == ("loker_app",) and enabled.pg_port == 5432
    assert enabled.retention_days == 14

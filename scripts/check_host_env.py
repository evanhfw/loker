#!/usr/bin/env python3
"""Verify host-local env files without printing values.

Checks regular-file status, exact mode 600, and required variable names.
Errors name variables/paths only; values are never emitted.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from pathlib import Path

HOST_TARGETS = {
    "sumo-jkt": [
        (
            "STAGING_ENV",
            "/opt/loker-staging/.env",
            (
                "R2_STORAGE_MODE",
                "R2_ENDPOINT",
                "R2_ACCESS_KEY_ID",
                "R2_SECRET_ACCESS_KEY",
                "R2_BUCKET_CVS",
                "R2_BUCKET_EXPORTS",
            ),
        ),
        (
            "PROD_ENV",
            "/opt/loker/.env",
            (
                "R2_STORAGE_MODE",
                "R2_ENDPOINT",
                "R2_ACCESS_KEY_ID",
                "R2_SECRET_ACCESS_KEY",
                "R2_BUCKET_CVS",
                "R2_BUCKET_EXPORTS",
            ),
        ),
        ("STAGING_OWNER_ENV", "/home/ubuntu/loker-staging.env", ("DATABASE_URL",)),
        ("PROD_OWNER_ENV", "/home/ubuntu/loker-prod.env", ("DATABASE_URL",)),
        (
            "BACKUP_ENV",
            "/home/ubuntu/loker-backup.env",
            (
                "APP_ENV",
                "R2_STORAGE_MODE",
                "R2_BACKUP_ENABLED",
                "R2_ENDPOINT",
                "R2_BACKUP_ACCESS_KEY_ID",
                "R2_BACKUP_SECRET_ACCESS_KEY",
                "R2_BUCKET_BACKUPS",
                "R2_BACKUP_ENCRYPTION_RECIPIENT",
            ),
        ),
    ],
    "z6": [
        (
            "Z6_ELT_ENV",
            "~/.config/loker-pipeline/env",
            (
                "TIA_ALGOLIA_APP_ID",
                "TIA_ALGOLIA_API_KEY",
                "TELEGRAM_BOT_TOKEN",
                "TELEGRAM_CHAT_ID",
                "LOKER_PG_DSN",
                "LOKER_VECTORS_DSN",
                "OVMS_ENDPOINT",
            ),
        ),
    ],
}
PLACEHOLDER_WORDS = {"changeme", "change-me", "placeholder", "redacted", "todo", "xxx"}
ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_LINE_RE.match(line)
        if not match:
            continue
        name, value = match.groups()
        values[name] = value.strip().strip("\"'")
    return values


def usable(value: str) -> bool:
    value = value.strip()
    if not value:
        return False
    if value.startswith("<") and value.endswith(">"):
        return False
    return value.lower() not in PLACEHOLDER_WORDS


def check_file(
    label: str, path: Path, required: tuple[str, ...], expected_mode: int
) -> list[str]:
    errors: list[str] = []
    if path.is_symlink():
        return [f"FAIL {label} {path}: symlink not allowed"]
    if not path.exists():
        return [f"FAIL {label} {path}: missing file"]
    if not path.is_file():
        return [f"FAIL {label} {path}: not a regular file"]
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode != expected_mode:
        errors.append(
            f"FAIL {label} {path}: mode {mode:03o} expected {expected_mode:03o}"
        )
    try:
        values = parse_env(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return errors + [f"FAIL {label} {path}: unreadable ({type(exc).__name__})"]
    for name in required:
        if name not in values:
            errors.append(f"FAIL {label} {path}: missing required variable {name}")
        elif not usable(values[name]):
            errors.append(f"FAIL {label} {path}: empty or placeholder variable {name}")
    if not errors:
        print(f"ok {label} {path} mode={mode:03o} vars={len(values)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=sorted(HOST_TARGETS))
    parser.add_argument("--file", action="append", default=[], metavar="PATH")
    parser.add_argument("--require", default="", help="comma-separated required variable names")
    parser.add_argument("--mode", default="600", help="required octal file mode (default 600)")
    args = parser.parse_args(argv)
    if not args.host and not args.file:
        parser.error("provide --host or at least one --file")
    try:
        expected_mode = int(args.mode, 8)
    except ValueError:
        parser.error("--mode must be an octal mode such as 600")
    required_cli = tuple(n.strip() for n in args.require.split(",") if n.strip())

    targets: list[tuple[str, Path, tuple[str, ...]]] = []
    if args.host:
        for label, raw_path, required in HOST_TARGETS[args.host]:
            targets.append((label, Path(os.path.expanduser(raw_path)), required))
    for item in args.file:
        targets.append(("ENV_FILE", Path(os.path.expanduser(item)), required_cli))

    errors: list[str] = []
    for label, path, required in targets:
        errors.extend(check_file(label, path, required, expected_mode))
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Staging-only CV parse smoke test with synthetic data (never production).

Seeds one synthetic user + CV metadata in loker_app_staging, uploads a tiny
sanitized sample PDF to R2, enqueues one cv_parse job, waits for the worker,
and reports pending fact proposals. It never prints CV bytes or credentials.
Requires APP_ENV=staging, --confirm-staging and a staging DB name.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from collections.abc import Mapping
from typing import Any

from .config import cv_delete_raw_after_parse, cv_parser_version, normalize_env
from .cv_storage import ObjectStorage, load_r2_config, open_object_storage

_SAMPLE_LINES = [
    "Staging Smoke Example",
    "smoke@example.invalid",
    "Professional Summary",
    "Synthetic backend engineer sample for staging pipeline verification.",
    "Work Experience",
    "Backend Engineer | Example Corp | Jakarta",
    "2021 - Present",
    "- Built deterministic CV parsing checks.",
    "Skills",
    "Python, Go, PostgreSQL",
    "Education",
    "Bachelor of Computer Science | Example University",
    "2017 - 2021",
]


def build_sample_pdf() -> bytes:
    def esc(value: str) -> str:
        return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 12 Tf", "72 720 Td", "14 TL"]
    for line in _SAMPLE_LINES:
        ops.append(f"({esc(line)}) Tj T*")
    ops.append("ET")
    content = "\n".join(ops).encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def _connect(dsn: str):
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(dsn, connect_timeout=5, row_factory=dict_row)


def _require_staging(env: Mapping[str, str]) -> None:
    if normalize_env(env.get("APP_ENV")) != "staging":
        raise RuntimeError("refusing to run: APP_ENV must be staging")


def run_smoke(
    *,
    dsn: str,
    r2: ObjectStorage,
    parser_version: str,
    delete_raw_after_parse: bool,
    confirm: bool,
    timeout_seconds: float,
    poll_seconds: float,
    cleanup: bool,
) -> dict[str, Any]:
    if not confirm:
        raise RuntimeError("refusing to run without --confirm-staging")

    suffix = uuid.uuid4().hex[:10]
    user_id = str(uuid.uuid4())
    cv_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())
    email = f"staging-cv-smoke-{suffix}@example.invalid"
    object_key = f"cvs/staging-smoke/{cv_id}.pdf"
    pdf = build_sample_pdf()
    sha256 = hashlib.sha256(pdf).hexdigest()
    summary: dict[str, Any] = {"ok": False}

    with _connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database() AS db")
        row = cur.fetchone()
        database = str(row["db"] if row else "")
        if database != "loker_app_staging":
            raise RuntimeError("refusing to run: connected database is not loker_app_staging")
        cur.execute(
            """
            INSERT INTO app.users (id, email, email_verified_at, display_name, status)
            VALUES (%s, %s, now(), %s, 'active')
            """,
            (user_id, email, "Staging CV Smoke"),
        )
        cur.execute(
            """
            INSERT INTO app.cv_document (
              id, user_id, file_name, mime_type, size_bytes, sha256,
              r2_object_key, status, include_in_ai_memory
            )
            VALUES (%s, %s, %s, 'application/pdf', %s, %s, %s, 'uploaded', true)
            """,
            (cv_id, user_id, "staging-smoke.pdf", len(pdf), sha256, object_key),
        )

    r2.put(object_key, pdf, content_type="application/pdf")
    try:
        payload = {
            "cv_document_id": cv_id,
            "user_id": user_id,
            "r2_object_key": object_key,
            "sha256": sha256,
            "parser_version": parser_version,
        }
        with _connect(dsn) as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.queue_job (
                  id, user_id, kind, dedupe_key, payload, status, max_attempts
                )
                VALUES (%s, %s, 'cv_parse', %s, %s::jsonb, 'queued', 3)
                """,
                (
                    job_id,
                    user_id,
                    f"cv_parse:{cv_id}:{parser_version}",
                    json.dumps(payload, separators=(",", ":")),
                ),
            )

        deadline = time.monotonic() + timeout_seconds
        job: dict[str, Any] = {}
        while time.monotonic() < deadline:
            with _connect(dsn) as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, attempts, max_attempts, last_error, result
                    FROM app.queue_job
                    WHERE id = %s
                    """,
                    (job_id,),
                )
                row = cur.fetchone()
            job = dict(row) if row else {}
            if job.get("status") in {"done", "dead", "failed", "canceled"}:
                break
            time.sleep(poll_seconds)
        if job.get("status") != "done":
            return {
                "ok": False,
                "database": database,
                "user_id": user_id,
                "cv_document_id": cv_id,
                "queue_job_id": job_id,
                "job_status": job.get("status"),
                "last_error": job.get("last_error"),
            }

        with _connect(dsn) as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, parse_error, parse_version, r2_object_key, raw_deleted_at
                FROM app.cv_document
                WHERE id = %s
                """,
                (cv_id,),
            )
            document = dict(cur.fetchone() or {})
            cur.execute(
                """
                SELECT kind, status, count(*)::int AS count
                FROM app.fact_proposal
                WHERE source_cv_id = %s
                GROUP BY kind, status
                ORDER BY kind, status
                """,
                (cv_id,),
            )
            proposal_rows = [dict(row) for row in cur.fetchall()]
            cur.execute(
                "SELECT count(*)::int AS count FROM app.fact_bank_item WHERE user_id = %s",
                (user_id,),
            )
            fact_bank_count = int((cur.fetchone() or {}).get("count") or 0)

        pending = sum(
            int(row["count"])
            for row in proposal_rows
            if row["status"] == "pending"
        )
        raw_deleted = (
            document.get("r2_object_key") is None
            and document.get("raw_deleted_at") is not None
        )
        summary = {
            "ok": True
            and bool(pending)
            and fact_bank_count == 0
            and (raw_deleted if delete_raw_after_parse else True),
            "database": database,
            "user_id": user_id,
            "cv_document_id": cv_id,
            "queue_job_id": job_id,
            "job_status": job.get("status"),
            "job_attempts": job.get("attempts"),
            "job_result": job.get("result"),
            "document_status": document.get("status"),
            "parse_version": document.get("parse_version"),
            "raw_deleted": raw_deleted,
            "proposals_pending": pending,
            "proposal_counts": proposal_rows,
            "fact_bank_items": fact_bank_count,
        }
    finally:
        if cleanup:
            try:
                r2.delete(object_key)
            except Exception:  # noqa: BLE001
                pass
            with _connect(dsn) as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM app.queue_job WHERE id = %s", (job_id,))
                cur.execute("DELETE FROM app.users WHERE id = %s", (user_id,))
            summary["cleaned_up"] = True
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-staging", action="store_true")
    parser.add_argument("--cleanup", action="store_true")
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument("--poll-seconds", type=float, default=0.5)
    args = parser.parse_args(argv)

    env = os.environ
    try:
        _require_staging(env)
        dsn = (env.get("SMOKE_DATABASE_URL") or env.get("DATABASE_URL") or "").strip()
        if not dsn:
            raise RuntimeError("SMOKE_DATABASE_URL or DATABASE_URL is required")
        if (env.get("R2_STORAGE_MODE") or "").strip().lower() != "live":
            raise RuntimeError("R2_STORAGE_MODE must be live for staging CV smoke")
        r2 = open_object_storage(config=load_r2_config(env))
        try:
            if not r2.config.configured:
                raise RuntimeError("R2 configuration is incomplete")
            summary = run_smoke(
                dsn=dsn,
                r2=r2,
                parser_version=cv_parser_version(env),
                delete_raw_after_parse=cv_delete_raw_after_parse(env),
                confirm=args.confirm_staging,
                timeout_seconds=max(args.timeout_seconds, 1.0),
                poll_seconds=max(args.poll_seconds, 0.05),
                cleanup=args.cleanup,
            )
        finally:
            r2.close()
        print(json.dumps(summary, indent=2, default=str))
        return 0 if summary.get("ok") else 1
    except Exception as exc:  # noqa: BLE001 - never print DSNs/credentials
        print(json.dumps({"ok": False, "error_type": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    sys.exit(main())

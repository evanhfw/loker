"""Operator fallback for jobs whose detail fetch fails: paste a JD manually.

Raw JD stays in silver.job.description (private backend); only metadata/aggregates
are exposed through gold. Idempotent and keeps content_hash in sync.
"""
from __future__ import annotations

from .normalize import canonical_url, job_content_hash, s_

MIN_MANUAL_JD_LENGTH = 20
MAX_MANUAL_JD_LENGTH = 15000


def prepare_manual_jd(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) < MIN_MANUAL_JD_LENGTH:
        raise ValueError(f"manual JD must be at least {MIN_MANUAL_JD_LENGTH} characters")
    return cleaned[:MAX_MANUAL_JD_LENGTH]


def set_manual_jd(conn, text: str, *, job_key: int | None = None,
                  source: str | None = None, external_id: str | None = None,
                  url: str | None = None) -> dict[str, object]:
    cleaned = prepare_manual_jd(text)
    with conn.cursor() as cur:
        if job_key is not None:
            cur.execute(
                """SELECT job_key, title, company, location, work_type, salary_text, extra,
                          description, content_hash
                   FROM silver.job WHERE job_key = %s""",
                (job_key,),
            )
        elif source and external_id:
            cur.execute(
                """SELECT job_key, title, company, location, work_type, salary_text, extra,
                          description, content_hash
                   FROM silver.job WHERE source = %s AND external_id = %s""",
                (s_(source), s_(external_id)),
            )
        elif url:
            cur.execute(
                """SELECT job_key, title, company, location, work_type, salary_text, extra,
                          description, content_hash
                   FROM silver.job WHERE canonical_url = %s""",
                (canonical_url(url, source),),
            )
        else:
            raise ValueError("select a job with --job-key, --source/--external-id, or --url")
        row = cur.fetchone()
        if not row:
            raise ValueError("job not found")
        row = dict(row)
        new_hash = job_content_hash(
            row.get("title"), row.get("company"), row.get("location"), row.get("work_type"),
            row.get("salary_text"), row.get("extra"), cleaned,
        )
        changed = row.get("description") != cleaned
        if changed or row.get("content_hash") != new_hash:
            cur.execute(
                """UPDATE silver.job
                   SET description = %s, content_hash = %s, last_verified_at = now()
                   WHERE job_key = %s""",
                (cleaned, new_hash, row["job_key"]),
            )
            conn.commit()
        return {
            "job_key": row["job_key"],
            "changed": changed,
            "content_hash": new_hash,
            "chars": len(cleaned),
        }

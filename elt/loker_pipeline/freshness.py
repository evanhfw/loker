"""Freshness lifecycle v2: TTL/expiry checks, close reports, metrics and closed audit."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import pathlib
from typing import Any

UTC = datetime.timezone.utc
DEFAULT_REPORT_SALT = "loker-close-report-v1"
REPORT_THRESHOLD_DAYS = 3
MIN_UNIQUE_REPORTS = 2
ALLOWED_REPORT_REASONS = ("closed", "expired", "not_found", "other")

TRUE_POSITIVE_REASONS = {
    "http_404", "http_410", "soft_404", "redirect_home", "expires_at",
    "enrich_404", "enrich_410", "enrich_http_404", "enrich_http_410",
}


def utc_now(now: datetime.datetime | None = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(UTC)
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def hash_reporter(identity: str, salt: str | None = None) -> str:
    """Hash a reporter identity so tables never contain raw user PII."""
    raw = str(identity or "").strip()
    if not raw:
        raise ValueError("reporter identity is required")
    secret = salt if salt is not None else (
        os.environ.get("LOKER_REPORT_HASH_SALT") or DEFAULT_REPORT_SALT
    )
    return hashlib.sha256(f"{secret}:{raw}".encode("utf-8")).hexdigest()


def normalize_report_reason(reason: str | None) -> str | None:
    if reason in ALLOWED_REPORT_REASONS:
        return reason
    return None


def report_threshold_met(
    report_count: int,
    last_verified_at: datetime.datetime | None,
    now: datetime.datetime | None = None,
    last_seen_at: datetime.datetime | None = None,
) -> bool:
    """>=2 unique reports, or >=1 when the listing was last verified >3 days ago."""
    if report_count >= MIN_UNIQUE_REPORTS:
        return True
    if report_count < 1:
        return False
    ref = last_verified_at or last_seen_at
    if ref is None:
        return True
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=UTC)
    cutoff = utc_now(now) - datetime.timedelta(days=REPORT_THRESHOLD_DAYS)
    return ref < cutoff


def expire_update(conn, now: datetime.datetime | None = None) -> int:
    """Close active listings whose source-provided expires_at has passed."""
    ts = utc_now(now)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE silver.job
            SET status = 'closed',
                status_reason = 'expires_at',
                closed_at = COALESCE(closed_at, %s),
                last_checked_at = %s
            WHERE status = 'active'
              AND expires_at IS NOT NULL
              AND expires_at <= %s
            """,
            (ts, ts, ts),
        )
        n = cur.rowcount or 0
    conn.commit()
    return n


def stale_update(conn, now: datetime.datetime | None = None) -> int:
    """Active jobs not verified within per-source TTL (portal 7d, other 14d) -> stale."""
    ts = utc_now(now)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE silver.job j
            SET status = 'stale',
                status_reason = 'ttl_expired'
            WHERE j.status = 'active'
              AND (j.expires_at IS NULL OR j.expires_at > %s)
              AND COALESCE(j.last_verified_at, j.last_seen)
                  < %s - make_interval(days => COALESCE(
                      (SELECT s.ttl_days FROM config.source s WHERE s.source = j.source), 7))
            """,
            (ts, ts),
        )
        n = cur.rowcount or 0
    conn.commit()
    return n


def zombie_update(conn, now: datetime.datetime | None = None) -> int:
    ts = utc_now(now)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE silver.job j
            SET status = 'zombie',
                status_reason = 'zombie_age'
            WHERE j.status IN ('active', 'stale')
              AND j.last_seen < %s - make_interval(days => COALESCE(
                    (SELECT s.zombie_after_days FROM config.source s WHERE s.source = j.source), 21))
            """,
            (ts,),
        )
        n = cur.rowcount or 0
    conn.commit()
    return n


def submit_close_report(
    conn,
    job_key: int,
    reporter_identity: str | None = None,
    *,
    reporter_key: str | None = None,
    reason: str | None = None,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Record one close report per reporter/job and apply the threshold.

    The caller may pass a pre-hashed reporter_key (for example from the Go API)
    or a raw identity which is hashed here; raw identity is never stored.
    """
    key = reporter_key or hash_reporter(reporter_identity or "")
    if len(key) < 16:
        raise ValueError("reporter_key must be an opaque hash")
    ts = utc_now(now)
    code = normalize_report_reason(reason)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ops.close_report (job_key, reporter_key, reason, status, created_at, updated_at)
            VALUES (%s, %s, %s, 'open', %s, %s)
            ON CONFLICT (job_key, reporter_key) DO NOTHING
            RETURNING id
            """,
            (job_key, key, code, ts, ts),
        )
        inserted = cur.fetchone() is not None
    conn.commit()
    processed = process_close_reports(conn, now=ts)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT count(*) AS reports
            FROM ops.close_report
            WHERE job_key = %s AND status IN ('open', 'accepted')
            """,
            (job_key,),
        )
        reports = int(cur.fetchone()["reports"])
        cur.execute(
            "SELECT status, last_verified_at, last_seen FROM silver.job WHERE job_key = %s",
            (job_key,),
        )
        row = cur.fetchone()
    threshold = report_threshold_met(
        reports,
        row.get("last_verified_at") if row else None,
        now=ts,
        last_seen_at=row.get("last_seen") if row else None,
    )
    return {
        "inserted": inserted,
        "job_key": job_key,
        "reports": reports,
        "job_status": row.get("status") if row else None,
        "threshold_met": threshold,
        "queued": bool(threshold and row and row.get("status") == "stale"),
        "process": processed,
    }


def process_close_reports(conn, now: datetime.datetime | None = None) -> dict[str, int]:
    """Apply close-report threshold: mark stale/queue; mark accepted reports."""
    ts = utc_now(now)
    queued = accepted = 0
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT r.job_key,
                   count(*) AS reports,
                   j.status AS job_status,
                   j.last_verified_at,
                   j.last_seen
            FROM ops.close_report r
            JOIN silver.job j ON j.job_key = r.job_key
            WHERE r.status = 'open'
            GROUP BY r.job_key, j.status, j.last_verified_at, j.last_seen
            ORDER BY r.job_key
            """
        )
        rows = cur.fetchall()

    for row in rows:
        job_key = row["job_key"]
        job_status = row["job_status"]
        reports = int(row["reports"])
        if job_status == "closed":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE ops.close_report
                    SET status = 'accepted', processed_at = %s, updated_at = %s
                    WHERE job_key = %s AND status = 'open'
                    """,
                    (ts, ts, job_key),
                )
                accepted += cur.rowcount or 0
            continue
        met = report_threshold_met(
            reports, row.get("last_verified_at"), now=ts, last_seen_at=row.get("last_seen")
        )
        if not met:
            continue
        if job_status == "active":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE silver.job
                    SET status = 'stale',
                        status_reason = 'user_report',
                        last_checked_at = %s
                    WHERE job_key = %s AND status = 'active'
                    """,
                    (ts, job_key),
                )
                queued += cur.rowcount or 0
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE ops.close_report
                SET status = 'accepted', processed_at = %s, updated_at = %s
                WHERE job_key = %s AND status = 'open'
                """,
                (ts, ts, job_key),
            )
            accepted += cur.rowcount or 0
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS open_reports FROM ops.close_report WHERE status = 'open'")
        open_reports = int(cur.fetchone()["open_reports"])
    return {
        "jobs_checked": len(rows),
        "threshold_met": sum(
            1 for row in rows
            if report_threshold_met(
                int(row["reports"]), row.get("last_verified_at"), now=ts,
                last_seen_at=row.get("last_seen"),
            )
        ),
        "queued_stale": queued,
        "accepted_reports": accepted,
        "open_reports": open_reports,
    }


def freshness_metrics(conn) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              count(*) AS total,
              count(*) FILTER (WHERE status = 'active') AS active,
              count(*) FILTER (WHERE status = 'stale') AS stale,
              count(*) FILTER (WHERE status = 'closed') AS closed,
              count(*) FILTER (WHERE status = 'zombie') AS zombie,
              count(*) FILTER (
                WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= now()
              ) AS expired_active,
              count(*) FILTER (
                WHERE status = 'active'
                  AND (expires_at IS NULL OR expires_at > now())
                  AND COALESCE(last_verified_at, last_seen) >= now() - make_interval(days =>
                      COALESCE((SELECT s.ttl_days FROM config.source s
                                WHERE s.source = job.source), 7))
              ) AS public_active
            FROM silver.job job
            """
        )
        row = cur.fetchone() or {}
    total = int(row.get("total") or 0)
    active = int(row.get("active") or 0)
    stale = int(row.get("stale") or 0)
    closed = int(row.get("closed") or 0)
    zombie = int(row.get("zombie") or 0)
    denom = active + stale
    stale_ratio = round(stale / denom, 6) if denom else 0.0
    return {
        "total": total,
        "active": active,
        "stale": stale,
        "closed": closed,
        "zombie": zombie,
        "expired_active": int(row.get("expired_active") or 0),
        "public_active": int(row.get("public_active") or 0),
        "stale_ratio": stale_ratio,
    }


def latest_sweep_meta(conn) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT run_id, started_at, finished_at, status, meta
            FROM ops.run
            WHERE kind = 'sweep'
            ORDER BY started_at DESC
            LIMIT 1
            """
        )
        row = cur.fetchone()
    if not row:
        return {}
    meta = row.get("meta") or {}
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    return {
        "run_id": row.get("run_id"),
        "status": row.get("status"),
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        **meta,
    }


def sweep_failures(meta: dict[str, Any] | None) -> int:
    if not meta:
        return 0
    if "failures" in meta:
        try:
            return int(meta["failures"] or 0)
        except Exception:
            pass
    return int(meta.get("errors") or 0) + int(meta.get("transient") or 0)


def render_prometheus_metrics(metrics: dict[str, Any], sweep_meta: dict[str, Any] | None = None) -> str:
    lines = [
        "# HELP loker_elt_jobs_total ELT jobs by lifecycle status.",
        "# TYPE loker_elt_jobs_total gauge",
        f'loker_elt_jobs_total{{status="active"}} {int(metrics.get("active", 0))}',
        f'loker_elt_jobs_total{{status="stale"}} {int(metrics.get("stale", 0))}',
        f'loker_elt_jobs_total{{status="closed"}} {int(metrics.get("closed", 0))}',
        f'loker_elt_jobs_total{{status="zombie"}} {int(metrics.get("zombie", 0))}',
        "# HELP loker_elt_closed_total Closed ELT jobs.",
        "# TYPE loker_elt_closed_total gauge",
        f'loker_elt_closed_total {int(metrics.get("closed", 0))}',
        "# HELP loker_elt_stale_ratio Stale jobs divided by active plus stale jobs.",
        "# TYPE loker_elt_stale_ratio gauge",
        f'loker_elt_stale_ratio {float(metrics.get("stale_ratio", 0.0))}',
        "# HELP loker_elt_public_active Active jobs in the public contract.",
        "# TYPE loker_elt_public_active gauge",
        f'loker_elt_public_active {int(metrics.get("public_active", 0))}',
        "# HELP loker_elt_expired_active Active jobs past expires_at awaiting closure.",
        "# TYPE loker_elt_expired_active gauge",
        f'loker_elt_expired_active {int(metrics.get("expired_active", 0))}',
    ]
    if sweep_meta is not None:
        used = (
            sweep_meta.get("per_source_used")
            or sweep_meta.get("budget_used")
            or sweep_meta.get("budget_used_today")
            or {}
        )
        budgets = sweep_meta.get("budgets") or {}
        lines.extend([
            "# HELP loker_elt_sweep_closed_total Listings closed by the latest sweep.",
            "# TYPE loker_elt_sweep_closed_total gauge",
            f'loker_elt_sweep_closed_total {int(sweep_meta.get("closed", 0))}',
            "# HELP loker_elt_sweep_failures_total Failed/transient sweep requests in the latest sweep.",
            "# TYPE loker_elt_sweep_failures_total gauge",
            f'loker_elt_sweep_failures_total {sweep_failures(sweep_meta)}',
            "# HELP loker_elt_sweep_requests_total Requests made by the latest sweep.",
            "# TYPE loker_elt_sweep_requests_total gauge",
            f'loker_elt_sweep_requests_total {int(sweep_meta.get("requests_made", 0))}',
        ])
        for source in sorted(set(used) | set(budgets)):
            value = used.get(source, 0)
            lines.append(f'loker_elt_sweep_budget_used{{source="{source}"}} {int(value or 0)}')
            lines.append(
                f'loker_elt_sweep_budget_limit{{source="{source}"}} {int(budgets.get(source, 0) or 0)}'
            )
    return "\n".join(lines) + "\n"


def write_metrics(conn, path: str | pathlib.Path | None = None,
                  sweep_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    metrics = freshness_metrics(conn)
    if sweep_meta is None:
        sweep_meta = latest_sweep_meta(conn)
    text = render_prometheus_metrics(metrics, sweep_meta)
    target = path or os.environ.get("LOKER_ELT_METRICS_PATH")
    if target:
        p = pathlib.Path(target)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + f".tmp-{os.getpid()}")
        tmp.write_text(text)
        os.replace(tmp, p)
    return {"metrics": metrics, "sweep": sweep_meta, "path": str(target) if target else None,
            "text": text}


def classify_closed_evidence(status_reason: str | None, fetch_status: int | None) -> tuple[bool, str]:
    if status_reason in TRUE_POSITIVE_REASONS:
        return True, status_reason
    if status_reason == "user_report":
        if fetch_status in (404, 410):
            return True, f"user_report+http_{fetch_status}"
        return False, "user_report_unverified"
    if status_reason in ("http_429", "http_403", "http_500", "timeout"):
        return False, f"transient_close:{status_reason}"
    if fetch_status in (404, 410):
        return True, f"fetch_http_{fetch_status}"
    return False, "unknown"


def audit_closed_jobs(conn, sample: int = 20) -> dict[str, Any]:
    """Sample closed jobs and verify closure evidence for manual audit."""
    sample = max(1, int(sample))
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM silver.job WHERE status = 'closed'")
        closed_total = int(cur.fetchone()["n"])
        cur.execute(
            """
            SELECT j.job_key, j.source, j.canonical_url, j.title, j.company,
                   j.status_reason, j.closed_at, j.last_checked_at, j.last_verified_at,
                   j.expires_at, f.http_status AS fetch_status
            FROM silver.job j
            LEFT JOIN LATERAL (
              SELECT bf.http_status
              FROM bronze.fetch bf
              WHERE bf.url = j.canonical_url AND bf.query_id = 'sweep'
              ORDER BY bf.requested_at DESC
              LIMIT 1
            ) f ON true
            WHERE j.status = 'closed'
            ORDER BY COALESCE(j.closed_at, j.last_verified_at, j.last_seen) DESC, j.job_key DESC
            LIMIT %s
            """,
            (sample,),
        )
        rows = cur.fetchall()
    samples = []
    true_positives = false_positives = unknown = 0
    for row in rows:
        verified, evidence = classify_closed_evidence(row.get("status_reason"), row.get("fetch_status"))
        rec = {k: row.get(k) for k in (
            "job_key", "source", "canonical_url", "title", "company", "status_reason",
            "closed_at", "last_checked_at", "last_verified_at", "expires_at", "fetch_status",
        )}
        rec["verified"] = verified
        rec["evidence"] = evidence
        samples.append(rec)
        if verified:
            true_positives += 1
        elif evidence == "unknown" or evidence == "user_report_unverified":
            unknown += 1
        else:
            false_positives += 1
    return {
        "closed_total": closed_total,
        "sampled": len(samples),
        "true_positives": true_positives,
        "false_positives": false_positives,
        "unknown": unknown,
        "true_positive_ratio": round(true_positives / len(samples), 3) if samples else 0.0,
        "samples": samples,
    }

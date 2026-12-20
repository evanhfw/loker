"""Ingest: jalankan query config via adapter, upsert silver, catat ops.run / run_query_stat.
Plus sweeper pool-driven, zombie update, prune raw."""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .adapters import REGISTRY
from .config import load_cfg, sources_map
from .fetcher import AdapterError, Fetcher, RunContext, SourceBlocked, sanitize_error
from .freshness import (
    expire_update,
    process_close_reports,
    stale_update,
    utc_now,
    zombie_update,
)
from .normalize import build_eval_config
from .store import upsert_job

__all__ = [
    "classify_sweep_response",
    "expire_update",
    "load_sweep_budgets",
    "process_close_reports",
    "run_sweep",
    "stale_update",
    "zombie_update",
]

TZ = ZoneInfo("Asia/Jakarta")
_LAST_RUN_ID = {"ts": "", "seq": 0}

SWEEP_BUDGET_ENV = {
    "linkedin": "LOKER_SWEEP_LINKEDIN_BUDGET",
    "jobstreet": "LOKER_SWEEP_JOBSTREET_BUDGET",
}

SOFT_404_RE = re.compile(
    r"(no longer accepting applications|this job is no longer available|"
    r"lowongan(?: kerja)?(?: ini)?(?: sudah)? (?:ditutup|tidak tersedia|berakhir|tidak aktif)|"
    r"tidak lagi menerima lamaran|posisi(?: ini)? sudah ditutup|"
    r"job (?:is )?(?:closed|expired|no longer available)|vacancy (?:closed|expired)|"
    r"job posting (?:is )?(?:closed|expired)|listing (?:is )?(?:closed|expired)|"
    r"position (?:has been|is) filled|lowongan sudah tidak tersedia|"
    r"maaf,? lowongan)",
    re.I,
)


def _host_key(url: str) -> str:
    host = (urlsplit(url).netloc or "").lower()
    return host[4:] if host.startswith("www.") else host


def _redirected_home(orig: str, final: str | None) -> bool:
    if not final:
        return False
    try:
        a = urlsplit(orig)
        b = urlsplit(final)
    except Exception:
        return False
    if _host_key(orig) != _host_key(final):
        return False
    ap = (a.path or "").rstrip("/")
    bp = (b.path or "").rstrip("/")
    if ap == bp:
        return False
    return bp in ("", "/home", "/search", "/jobs", "/career", "/karir", "/lowongan")


def classify_sweep_response(
    original_url: str,
    status: int | None,
    body: bytes | str | None = None,
    final_url: str | None = None,
) -> tuple[str, str | None]:
    """Classify one sweeper response as ('closed'|'active'|'transient', reason)."""
    if status in (404, 410):
        return "closed", f"http_{status}"
    if status == 200:
        text = body.decode("utf-8", "ignore") if isinstance(body, (bytes, bytearray)) else (body or "")
        if SOFT_404_RE.search(text[:200000]):
            return "closed", "soft_404"
        if _redirected_home(original_url, final_url):
            return "closed", "redirect_home"
        return "active", None
    return "transient", f"http_{status}" if status else "transport_error"


def load_sweep_budgets(env: dict | None = None) -> dict[str, int]:
    """Configurable daily LinkedIn/JobStreet budgets (0 disables a source)."""
    source_env = os.environ if env is None else env
    out: dict[str, int] = {}
    for source, name in SWEEP_BUDGET_ENV.items():
        raw = source_env.get(name, "0")
        try:
            out[source] = max(0, int(str(raw or "0").strip()))
        except (TypeError, ValueError):
            out[source] = 0
    return out


def load_sweep_daily_used(conn, budget_date, sources) -> dict[str, int]:
    keys = list(sources or [])
    if not keys:
        return {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT source, used FROM ops.sweep_budget WHERE budget_date = %s AND source = ANY(%s)",
            (budget_date, keys),
        )
        return {r["source"]: int(r["used"] or 0) for r in cur.fetchall()}


def reserve_sweep_budget(conn, source: str, budget_date, daily_limit: int) -> bool:
    """Atomically reserve one daily request slot; never exceeds daily_limit."""
    if daily_limit <= 0:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ops.sweep_budget (source, budget_date, used, daily_limit, updated_at)
            VALUES (%s, %s, 1, %s, now())
            ON CONFLICT (source, budget_date) DO UPDATE SET
              used = ops.sweep_budget.used + 1,
              daily_limit = EXCLUDED.daily_limit,
              updated_at = now()
            WHERE ops.sweep_budget.used < EXCLUDED.daily_limit
            RETURNING used
            """,
            (source, budget_date, daily_limit),
        )
        row = cur.fetchone()
    conn.commit()
    return row is not None


def now_local() -> datetime.datetime:
    return datetime.datetime.now(TZ)


def new_run_id(kind: str) -> str:
    ts = now_local().strftime("%Y%m%d-%H%M%S")
    if ts == _LAST_RUN_ID["ts"]:
        _LAST_RUN_ID["seq"] += 1
        suffix = f"-{_LAST_RUN_ID['seq']}"
    else:
        _LAST_RUN_ID["ts"] = ts
        _LAST_RUN_ID["seq"] = 0
        suffix = ""
    return f"{ts}-{kind}{suffix}"


def weekday_short() -> str:
    return now_local().strftime("%a").lower()  # mon..sun


def select_queries(conn, kind: str, only_source: str | None = None, limit: int | None = None) -> list[dict]:
    with conn.cursor() as cur:
        if kind == "discovery":
            cur.execute(
                "SELECT * FROM config.query WHERE enabled AND tier='discovery' ORDER BY sort, query_id"
            )
        elif kind == "nightly":
            wd = weekday_short()
            cur.execute(
                """
                SELECT * FROM config.query
                WHERE enabled AND (
                  (tier='nightly' AND (shard IS NULL OR shard = %s))
                  OR (tier='weekly' AND shard = %s)
                )
                ORDER BY sort, query_id
                """,
                (wd, wd),
            )
        else:
            cur.execute("SELECT * FROM config.query WHERE enabled AND tier = %s ORDER BY sort, query_id", (kind,))
        rows = cur.fetchall()
    if only_source:
        rows = [r for r in rows if r["source"] == only_source]
    if limit:
        rows = rows[:limit]
    return rows


def run_ingest(conn, kind: str, cfg: dict | None = None, only_source: str | None = None,
               limit_queries: int | None = None) -> dict:
    """Jalankan semua query untuk tier `kind` ('discovery' | 'nightly' | ...)."""
    cfg = cfg or load_cfg()
    sources = sources_map(cfg)
    evcfg = build_eval_config(cfg["taxonomy"])
    run_id = new_run_id(kind)

    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ops.run (run_id, kind, started_at, status) VALUES (%s, %s, now(), 'running')",
            (run_id, kind),
        )
    conn.commit()

    queries = select_queries(conn, kind, only_source=only_source, limit=limit_queries)
    fetcher = Fetcher(conn, run_id, cfg)
    totals = {"fetched": 0, "parsed": 0, "new": 0, "kept": 0, "kept_seen": 0, "dupes": 0, "errors": 0}
    new_by_source: dict[str, int] = {}
    seen_in_run: set[tuple] = set()

    try:
        for q in queries:
            source = q["source"]
            source_cfg = sources.get(source, {})
            if not source_cfg.get("enabled", True):
                continue
            adapter_name = source_cfg.get("adapter") or source
            fn = REGISTRY.get(adapter_name)
            qid = q["query_id"]
            t0 = time.monotonic()
            err = None
            records: list[dict] = []
            if not fn:
                err = f"adapter not found: {adapter_name}"
            else:
                ctx = RunContext(fetcher, source, q, source_cfg)
                try:
                    records = fn(ctx, q) or []
                except SourceBlocked as e:
                    err = sanitize_error(e)
                except AdapterError as e:
                    err = sanitize_error(f"{type(e).__name__}: {e}")
                except Exception as e:
                    err = sanitize_error(f"{type(e).__name__}: {e}")
            dur = int((time.monotonic() - t0) * 1000)

            new_count = 0
            kept = 0
            kept_seen = 0
            if err:
                totals["errors"] += 1
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO silver.ingest_error (run_id, source, query_id, error) VALUES (%s, %s, %s, %s)",
                            (run_id, source, qid, err),
                        )
                    conn.commit()
                except Exception:
                    conn.rollback()
            else:
                try:
                    for rec in records:
                        rec = dict(rec)
                        rec["source"] = source
                        ext = str(rec.get("external_id") or rec.get("id") or rec.get("url") or "")
                        key = (source, ext)
                        if key in seen_in_run:
                            totals["dupes"] += 1
                        seen_in_run.add(key)
                        try:
                            job_key, inserted, eligible = upsert_job(
                                conn, rec, evcfg, bonus=int(source_cfg.get("bonus", 0) or 0),
                                query_id=qid,
                            )
                        except Exception as e:
                            conn.rollback()
                            totals["errors"] += 1
                            with conn.cursor() as cur:
                                cur.execute(
                                    "INSERT INTO silver.ingest_error (run_id, source, query_id, url, error) VALUES (%s, %s, %s, %s, %s)",
                                    (run_id, source, qid, rec.get("url"), sanitize_error(f"upsert: {e}")),
                                )
                            conn.commit()
                            continue
                        if inserted:
                            new_count += 1
                            new_by_source[source] = new_by_source.get(source, 0) + 1
                        if eligible:
                            kept += 1
                            if not inserted:
                                kept_seen += 1
                    conn.commit()
                except Exception:
                    conn.rollback()
            totals["fetched"] += len(records)
            totals["parsed"] += len(records)
            totals["new"] += new_count
            totals["kept"] += kept
            totals["kept_seen"] += kept_seen
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ops.run_query_stat (run_id, query_id, source, fetched, parsed,
                                                    new_count, kept, error, duration_ms)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (run_id, query_id) DO UPDATE SET
                      source=EXCLUDED.source, fetched=EXCLUDED.fetched, parsed=EXCLUDED.parsed,
                      new_count=EXCLUDED.new_count, kept=EXCLUDED.kept, error=EXCLUDED.error,
                      duration_ms=EXCLUDED.duration_ms
                    """,
                    (run_id, qid, source, len(records), len(records), new_count, kept, err, dur),
                )
            conn.commit()

        meta = {
            "kept": totals["kept"],
            "kept_seen": totals["kept_seen"],
            "dupes": totals["dupes"],
            "new_by_source": new_by_source,
            "blocked_sources": fetcher.blocked_reasons,
            "requests_made": fetcher.requests_made,
            "queries": len(queries),
        }
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE ops.run SET finished_at=now(), status='ok', fetched=%s, parsed=%s,
                       new_jobs=%s, errors=%s, meta=%s::jsonb
                WHERE run_id=%s
                """,
                (totals["fetched"], totals["parsed"], totals["new"], totals["errors"],
                 json.dumps(meta), run_id),
            )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE ops.run SET finished_at=now(), status='failed', errors=errors+1 WHERE run_id=%s",
                    (run_id,),
                )
            conn.commit()
        except Exception:
            pass
        raise

    out = {"run_id": run_id, "kind": kind, "queries": len(queries), **totals, "new_by_source": new_by_source,
           "blocked_sources": fetcher.blocked_reasons}
    return out


def run_sweep(
    conn,
    budget: int = 1500,
    cfg: dict | None = None,
    *,
    now: datetime.datetime | None = None,
    fetcher: Fetcher | None = None,
) -> dict:
    """Re-cek URL detail lowongan relevan (pool-driven).

    Priority: (1) user-reported close reports, (2) active oldest seen/verified,
    (3) stale/zombie. 404/410, redirect home/search, soft-404 → closed; 200 valid →
    active + timestamps. LinkedIn/JobStreet use configurable daily budgets with
    atomic budget ledger rows and the Fetcher circuit breaker.
    """
    cfg = cfg or load_cfg()
    run_id = new_run_id("sweep")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ops.run (run_id, kind, started_at, status) VALUES (%s, 'sweep', now(), 'running')",
            (run_id,),
        )
    conn.commit()

    ts = utc_now(now)
    budget_date = ts.astimezone(TZ).date()
    expired = expire_update(conn, now=ts)
    budgets = load_sweep_budgets()
    used_today = load_sweep_daily_used(conn, budget_date, budgets.keys())
    remaining = {s: max(0, cap - used_today.get(s, 0)) for s, cap in budgets.items()}
    report_stats: dict = {}
    try:
        report_stats = process_close_reports(conn, now=ts)
    except Exception:
        conn.rollback()
        report_stats = {"error": "close_report processing failed"}

    with conn.cursor() as cur:
        cur.execute(
            """
            WITH ranked AS (
              SELECT
                j.job_key,
                j.source,
                j.canonical_url,
                j.status,
                COALESCE(j.last_verified_at, j.last_seen) AS verified_ref,
                CASE
                  WHEN EXISTS (
                    SELECT 1 FROM ops.close_report r
                    WHERE r.job_key = j.job_key AND r.status IN ('open', 'accepted')
                  ) THEN 0
                  WHEN j.status = 'active' THEN 1
                  ELSE 2
                END AS priority,
                CASE WHEN j.status = 'stale' THEN 0 WHEN j.status = 'zombie' THEN 1 ELSE 2 END AS stale_rank,
                CASE WHEN EXISTS (
                  SELECT 1 FROM ops.session_verdict v
                  WHERE v.job_key = j.job_key AND v.verdict = 'pick'
                ) THEN 0 ELSE 1 END AS pick_rank,
                CASE WHEN EXISTS (
                  SELECT 1 FROM ops.session_emit e WHERE e.job_key = j.job_key
                ) THEN 1 ELSE 0 END AS emitted_rank,
                row_number() OVER (
                  PARTITION BY j.source
                  ORDER BY
                    CASE
                      WHEN EXISTS (
                        SELECT 1 FROM ops.close_report r2
                        WHERE r2.job_key = j.job_key AND r2.status IN ('open', 'accepted')
                      ) THEN 0
                      WHEN j.status = 'active' THEN 1
                      ELSE 2
                    END,
                    COALESCE(j.last_verified_at, j.last_seen) ASC NULLS FIRST,
                    CASE WHEN j.status = 'stale' THEN 0 WHEN j.status = 'zombie' THEN 1 ELSE 2 END
                ) AS source_rank
              FROM silver.job j
              WHERE (
                  j.eligible OR EXISTS (
                    SELECT 1 FROM ops.close_report r3
                    WHERE r3.job_key = j.job_key AND r3.status IN ('open', 'accepted')
                  )
                )
                AND j.status IN ('active', 'stale', 'zombie')
                AND NOT (
                  j.status = 'active' AND j.expires_at IS NOT NULL AND j.expires_at <= %s
                )
            )
            SELECT job_key, source, canonical_url, status, priority, verified_ref,
                   stale_rank, pick_rank, emitted_rank
            FROM ranked
            WHERE (source = 'linkedin' AND source_rank <= %s)
               OR (source = 'jobstreet' AND source_rank <= %s)
               OR source NOT IN ('linkedin', 'jobstreet')
            ORDER BY
              priority ASC,
              CASE WHEN priority = 1 THEN verified_ref END ASC NULLS FIRST,
              stale_rank ASC,
              verified_ref ASC NULLS FIRST,
              pick_rank ASC,
              emitted_rank ASC,
              job_key ASC
            LIMIT %s
            """,
            (ts, remaining.get("linkedin", 0), remaining.get("jobstreet", 0), max(0, int(budget))),
        )
        pool = cur.fetchall()

    fetcher = fetcher or Fetcher(conn, run_id, cfg)
    closed = active = transient = errors = skipped = 0
    checked = 0
    soft404 = redirect_home = 0
    circuit_skips = 0
    closed_by_reason: dict[str, int] = {}
    requested_by_source: dict[str, int] = {}
    budget_reserved: dict[str, int] = {}

    def _mark_parse(res, ok: bool, err: str | None = None) -> None:
        fetch_id = getattr(res, "fetch_id", None)
        if fetch_id is not None:
            fetcher.mark_parse(fetch_id, ok, err)

    for i, job in enumerate(pool):
        src = job["source"]
        if src in getattr(fetcher, "_blocked", set()):
            skipped += 1
            circuit_skips += 1
            continue
        cap = budgets.get(src)
        if cap is not None:
            if used_today.get(src, 0) >= cap:
                skipped += 1
                continue
            if not reserve_sweep_budget(conn, src, budget_date, cap):
                skipped += 1
                continue
            used_today[src] = used_today.get(src, 0) + 1
            budget_reserved[src] = budget_reserved.get(src, 0) + 1
        try:
            res = fetcher.request(src, "sweep", job["canonical_url"], timeout=20,
                                  persist_body=False)
        except SourceBlocked:
            skipped += 1
            circuit_skips += 1
            continue
        except Exception:
            errors += 1
            requested_by_source[src] = requested_by_source.get(src, 0) + 1
            continue
        requested_by_source[src] = requested_by_source.get(src, 0) + 1
        checked += 1
        body = getattr(res, "body_bytes", None) or b""
        outcome, reason = classify_sweep_response(
            job["canonical_url"], getattr(res, "status", None), body,
            getattr(res, "final_url", None),
        )
        if outcome == "closed":
            reason = reason or "closed"
            closed_by_reason[reason] = closed_by_reason.get(reason, 0) + 1
            if reason == "soft_404":
                soft404 += 1
            elif reason == "redirect_home":
                redirect_home += 1
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE silver.job
                    SET status = 'closed',
                        status_reason = %s,
                        closed_at = COALESCE(closed_at, %s),
                        last_verified_at = %s,
                        last_checked_at = %s
                    WHERE job_key = %s
                    """,
                    (reason, ts, ts, ts, job["job_key"]),
                )
                cur.execute(
                    """
                    UPDATE ops.close_report
                    SET status = 'accepted', processed_at = %s, updated_at = %s
                    WHERE job_key = %s AND status IN ('open', 'accepted')
                    """,
                    (ts, ts, job["job_key"]),
                )
            closed += 1
            _mark_parse(res, True)
        elif outcome == "active":
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE silver.job
                    SET last_seen = %s,
                        last_verified_at = %s,
                        last_checked_at = %s,
                        status = 'active',
                        status_reason = NULL,
                        closed_at = NULL
                    WHERE job_key = %s
                    """,
                    (ts, ts, ts, job["job_key"]),
                )
                cur.execute(
                    """
                    UPDATE ops.close_report
                    SET status = 'rejected', processed_at = %s, updated_at = %s
                    WHERE job_key = %s AND status IN ('open', 'accepted')
                    """,
                    (ts, ts, job["job_key"]),
                )
            active += 1
            _mark_parse(res, True)
        else:
            transient += 1
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE silver.job SET last_checked_at = %s WHERE job_key = %s",
                    (ts, job["job_key"]),
                )
            _mark_parse(res, False, f"http {getattr(res, 'status', None)}")
        if (i + 1) % 25 == 0:
            conn.commit()
    conn.commit()

    daily_used = {s: used_today.get(s, 0) for s in budgets}
    meta = {
        "pool": len(pool),
        "expired": expired,
        "checked": checked,
        "closed": closed,
        "active": active,
        "transient": transient,
        "errors": errors,
        "failures": errors + transient,
        "skipped_budget": skipped,
        "circuit_breaker_skips": circuit_skips,
        "soft404": soft404,
        "redirect_home": redirect_home,
        "closed_by_reason": closed_by_reason,
        "per_source_used": requested_by_source,
        "budget_reserved": budget_reserved,
        "budgets": budgets,
        "budget_used_today": daily_used,
        "budget_remaining": {s: max(0, cap - daily_used.get(s, 0)) for s, cap in budgets.items()},
        "budget_date": budget_date.isoformat(),
        "reports": report_stats,
        "blocked_sources": getattr(fetcher, "blocked_reasons", {}),
        "requests_made": getattr(fetcher, "requests_made", 0),
    }
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE ops.run SET finished_at=now(), status='ok', fetched=%s, parsed=%s, errors=%s, meta=%s::jsonb
            WHERE run_id=%s
            """,
            (len(pool), active, errors, json.dumps(meta, default=str), run_id),
        )
    conn.commit()
    return {"run_id": run_id, **meta}


def prune_raw(conn, retention_days: int = 21) -> dict:
    base = (pathlib.Path(__import__("os").environ.get("LOKER_DATA_DIR", "/home/evan/.local/share/loker-pipeline")) / "raw").resolve()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT body_path FROM bronze.fetch WHERE body_path IS NOT NULL AND requested_at >= now() - make_interval(days => %s)",
            (retention_days,),
        )
        keep = {r["body_path"] for r in cur.fetchall()}
        cur.execute("SELECT DISTINCT body_path FROM bronze.fetch WHERE body_path IS NOT NULL")
        allp = {r["body_path"] for r in cur.fetchall()}
    removed = 0
    freed = 0
    for p in allp - keep:
        pp = pathlib.Path(p)
        try:
            if base in pp.resolve().parents and pp.exists():
                freed += pp.stat().st_size
                pp.unlink()
                removed += 1
        except Exception:
            pass
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE bronze.fetch SET body_path=NULL WHERE body_path IS NOT NULL AND requested_at < now() - make_interval(days => %s)",
            (retention_days,),
        )
    conn.commit()
    return {"files_removed": removed, "bytes_freed": freed}

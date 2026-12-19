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
from .normalize import build_eval_config
from .store import upsert_job

TZ = ZoneInfo("Asia/Jakarta")
_LAST_RUN_ID = {"ts": "", "seq": 0}

SOFT_404_RE = re.compile(
    r"(no longer accepting applications|this job is no longer available|"
    r"lowongan(?: kerja)?(?: ini)?(?: sudah)? (?:ditutup|tidak tersedia|berakhir)|"
    r"tidak lagi menerima lamaran|posisi(?: ini)? sudah ditutup|"
    r"job (?:is )?(?:closed|expired|no longer available)|vacancy (?:closed|expired)|"
    r"maaf,? lowongan)",
    re.I,
)


def _redirected_home(orig: str, final: str | None) -> bool:
    if not final:
        return False
    try:
        a = urlsplit(orig)
        b = urlsplit(final)
    except Exception:
        return False
    if (a.netloc or "").lower() != (b.netloc or "").lower():
        return False
    ap = (a.path or "").rstrip("/")
    bp = (b.path or "").rstrip("/")
    if ap == bp:
        return False
    return bp in ("", "/home", "/search", "/jobs", "/career", "/karir", "/lowongan")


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


def run_sweep(conn, budget: int = 1500, cfg: dict | None = None) -> dict:
    """Re-cek URL detail lowongan relevan (pool-driven).

    P0.2: 404/410, redirect ke home/search, atau soft-404 marker → `closed`.
    200 valid → `last_verified_at=now()`, aktif kembali. Sumber dengan budget 0
    (LinkedIn default 0 karena rate 0.03; JobStreet butuh CDP) dilewati dulu.
    """
    cfg = cfg or load_cfg()
    run_id = new_run_id("sweep")
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ops.run (run_id, kind, started_at, status) VALUES (%s, 'sweep', now(), 'running')",
            (run_id,),
        )
    conn.commit()
    budgets = {
        "linkedin": int(os.environ.get("LOKER_SWEEP_LINKEDIN_BUDGET", "0") or 0),
        "jobstreet": int(os.environ.get("LOKER_SWEEP_JOBSTREET_BUDGET", "0") or 0),
    }
    exclude = [s for s, b in budgets.items() if b <= 0]
    used: dict[str, int] = {}
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT j.job_key, j.source, j.canonical_url, j.status
            FROM silver.job j
            WHERE j.eligible AND j.status IN ('active', 'zombie', 'stale')
              AND NOT (j.source = ANY(%s))
            ORDER BY
              CASE WHEN EXISTS (SELECT 1 FROM ops.session_verdict v
                                WHERE v.job_key = j.job_key AND v.verdict = 'pick') THEN 0
                   WHEN NOT EXISTS (SELECT 1 FROM ops.session_emit e WHERE e.job_key = j.job_key) THEN 1
                   ELSE 2 END,
              CASE WHEN j.status = 'stale' THEN 0 WHEN j.status = 'zombie' THEN 1 ELSE 2 END,
              COALESCE(j.last_verified_at, j.last_seen) ASC
            LIMIT %s
            """,
            (exclude, budget),
        )
        pool = cur.fetchall()
    fetcher = Fetcher(conn, run_id, cfg)
    closed = active = transient = errors = skipped = 0
    soft404 = redirect_home = 0
    for i, job in enumerate(pool):
        src = job["source"]
        if src in fetcher._blocked or src in exclude:
            skipped += 1
            continue
        cap = budgets.get(src)
        if cap is not None and used.get(src, 0) >= cap:
            skipped += 1
            continue
        try:
            res = fetcher.request(src, "sweep", job["canonical_url"], timeout=20,
                                  persist_body=False)
        except SourceBlocked:
            skipped += 1
            continue
        except Exception:
            errors += 1
            continue
        used[src] = used.get(src, 0) + 1
        st = res.status
        mark_closed = False
        if st in (404, 410):
            mark_closed = True
        elif st == 200:
            body = (res.body_bytes or b"")[:200000].decode("utf-8", "ignore")
            if SOFT_404_RE.search(body):
                mark_closed = True
                soft404 += 1
            elif _redirected_home(job["canonical_url"], getattr(res, "final_url", None)):
                mark_closed = True
                redirect_home += 1
        if mark_closed:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE silver.job SET status='closed', last_verified_at=now() WHERE job_key=%s",
                    (job["job_key"],),
                )
            closed += 1
            fetcher.mark_parse(res.fetch_id, True)
        elif st == 200:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE silver.job SET last_seen=now(), last_verified_at=now(), status='active'
                       WHERE job_key=%s""",
                    (job["job_key"],),
                )
            active += 1
            fetcher.mark_parse(res.fetch_id, True)
        else:
            transient += 1
            fetcher.mark_parse(res.fetch_id, False, f"http {st}")
        if (i + 1) % 25 == 0:
            conn.commit()
    conn.commit()
    meta = {"pool": len(pool), "closed": closed, "active": active, "transient": transient,
            "errors": errors, "skipped_budget": skipped, "soft404": soft404,
            "redirect_home": redirect_home, "per_source_used": used, "budgets": budgets,
            "blocked_sources": fetcher.blocked_reasons, "requests_made": fetcher.requests_made}
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE ops.run SET finished_at=now(), status='ok', fetched=%s, parsed=%s, errors=%s, meta=%s::jsonb
            WHERE run_id=%s
            """,
            (len(pool), active, errors, json.dumps(meta), run_id),
        )
    conn.commit()
    return {"run_id": run_id, **meta}


def stale_update(conn) -> int:
    """active yang tidak terverifikasi dalam TTL per source → stale (disembunyikan)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE silver.job j SET status='stale'
            WHERE j.status='active'
              AND COALESCE(j.last_verified_at, j.last_seen) < now() - make_interval(days =>
                    COALESCE((SELECT s.ttl_days FROM config.source s WHERE s.source = j.source), 7))
            """
        )
        n = cur.rowcount or 0
    conn.commit()
    return n


def zombie_update(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE silver.job j SET status='zombie'
            WHERE j.status IN ('active', 'stale')
              AND j.last_seen < now() - make_interval(days => COALESCE(
                    (SELECT s.zombie_after_days FROM config.source s WHERE s.source = j.source), 21))
            """
        )
        n = cur.rowcount or 0
    conn.commit()
    return n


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

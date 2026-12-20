"""CLI: loker-pipeline <subcommand>."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys

from . import (
    alerts,
    backfill as backfill_mod,
    coverage,
    db,
    emit as emit_mod,
    embeddings,
    extract,
    freshness,
    housekeeping,
    ingest,
    verdicts,
)
from .config import ROOT, load_env, sync_config


def _connect():
    load_env()
    return db.connect()


def _dbt_build() -> None:
    env = os.environ.copy()
    dbt_bin = pathlib.Path(sys.executable).parent / "dbt"
    if not dbt_bin.exists():
        dbt_bin = "dbt"
    cmd = [str(dbt_bin), "build", "--profiles-dir", "."]
    proc = subprocess.run(cmd, cwd=str(ROOT / "dbt"), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)
    log_dir = ROOT / "dbt" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "last_build.log").write_text(proc.stdout or "")
    if proc.returncode != 0:
        sys.stderr.write((proc.stdout or "")[-4000:] + "\n")
        raise RuntimeError(f"dbt build failed (rc={proc.returncode})")


def cmd_migrate(args):
    conn = _connect()
    try:
        for p in sorted((ROOT / "sql" / "migrations").glob("*.sql")):
            with conn.cursor() as cur:
                cur.execute(p.read_text())
            conn.commit()
            print("applied", p.name)
    finally:
        conn.close()


def cmd_config_sync(args):
    conn = _connect()
    try:
        counts = sync_config(conn)
        print(json.dumps(counts, ensure_ascii=False))
    finally:
        conn.close()


def cmd_backfill(args):
    conn = _connect()
    try:
        res = backfill_mod.backfill_legacy(conn, quiet=args.quiet)
        print(json.dumps(res, ensure_ascii=False))
    finally:
        conn.close()


def cmd_digest(args):
    conn = _connect()
    try:
        with db.advisory_lock(conn):
            try:
                sync_config(conn)
                verdicts.load_verdicts(conn)
                if not args.skip_ingest:
                    ingest.run_ingest(conn, "discovery", only_source=args.only_source,
                                      limit_queries=args.limit_queries)
                if not args.skip_extract:
                    extract.run_extract(conn)
                _dbt_build()
                emit_mod.emit(conn, dry_run=args.dry_run, limit=args.limit)
                if not args.dry_run:
                    alerts.check_alerts(conn)
            except Exception as e:
                try:
                    alerts.notify_failure(conn, "digest_failed", str(e))
                except Exception:
                    pass
                raise
    finally:
        conn.close()


def cmd_nightly(args):
    conn = _connect()
    try:
        with db.advisory_lock(conn):
            run_id = None
            try:
                sync_config(conn)
                verdicts.load_verdicts(conn)
                ing = ingest.run_ingest(conn, "nightly", only_source=args.only_source,
                                        limit_queries=args.limit_queries)
                run_id = ing["run_id"]
                reports = freshness.process_close_reports(conn)
                expired = ingest.expire_update(conn)
                sw = {} if args.skip_sweep else ingest.run_sweep(conn, budget=args.sweep_budget)
                stales = ingest.stale_update(conn)
                zombies = ingest.zombie_update(conn)
                ex = {} if args.skip_extract else extract.run_extract(conn)
                _dbt_build()
                coverage_snapshot = coverage.capture_snapshot(conn, run_id=run_id)
                pr = ingest.prune_raw(conn, retention_days=args.prune_days)
                metrics = freshness.write_metrics(conn, sweep_meta=sw or None)
                fired = alerts.check_alerts(conn, run_id=run_id)
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE ops.run SET finished_at=now(), status='ok' WHERE run_id=%s",
                        (run_id,),
                    )
                conn.commit()
                print(json.dumps({"ingest": ing, "reports": reports, "expired": expired,
                                  "sweep": sw, "stale": stales, "zombies": zombies,
                                  "extract": ex, "coverage_snapshot": coverage_snapshot,
                                  "prune": pr, "metrics": metrics["metrics"],
                                  "metrics_path": metrics["path"], "alerts": fired},
                                 ensure_ascii=False, default=str))
            except Exception as e:
                if run_id:
                    try:
                        conn.rollback()
                        with conn.cursor() as cur:
                            cur.execute(
                                "UPDATE ops.run SET finished_at=now(), status='failed', "
                                "errors=errors+1 WHERE run_id=%s",
                                (run_id,),
                            )
                        conn.commit()
                    except Exception:
                        pass
                try:
                    alerts.notify_failure(conn, "nightly_failed", str(e))
                except Exception:
                    pass
                raise
    finally:
        conn.close()


def cmd_emit(args):
    conn = _connect()
    try:
        emit_mod.emit(conn, dry_run=args.dry_run, limit=args.limit)
    finally:
        conn.close()


def cmd_ingest(args):
    conn = _connect()
    try:
        print(json.dumps(ingest.run_ingest(conn, args.tier, only_source=args.only_source,
                                          limit_queries=args.limit_queries),
                         ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_extract(args):
    conn = _connect()
    try:
        print(json.dumps(extract.run_extract(conn, limit=args.limit, force=args.force,
                                             source=args.source),
                         ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_enrich(args):
    from .enrich import run_enrich

    conn = _connect()
    try:
        print(json.dumps(run_enrich(conn, source=args.source, limit=args.limit,
                                    delay=args.delay, eligible_only=args.eligible_only),
                         ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_sweep(args):
    conn = _connect()
    try:
        print(json.dumps(ingest.run_sweep(conn, budget=args.budget), ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_expire(args):
    conn = _connect()
    try:
        print(json.dumps({
            "expired": ingest.expire_update(conn),
            "stale": ingest.stale_update(conn),
            "zombie": ingest.zombie_update(conn),
        }, ensure_ascii=False))
    finally:
        conn.close()


def cmd_process_reports(args):
    conn = _connect()
    try:
        print(json.dumps(freshness.process_close_reports(conn), ensure_ascii=False))
    finally:
        conn.close()


def cmd_report_closed(args):
    conn = _connect()
    try:
        res = freshness.submit_close_report(
            conn, args.job_key,
            reporter_identity=args.reporter,
            reporter_key=args.reporter_key,
            reason=args.reason,
        )
        print(json.dumps(res, ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_metrics(args):
    conn = _connect()
    try:
        out = freshness.write_metrics(conn, path=args.path)
        print(out["text"], end="")
    finally:
        conn.close()


def cmd_audit_closed(args):
    conn = _connect()
    try:
        print(json.dumps(freshness.audit_closed_jobs(conn, sample=args.sample),
                         ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_load_verdicts(args):
    conn = _connect()
    try:
        print(json.dumps(verdicts.load_verdicts(conn), ensure_ascii=False))
    finally:
        conn.close()


def cmd_prune(args):
    conn = _connect()
    try:
        print(json.dumps(ingest.prune_raw(conn, retention_days=args.days), ensure_ascii=False))
    finally:
        conn.close()


def cmd_check_alerts(args):
    conn = _connect()
    try:
        fired = alerts.check_alerts(conn)
        print(json.dumps({"fired": fired}, ensure_ascii=False))
    finally:
        conn.close()


def cmd_alert_test(args):
    conn = _connect()
    try:
        ok = alerts.send_telegram(conn, "test", "[Loker pipeline] test alert (manual)", dedupe_hours=0, force=True)
        print(json.dumps({"sent": ok}))
    finally:
        conn.close()


def cmd_housekeeping(args):
    conn = _connect()
    try:
        res = housekeeping.run(
            conn,
            apply=args.apply,
            run_id=args.run_id,
            retention_days=args.retention_days,
        )
        print(json.dumps(res, ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_coverage(args):
    conn = _connect()
    try:
        print(json.dumps(coverage.report(conn), ensure_ascii=False, default=str))
    finally:
        conn.close()


def cmd_manual_jd(args):
    from .manual import set_manual_jd

    text = args.text
    if args.file:
        text = sys.stdin.read() if args.file == "-" else pathlib.Path(args.file).read_text()
    if not text:
        raise SystemExit("provide --text or --file (use --file - for stdin)")
    conn = _connect()
    try:
        res = set_manual_jd(
            conn, text, job_key=args.job_key, source=args.source,
            external_id=args.external_id, url=args.url,
        )
        print(json.dumps(res, ensure_ascii=False))
    finally:
        conn.close()


def cmd_embed(args):
    elt_conn = _connect()
    vectors_dsn = (os.environ.get("LOKER_VECTORS_DSN") or "").strip()
    if not vectors_dsn:
        elt_conn.close()
        raise RuntimeError("LOKER_VECTORS_DSN not set (z6 host env must point at sumo app DB)")
    vectors_conn = db.connect(vectors_dsn)
    try:
        client = embeddings.OVMSClient(
            endpoint=args.endpoint,
            model=args.model,
            model_version=args.model_version,
            timeout=args.timeout,
            max_retries=args.retries,
        )
        scopes = ("jobs", "profiles") if args.scope == "all" else (args.scope,)
        with db.advisory_lock(elt_conn, key=embeddings.EMBED_ADVISORY_KEY):
            result = embeddings.run_embedding_sync(
                elt_conn,
                vectors_conn,
                client,
                batch_size=args.batch_size,
                scopes=scopes,
            )
        print(json.dumps(result, ensure_ascii=False, default=str))
    finally:
        vectors_conn.close()
        elt_conn.close()


def cmd_embed_benchmark(args):
    load_env()
    client = embeddings.OVMSClient(
        endpoint=args.endpoint,
        model=args.model,
        model_version=args.model_version,
        timeout=args.timeout,
        max_retries=args.retries,
    )
    result = embeddings.benchmark_ovms(client, samples=args.samples, batch_size=args.batch_size)
    print(json.dumps(result, ensure_ascii=False))
    if not result["healthy"] or result["failures"]:
        raise SystemExit(1)


def cmd_status(args):
    conn = _connect()
    try:
        out = {}
        with conn.cursor() as cur:
            for name, sql in [
                ("silver_jobs", "select count(*) as n from silver.job"),
                ("eligible_active", "select count(*) as n from silver.job where eligible and status='active'"),
                ("eligible_with_description",
                 "select count(*) as n from silver.job where eligible and status='active' "
                 "and description is not null and length(btrim(description)) >= 20"),
                ("emitted", "select count(*) as n from ops.session_emit"),
                ("verdicts", "select count(*) as n from ops.session_verdict"),
                ("digest_candidates", "select count(*) as n from gold.digest_candidate"),
                ("job_extracts", "select count(*) as n from silver.job_extract"),
                ("extracted_active", "select count(distinct j.job_key) as n from silver.job j join silver.job_extract e on e.content_hash = j.content_hash where j.status='active'"),
            ]:
                cur.execute(sql)
                out[name] = cur.fetchone()["n"]
            cur.execute("select run_id, kind, status, started_at, fetched, new_jobs, errors from ops.run order by started_at desc limit 6")
            out["recent_runs"] = [dict(r) for r in cur.fetchall()]
        print(json.dumps(out, ensure_ascii=False, default=str))
    finally:
        conn.close()


def build_parser():
    p = argparse.ArgumentParser(prog="loker-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("migrate", help="jalankan sql/migrations/*.sql")
    sub.add_parser("config-sync", help="sync YAML -> config schema")

    b = sub.add_parser("backfill", help="backfill 169 sesi + verdicts lama")
    b.add_argument("--quiet", action="store_true")

    d = sub.add_parser("digest", help="alur cron 08:00: discovery + load verdicts + dbt + emit")
    d.add_argument("--dry-run", action="store_true")
    d.add_argument("--skip-ingest", action="store_true")
    d.add_argument("--skip-extract", action="store_true")
    d.add_argument("--limit", type=int, default=60)
    d.add_argument("--limit-queries", type=int)
    d.add_argument("--only-source")

    n = sub.add_parser("nightly", help="alur cron 02:00: nightly queries + sweep + zombie + dbt + prune + alerts")
    n.add_argument("--skip-sweep", action="store_true")
    n.add_argument("--skip-extract", action="store_true")
    n.add_argument("--sweep-budget", type=int, default=1500)
    n.add_argument("--prune-days", type=int, default=21)
    n.add_argument("--limit-queries", type=int)
    n.add_argument("--only-source")

    e = sub.add_parser("emit", help="emit digest dari gold (tanpa ingest)")
    e.add_argument("--dry-run", action="store_true")
    e.add_argument("--limit", type=int, default=60)

    ig = sub.add_parser("ingest", help="jalankan ingest tier tertentu (untuk testing)")
    ig.add_argument("--tier", default="discovery")
    ig.add_argument("--only-source")
    ig.add_argument("--limit-queries", type=int)

    en = sub.add_parser("enrich", help="isi description/metadata dari halaman detail")
    en.add_argument("--source", default="linkedin",
                    help="nama source, 'all', atau daftar dipisah koma")
    en.add_argument("--limit", type=int, default=10, help="batas per source")
    en.add_argument("--delay", type=float, default=0.0,
                    help="jeda tambahan opsional (rate limit utama dari config.source)")
    en.add_argument("--eligible-only", action="store_true",
                    help="hanya job eligible active (untuk backfill prioritas)")

    x = sub.add_parser("extract", help="ekstrak JD terstruktur (cache per content_hash) untuk semua job active")
    x.add_argument("--limit", type=int)
    x.add_argument("--source")
    x.add_argument("--force", action="store_true", help="abaikan cache content_hash")

    s = sub.add_parser("sweep", help="jalankan sweeper saja")
    s.add_argument("--budget", type=int, default=1500)

    sub.add_parser("expire", help="tutup job expired + tandai stale/zombie")
    sub.add_parser("process-reports", help="terapkan threshold close_report")

    rc = sub.add_parser("report-closed", help="catat laporan tutup (tanpa PII mentah)")
    rc.add_argument("--job-key", type=int, required=True)
    rc.add_argument("--reporter", help="identitas reporter (di-hash sebelum disimpan)")
    rc.add_argument("--reporter-key", help="hash opaque reporter (dari API)")
    rc.add_argument("--reason", help="closed|expired|not_found|other")

    mx = sub.add_parser("metrics", help="cetak/ tulis metrik freshness Prometheus")
    mx.add_argument("--path", help="tulis juga ke file (env LOKER_ELT_METRICS_PATH)")

    ac = sub.add_parser("audit-closed", help="audit sampel job closed (default 20)")
    ac.add_argument("--sample", type=int, default=20)

    sub.add_parser("load-verdicts")
    pr = sub.add_parser("prune")
    pr.add_argument("--days", type=int, default=21)
    sub.add_parser("coverage", help="metrik coverage JD per source")

    mj = sub.add_parser("manual-jd", help="fallback: tempel JD manual untuk job yang detail-fetch gagal")
    mj.add_argument("--job-key", type=int)
    mj.add_argument("--source")
    mj.add_argument("--external-id")
    mj.add_argument("--url")
    mj.add_argument("--text")
    mj.add_argument("--file")

    sub.add_parser("check-alerts")
    sub.add_parser("alert-test")

    hk = sub.add_parser("housekeeping", help="audit/apply reversible cleanup (backup dulu)")
    hk.add_argument("--apply", action="store_true", help="jalankan backup + cleanup (default audit)")
    hk.add_argument("--retention-days", type=int, default=housekeeping.DEFAULT_RETENTION_DAYS)
    hk.add_argument("--run-id")

    em = sub.add_parser("embed", help="batch embed public jobs + profiles via OVMS and sync to sumo vectors")
    em.add_argument("--scope", choices=("all", "jobs", "profiles"), default="all")
    em.add_argument("--batch-size", type=int, default=embeddings.DEFAULT_BATCH_SIZE)
    em.add_argument("--endpoint")
    em.add_argument("--model")
    em.add_argument("--model-version")
    em.add_argument("--timeout", type=float, default=embeddings.DEFAULT_TIMEOUT_SECONDS)
    em.add_argument("--retries", type=int, default=embeddings.DEFAULT_MAX_RETRIES)

    eb = sub.add_parser("embed-benchmark", help="benchmark OVMS health + synthetic sample embeddings")
    eb.add_argument("--samples", type=int, default=5)
    eb.add_argument("--batch-size", type=int, default=1)
    eb.add_argument("--endpoint")
    eb.add_argument("--model")
    eb.add_argument("--model-version")
    eb.add_argument("--timeout", type=float, default=embeddings.DEFAULT_TIMEOUT_SECONDS)
    eb.add_argument("--retries", type=int, default=embeddings.DEFAULT_MAX_RETRIES)

    sub.add_parser("status")

    return p


HANDLERS = {
    "migrate": cmd_migrate,
    "config-sync": cmd_config_sync,
    "backfill": cmd_backfill,
    "digest": cmd_digest,
    "nightly": cmd_nightly,
    "emit": cmd_emit,
    "ingest": cmd_ingest,
    "enrich": cmd_enrich,
    "extract": cmd_extract,
    "sweep": cmd_sweep,
    "expire": cmd_expire,
    "process-reports": cmd_process_reports,
    "report-closed": cmd_report_closed,
    "metrics": cmd_metrics,
    "audit-closed": cmd_audit_closed,
    "load-verdicts": cmd_load_verdicts,
    "prune": cmd_prune,
    "coverage": cmd_coverage,
    "manual-jd": cmd_manual_jd,
    "check-alerts": cmd_check_alerts,
    "alert-test": cmd_alert_test,
    "housekeeping": cmd_housekeeping,
    "embed": cmd_embed,
    "embed-benchmark": cmd_embed_benchmark,
    "status": cmd_status,
}


def main(argv=None):
    args = build_parser().parse_args(argv)
    HANDLERS[args.cmd](args)


if __name__ == "__main__":
    main()

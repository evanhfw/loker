"""Notifikasi exception-only (Telegram) + pemeriksaan kondisi anomali."""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from . import coverage
from .freshness import freshness_metrics, latest_sweep_meta, sweep_failures

TOP5 = ["linkedin", "jobstreet", "glints", "kalibrr", "dealls"]


def _recently_sent(conn, kind: str, hours: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM ops.alert_log WHERE kind=%s AND sent AND at > now() - make_interval(hours => %s) LIMIT 1",
            (kind, hours),
        )
        return cur.fetchone() is not None


def send_telegram(conn, kind: str, text: str, dedupe_hours: int = 6, force: bool = False) -> bool:
    if not force and dedupe_hours and _recently_sent(conn, kind, dedupe_hours):
        return False
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    sent = False
    err = None
    if not token or not chat:
        err = "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diset"
    else:
        try:
            payload = urllib.parse.urlencode({
                "chat_id": chat,
                "text": text[:3900],
                "disable_web_page_preview": "true",
            }).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=payload)
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read().decode("utf-8", "ignore")
                sent = '"ok":true' in body.lower() or '"ok": true' in body.lower()
                if not sent:
                    err = body[:300]
        except Exception as e:
            err = f"{type(e).__name__}: {e}"[:300]
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ops.alert_log (kind, message, sent, error) VALUES (%s, %s, %s, %s)",
                (kind, text[:2000], sent, err),
            )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    return sent


def notify_failure(conn, kind: str, message: str, dedupe_hours: int = 1) -> bool:
    return send_telegram(conn, kind, f"[Loker pipeline] {kind}: {message}", dedupe_hours=dedupe_hours)


def evaluate_yield_drops(current_rows: list[dict], previous_rows: list[dict], *,
                         drop: float = 0.5, min_baseline: int = 5) -> list[dict]:
    """Return source_yield_drop events when parsed yield drops sharply vs baseline."""
    previous = {r["source"]: int(r.get("parsed") or 0) for r in previous_rows}
    events: list[dict] = []
    for row in current_rows:
        src = row["source"]
        if src not in previous:
            continue
        prev = previous[src]
        cur = int(row.get("parsed") or 0)
        if prev < min_baseline:
            continue
        drop_ratio = (prev - cur) / prev
        if drop_ratio >= drop - 1e-9:
            events.append({
                "kind": "source_yield_drop",
                "source": src,
                "previous_parsed": prev,
                "parsed": cur,
                "drop_ratio": round(drop_ratio, 4),
                "message": (
                    f"{src} parsed yield dropped {drop_ratio * 100:.0f}% "
                    f"({prev} -> {cur})"
                ),
            })
    return sorted(events, key=lambda e: (-e["drop_ratio"], e["source"]))

def freshness_alert_conditions(metrics: dict, sweep_meta: dict) -> list[tuple[str, str]]:
    """Return (kind, message) pairs for closed/failure/stale-ratio anomalies."""
    out: list[tuple[str, str]] = []
    if sweep_meta:
        failures = sweep_failures(sweep_meta)
        checked = int(sweep_meta.get("checked") or sweep_meta.get("requests_made") or 0)
        closed = int(sweep_meta.get("closed") or 0)
        if failures >= 10 or (checked >= 5 and failures / checked > 0.2):
            out.append((
                "sweep_failures",
                f"[Loker pipeline] sweep failures {failures}/{checked} "
                f"(errors={sweep_meta.get('errors', 0)}, transient={sweep_meta.get('transient', 0)})",
            ))
        if checked >= 20 and closed >= max(25, checked // 2):
            out.append((
                "closed_spike",
                f"[Loker pipeline] closed {closed}/{checked} listings in one sweep "
                f"({sweep_meta.get('run_id', '?')})",
            ))
    active = int(metrics.get("active") or 0)
    stale = int(metrics.get("stale") or 0)
    ratio = float(metrics.get("stale_ratio") or 0.0)
    if active + stale >= 20 and ratio >= 0.5:
        out.append((
            "stale_ratio_high",
            f"[Loker pipeline] stale ratio {ratio:.0%} "
            f"({stale} stale / {active + stale} active+stale)",
        ))
    return out


def check_alerts(conn, run_id: str | None = None) -> list[str]:
    fired: list[str] = []
    with conn.cursor() as cur:
        if run_id:
            cur.execute("SELECT * FROM ops.run WHERE run_id=%s", (run_id,))
        else:
            cur.execute(
                "SELECT * FROM ops.run WHERE kind IN ('discovery','nightly') AND status='ok' "
                "ORDER BY started_at DESC LIMIT 1"
            )
        run = cur.fetchone()

    if run:
        meta = run.get("meta") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(*) AS total, count(*) FILTER (WHERE parse_ok) AS ok
                FROM bronze.fetch
                WHERE run_id=%s AND query_id IS NOT NULL AND query_id <> 'sweep' AND parse_ok IS NOT NULL
                """,
                (run["run_id"],),
            )
            r = cur.fetchone()
        total = int(r["total"] or 0)
        ok = int(r["ok"] or 0)
        if total >= 5 and (ok / total) < 0.8:
            msg = f"parse_ok {ok}/{total} ({ok * 100 // total}%) di run {run['run_id']}"
            if send_telegram(conn, "parse_ok_low", f"[Loker pipeline] {msg}", dedupe_hours=12):
                fired.append("parse_ok_low")
        blocked = meta.get("blocked_sources") or {}
        if blocked:
            detail = ", ".join(f"{k} ({v})" for k, v in blocked.items())
            if send_telegram(
                conn, "source_blocked",
                f"[Loker pipeline] circuit breaker: {detail} (run {run['run_id']})",
                dedupe_hours=6,
            ):
                fired.append("source_blocked")

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT qs.source, COALESCE(sum(qs.parsed), 0) AS parsed
            FROM ops.run_query_stat qs
            JOIN ops.run r ON r.run_id = qs.run_id
            WHERE r.started_at >= now() - interval '48 hours' AND r.status='ok'
              AND qs.source = ANY(%s)
            GROUP BY qs.source
            """,
            (TOP5,),
        )
        rows = cur.fetchall()
    zero = [r["source"] for r in rows if int(r["parsed"] or 0) == 0]
    if zero:
        if send_telegram(
            conn, "top5_zero",
            f"[Loker pipeline] sumber top-5 0 listing dalam 48 jam: {', '.join(zero)}",
            dedupe_hours=24,
        ):
            fired.append("top5_zero")

    # Source yield: compare trailing 7-day windows around the reference run to smooth
    # weekday/shard rotation and alert on sudden parsed-yield drops.
    try:
        if run:
            ref = run.get("started_at")
            kind = run.get("kind")
            if ref and kind in ("discovery", "nightly"):
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT qs.source, COALESCE(sum(qs.parsed), 0) AS parsed,
                               COALESCE(sum(qs.kept), 0) AS kept
                        FROM ops.run_query_stat qs
                        JOIN ops.run r ON r.run_id = qs.run_id
                        WHERE r.kind = %s AND r.status = 'ok' AND qs.query_id <> 'sweep'
                          AND r.started_at > %s - interval '7 days' AND r.started_at <= %s
                        GROUP BY qs.source
                        """,
                        (kind, ref, ref),
                    )
                    current_yield = cur.fetchall()
                    cur.execute(
                        """
                        SELECT qs.source, COALESCE(sum(qs.parsed), 0) AS parsed,
                               COALESCE(sum(qs.kept), 0) AS kept
                        FROM ops.run_query_stat qs
                        JOIN ops.run r ON r.run_id = qs.run_id
                        WHERE r.kind = %s AND r.status = 'ok' AND qs.query_id <> 'sweep'
                          AND r.started_at > %s - interval '14 days'
                          AND r.started_at <= %s - interval '7 days'
                        GROUP BY qs.source
                        """,
                        (kind, ref, ref),
                    )
                    previous_yield = cur.fetchall()
                events = evaluate_yield_drops(current_yield, previous_yield)
                if events:
                    msg = "; ".join(e["message"] for e in events[:6])
                    if send_telegram(
                        conn, "source_yield_drop",
                        f"[Loker pipeline] source_yield_drop: {msg}",
                        dedupe_hours=24,
                    ):
                        fired.append("source_yield_drop")
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass

    # JD coverage: alert on low eligible coverage or a per-source drop vs the latest snapshot.
    try:
        current = coverage.query_coverage(conn)
        previous = coverage.latest_snapshot(conn)
        for ev in coverage.evaluate_alerts(current, previous, target=coverage.coverage_target()):
            if send_telegram(
                conn, ev["kind"],
                f"[Loker pipeline] {ev['kind']}: {ev['message']}",
                dedupe_hours=24,
            ):
                fired.append(ev["kind"])
        coverage.capture_snapshot(conn, current, run_id=run_id)
    except Exception:
        # Coverage reporting must not break the exception-only pipeline alerts.
        try:
            conn.rollback()
        except Exception:
            pass

    try:
        metrics = freshness_metrics(conn)
        sweep_meta = latest_sweep_meta(conn)
        for kind, message in freshness_alert_conditions(metrics, sweep_meta):
            if send_telegram(conn, kind, message, dedupe_hours=12):
                fired.append(kind)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    return fired

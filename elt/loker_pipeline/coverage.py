"""JD description coverage metrics per source and coverage-drop alert evaluation."""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")
MIN_JD_LENGTH = 20
DEFAULT_COVERAGE_TARGET = 0.95
DEFAULT_DROP_PP = 0.05
MIN_ELIGIBLE_FOR_ALERT = 5

COVERAGE_SQL = """
SELECT
  j.source,
  max(c.detail_strategy) AS detail_strategy,
  max(c.detail_blocked_reason) AS detail_blocked_reason,
  count(*) FILTER (WHERE j.status = 'active') AS active_jobs,
  count(*) FILTER (WHERE j.status = 'active' AND j.eligible) AS eligible_active,
  count(*) FILTER (
    WHERE j.status = 'active'
      AND j.description IS NOT NULL
      AND length(btrim(j.description)) >= 20
  ) AS active_with_description,
  count(*) FILTER (
    WHERE j.status = 'active'
      AND j.eligible
      AND j.description IS NOT NULL
      AND length(btrim(j.description)) >= 20
  ) AS eligible_with_description
FROM silver.job j
LEFT JOIN config.source c ON c.source = j.source
GROUP BY j.source
ORDER BY j.source
"""


def _rate(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 4)


def normalize_rows(rows: list[dict]) -> list[dict]:
    """Add integer counters, missing counts and coverage rates to raw SQL rows."""
    out = []
    for raw in rows:
        row = dict(raw)
        active = int(row.get("active_jobs") or 0)
        eligible = int(row.get("eligible_active") or 0)
        active_with = int(row.get("active_with_description") or 0)
        eligible_with = int(row.get("eligible_with_description") or 0)
        row.update({
            "active_jobs": active,
            "eligible_active": eligible,
            "active_with_description": active_with,
            "eligible_with_description": eligible_with,
            "active_missing": max(0, active - active_with),
            "eligible_missing": max(0, eligible - eligible_with),
            "active_coverage": _rate(active_with, active),
            "eligible_coverage": _rate(eligible_with, eligible),
            "detail_strategy": row.get("detail_strategy"),
            "detail_blocked_reason": row.get("detail_blocked_reason"),
        })
        out.append(row)
    return out


def overall_summary(rows: list[dict]) -> dict:
    rows = normalize_rows(rows)
    active = sum(r["active_jobs"] for r in rows)
    eligible = sum(r["eligible_active"] for r in rows)
    active_with = sum(r["active_with_description"] for r in rows)
    eligible_with = sum(r["eligible_with_description"] for r in rows)
    gaps = [
        {
            "source": r["source"],
            "eligible_missing": r["eligible_missing"],
            "eligible_coverage": r["eligible_coverage"],
            "detail_strategy": r.get("detail_strategy"),
            "detail_blocked_reason": r.get("detail_blocked_reason"),
        }
        for r in rows
        if r["eligible_missing"] > 0
    ]
    gaps.sort(key=lambda g: (-g["eligible_missing"], g["source"]))
    return {
        "active_jobs": active,
        "eligible_active": eligible,
        "active_with_description": active_with,
        "eligible_with_description": eligible_with,
        "active_missing": max(0, active - active_with),
        "eligible_missing": max(0, eligible - eligible_with),
        "active_coverage": _rate(active_with, active),
        "eligible_coverage": _rate(eligible_with, eligible),
        "gaps": gaps,
    }


def evaluate_alerts(current_rows: list[dict], previous_rows: list[dict] | None = None, *,
                    target: float | None = None, min_eligible: int = MIN_ELIGIBLE_FOR_ALERT,
                    drop: float = DEFAULT_DROP_PP) -> list[dict]:
    """Return coverage alert events (pure function for tests + alert runner)."""
    target = DEFAULT_COVERAGE_TARGET if target is None else target
    current = normalize_rows(current_rows)
    previous = {r["source"]: r for r in normalize_rows(previous_rows or [])}
    events: list[dict] = []
    total = overall_summary(current)
    if total["eligible_active"] >= min_eligible and total["eligible_coverage"] < target:
        detail = ", ".join(
            f"{g['source']} -{g['eligible_missing']}"
            + (f" ({g['detail_blocked_reason']})" if g.get("detail_blocked_reason") else "")
            for g in total["gaps"][:6]
        )
        msg = (
            f"eligible JD coverage {total['eligible_coverage'] * 100:.1f}% "
            f"({total['eligible_with_description']}/{total['eligible_active']}) "
            f"< target {target * 100:.0f}%"
        )
        if detail:
            msg += f"; gaps: {detail}"
        events.append({
            "kind": "jd_coverage_low",
            "source": None,
            "message": msg,
            "eligible_coverage": total["eligible_coverage"],
            "gaps": total["gaps"],
        })

    for row in current:
        src = row["source"]
        prev = previous.get(src)
        if not prev:
            continue
        if row["eligible_active"] < min_eligible or prev.get("eligible_active", 0) < min_eligible:
            continue
        prev_cov = float(prev.get("eligible_coverage") or 0.0)
        drop_pp = prev_cov - row["eligible_coverage"]
        if drop_pp >= drop - 1e-9:
            events.append({
                "kind": "jd_coverage_drop",
                "source": src,
                "message": (
                    f"{src} eligible JD coverage dropped {drop_pp * 100:.1f}pp "
                    f"({prev_cov * 100:.1f}% -> {row['eligible_coverage'] * 100:.1f}%, "
                    f"{row['eligible_with_description']}/{row['eligible_active']})"
                ),
                "previous_coverage": prev_cov,
                "eligible_coverage": row["eligible_coverage"],
            })
    return events


def query_coverage(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(COVERAGE_SQL)
        rows = cur.fetchall()
    return normalize_rows(list(rows))


def report(conn) -> dict:
    rows = query_coverage(conn)
    return {
        "generated_at": datetime.datetime.now(WIB).isoformat(timespec="seconds"),
        "summary": overall_summary(rows),
        "sources": rows,
    }


def latest_snapshot(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (source)
              source, captured_at, active_jobs, eligible_active,
              active_with_description, eligible_with_description,
              eligible_coverage, detail_blocked_reason
            FROM ops.jd_coverage_snapshot
            ORDER BY source, captured_at DESC, id DESC
            """
        )
        return normalize_rows(list(cur.fetchall()))


def capture_snapshot(conn, rows: list[dict] | None = None,
                     run_id: str | None = None) -> int:
    rows = normalize_rows(rows) if rows is not None else query_coverage(conn)
    with conn.cursor() as cur:
        for r in rows:
            cur.execute(
                """
                INSERT INTO ops.jd_coverage_snapshot
                  (run_id, source, active_jobs, eligible_active, active_with_description,
                   eligible_with_description, active_coverage, eligible_coverage,
                   detail_blocked_reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id, r["source"], r["active_jobs"], r["eligible_active"],
                    r["active_with_description"], r["eligible_with_description"],
                    r["active_coverage"], r["eligible_coverage"],
                    r.get("detail_blocked_reason"),
                ),
            )
    conn.commit()
    return len(rows)


def coverage_target() -> float:
    try:
        return float(os.environ.get("LOKER_JD_COVERAGE_TARGET", str(DEFAULT_COVERAGE_TARGET)))
    except ValueError:
        return DEFAULT_COVERAGE_TARGET

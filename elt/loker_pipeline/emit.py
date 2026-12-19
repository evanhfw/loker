"""Emit digest: ambil kandidat dari gold.digest_candidate, tandai emitted, tulis sesi + stdout format lama."""
from __future__ import annotations

import collections
import datetime
import json
from zoneinfo import ZoneInfo

from .config import state_dir

TZ = ZoneInfo("Asia/Jakarta")


def emit(conn, dry_run: bool = False, limit: int = 60) -> dict:
    now = datetime.datetime.now(TZ)
    session_id = now.strftime("%Y%m%d-%H%M%S")

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT job_key, source, external_id, url, title, company, location, work_type,
                   salary_text, extra, score, first_seen, last_seen, content_hash
            FROM gold.digest_candidate
            ORDER BY score DESC, last_seen DESC, job_key DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()

    cands = []
    for r in rows:
        cands.append({
            "job_key": r["job_key"],
            "source": r["source"],
            "external_id": r["external_id"],
            "url": r["url"],
            "title": r["title"] or "",
            "company": r["company"] or "",
            "location": r["location"] or "",
            "work_type": r["work_type"] or "",
            "salary": r["salary_text"] or "",
            "extra": r["extra"] or "",
            "score": int(r["score"] or 0),
            "content_hash": r["content_hash"],
        })

    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM ops.run WHERE kind='discovery' AND status='ok' ORDER BY started_at DESC LIMIT 1"
        )
        run = cur.fetchone()
    meta = (run or {}).get("meta") or {}
    if isinstance(meta, str):
        meta = json.loads(meta)
    total_diperiksa = int(run["fetched"] or 0) if run else 0
    kandidat_layak = int(meta.get("kept") or 0) if run else 0
    layak_sudah = int(meta.get("kept_seen") or 0) if run else 0
    duplikat = int(meta.get("dupes") or 0) if run else 0
    baru = len(cands)
    baru_per_sumber = dict(collections.Counter(c["source"] for c in cands))

    source_counts: dict[str, int] = {}
    filtered: list[dict] = []
    if run:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT source, sum(parsed) AS n FROM ops.run_query_stat WHERE run_id=%s GROUP BY source",
                (run["run_id"],),
            )
            source_counts = {r["source"]: int(r["n"] or 0) for r in cur.fetchall()}
            cur.execute(
                """
                SELECT title, company, source, location, canonical_url AS url, reject_reason
                FROM silver.job
                WHERE NOT eligible AND last_seen >= %s
                ORDER BY last_seen DESC
                LIMIT 150
                """,
                (run["started_at"],),
            )
            filtered = [{
                "title": r["title"], "company": r["company"], "source": r["source"],
                "location": r["location"], "url": r["url"], "reason": r["reject_reason"],
            } for r in cur.fetchall()]

    stats = {
        "total_diperiksa": total_diperiksa,
        "kandidat_layak": kandidat_layak,
        "baru": baru,
        "layak_sudah_pernah": layak_sudah,
        "duplikat": duplikat,
    }

    if not dry_run:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ops.session (session_id, created_at, kind, stats, source_counts, emitted)
                VALUES (%s, %s, 'auto', %s::jsonb, %s::jsonb, %s)
                ON CONFLICT (session_id) DO UPDATE SET
                  created_at=EXCLUDED.created_at, stats=EXCLUDED.stats,
                  source_counts=EXCLUDED.source_counts, emitted=EXCLUDED.emitted
                """,
                (session_id, now, json.dumps(stats), json.dumps(source_counts), baru),
            )
            for c in cands:
                cur.execute(
                    """
                    INSERT INTO ops.session_emit (job_key, session_id, emitted_at, score, content_hash)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (job_key, session_id) DO UPDATE SET
                      emitted_at=EXCLUDED.emitted_at, score=EXCLUDED.score, content_hash=EXCLUDED.content_hash
                    """,
                    (c["job_key"], session_id, now, c["score"], c["content_hash"]),
                )
        conn.commit()

        out_cands = [{
            "source": c["source"],
            "id": c["external_id"],
            "title": c["title"],
            "company": c["company"],
            "location": c["location"],
            "work_type": c["work_type"],
            "salary": c["salary"],
            "url": c["url"],
            "extra": c["extra"],
            "score": c["score"],
        } for c in cands]
        session = {
            "id": session_id,
            "created_at": now.isoformat(timespec="seconds"),
            "kind": "auto",
            "stats": stats,
            "source_counts": source_counts,
            "candidates": out_cands,
            "filtered": filtered,
        }
        sdir = state_dir() / "sessions"
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / f"{session_id}.json").write_text(json.dumps(session, ensure_ascii=False, indent=1))

    header = {
        "session_id": session_id,
        "total_diperiksa": total_diperiksa,
        "kandidat_layak": kandidat_layak,
        "baru": baru,
        "baru_per_sumber": baru_per_sumber,
    }
    print(json.dumps(header, ensure_ascii=False))
    for c in cands:
        print(
            f"- [{c['score']}] {c['title']} @ {c['company']} | {c['location']} | "
            f"{c['work_type']} | {c['salary']} | {c['extra']} | {c['url']} | src={c['source']}"
        )
    return {"session_id": session_id, "baru": baru, "stats": stats, "dry_run": dry_run}

"""Backfill data lama: 169 sessions JSON + 133 verdicts + seen.json/seen_sig.json -> silver/ops.

Idempotent (upsert). Semua kandidat lama ditandai emitted supaya tidak terkirim ulang.
"""
from __future__ import annotations

import datetime
import json
from zoneinfo import ZoneInfo

from .config import load_cfg, sources_map, state_dir
from .normalize import build_eval_config, canonical_url, external_id_from_url, infer_source_from_url
from .store import upsert_job
from .verdicts import load_verdicts

TZ = ZoneInfo("Asia/Jakarta")


def _parse_dt(s):
    try:
        d = datetime.datetime.fromisoformat(str(s))
        if d.tzinfo is None:
            d = d.replace(tzinfo=TZ)
        return d
    except Exception:
        return None


def backfill_legacy(conn, cfg: dict | None = None, quiet: bool = False) -> dict:
    cfg = cfg or load_cfg()
    evcfg = build_eval_config(cfg["taxonomy"])
    sources = sources_map(cfg)
    state = state_dir()
    sdir = state / "sessions"
    files = sorted(p for p in sdir.glob("*.json") if not p.name.endswith(".verdicts.json"))

    inserted = updated = sessions = 0
    for p in files:
        try:
            d = json.loads(p.read_text())
        except Exception:
            continue
        if "candidates" not in d or "id" not in d:
            continue
        sid = str(d.get("id") or p.stem)
        created = _parse_dt(d.get("created_at")) or datetime.datetime.fromtimestamp(p.stat().st_mtime, TZ)
        stats = d.get("stats") or {}
        sc = d.get("source_counts") or {}
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ops.session (session_id, created_at, kind, stats, source_counts, emitted)
                VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s)
                ON CONFLICT (session_id) DO UPDATE SET
                  created_at=EXCLUDED.created_at, stats=EXCLUDED.stats,
                  source_counts=EXCLUDED.source_counts,
                  emitted=GREATEST(ops.session.emitted, EXCLUDED.emitted)
                """,
                (sid, created, d.get("kind") or "auto", json.dumps(stats), json.dumps(sc),
                 len(d.get("candidates") or [])),
            )
        for c in d.get("candidates") or []:
            if not isinstance(c, dict):
                continue
            url = c.get("url") or ""
            src = c.get("source") or infer_source_from_url(url) or "other"
            rec = {
                "source": src,
                "external_id": str(c.get("id") or "") or None,
                "title": c.get("title") or "",
                "company": c.get("company") or "",
                "location": c.get("location") or "",
                "work_type": c.get("work_type") or "",
                "salary_text": c.get("salary") or "",
                "extra": c.get("extra") or "",
                "url": url,
                "description": None,
                "posted_at": None,
            }
            if not rec["title"] or not url:
                continue
            try:
                job_key, ins, _elig = upsert_job(
                    conn, rec, evcfg, bonus=int(sources.get(src, {}).get("bonus", 0) or 0),
                    first_seen=created, last_seen=created, query_id=None,
                )
            except Exception as e:
                conn.rollback()
                if not quiet:
                    print(f"[backfill] skip {url[:80]}: {e}")
                continue
            if ins:
                inserted += 1
            else:
                updated += 1
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ops.session_emit (job_key, session_id, emitted_at, score, content_hash)
                    SELECT job_key, %s, %s, %s, content_hash FROM silver.job WHERE job_key = %s
                    ON CONFLICT (job_key, session_id) DO NOTHING
                    """,
                    (sid, created, int(c.get("score") or 0), job_key),
                )
        conn.commit()
        sessions += 1

    # Browser finds dari verdicts (LinkedIn/JobStreet) -> synthetic silver jobs (kalau belum ada)
    synthetic = 0
    for vp in sorted(sdir.glob("*.verdicts.json")):
        sid = vp.name[: -len(".verdicts.json")]
        try:
            created = datetime.datetime.strptime(sid, "%Y%m%d-%H%M%S").replace(tzinfo=TZ)
        except Exception:
            created = datetime.datetime.fromtimestamp(vp.stat().st_mtime, TZ)
        try:
            data = json.loads(vp.read_text())
        except Exception:
            continue
        for item in (data.get("picks") or []) + (data.get("skips") or []):
            if not isinstance(item, dict):
                continue
            url = item.get("url") or ""
            if not url:
                continue
            src = infer_source_from_url(url) or "other"
            cu = canonical_url(url, src)
            with conn.cursor() as cur:
                cur.execute("SELECT job_key FROM silver.job WHERE canonical_url=%s", (cu,))
                if cur.fetchone():
                    continue
            rec = {
                "source": src,
                "external_id": external_id_from_url(url),
                "title": item.get("title") or "",
                "company": item.get("company") or "",
                "location": item.get("location") or "",
                "work_type": "",
                "salary_text": item.get("salary") or "",
                "extra": "",
                "url": url,
                "description": None,
                "posted_at": None,
            }
            if not rec["title"]:
                continue
            try:
                job_key, ins, _elig = upsert_job(
                    conn, rec, evcfg, bonus=int(sources.get(src, {}).get("bonus", 0) or 0),
                    first_seen=created, last_seen=created,
                )
            except Exception:
                conn.rollback()
                continue
            if ins:
                synthetic += 1
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ops.session_emit (job_key, session_id, emitted_at, score, content_hash)
                    SELECT job_key, %s, %s, 0, content_hash FROM silver.job WHERE job_key = %s
                    ON CONFLICT (job_key, session_id) DO NOTHING
                    """,
                    (sid, created, job_key),
                )
        conn.commit()

    legacy = 0
    for path, kind in ((state / "seen.json", "source_id"), (state / "seen_sig.json", "sig")):
        if not path.exists():
            continue
        try:
            keys = json.loads(path.read_text())
        except Exception:
            continue
        with conn.cursor() as cur:
            for k in keys:
                cur.execute(
                    "INSERT INTO ops.legacy_seen (key, kind) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (str(k), kind),
                )
                legacy += 1
    conn.commit()
    vres = load_verdicts(conn)
    return {"sessions": sessions, "inserted": inserted, "updated": updated,
            "synthetic": synthetic, "legacy_seen": legacy, "verdicts": vres}
